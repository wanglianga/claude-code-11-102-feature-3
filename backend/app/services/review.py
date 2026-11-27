from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_REVIEW,
    MODE_WHOLE,
    REVIEWER_ANON_LABELS,
    SUBMISSION_VALID,
    TASK_CLAIMED,
    TASK_DRAFT,
    TASK_SUBMITTED,
)
from ..errors import bad_request, conflict, forbidden, not_found, precondition
from ..models import (
    Script,
    Submission,
    SubmissionItem,
    Task,
    User,
)
from ..schemas import ScoreItemInput, SubmitRequest, DraftRequest
from ..scoring import (
    ScoreValidationError,
    fmt_decimal,
    to_decimal,
    validate_reviewer_score,
)
from .common import (
    active_qualification,
    audit,
    lock_script,
    point_by_key,
)
from .resolution import valid_submissions


def task_points(task: Task) -> list[str]:
    return list(task.covered_point_keys or []) if task.mode == MODE_WHOLE else [task.point_key]


def _task_for(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    return task


def _assert_owned(task: Task, actor: User) -> None:
    if task.reviewer_user_id != actor.id:
        raise forbidden("该任务不属于当前评阅人")


def _revalidate_qualification(db: Session, task: Task, script: Script, actor: User) -> None:
    for key in task_points(task):
        if active_qualification(db, actor.id, script.subject_id, key, CAPABILITY_REVIEW) is None:
            raise precondition(
                f"您在评分点 {key} 的评阅资格已失效，无法继续或提交该任务，请联系派发员重新分配",
                "QUALIFICATION_REVOKED",
                point_key=key,
            )


def _point_spec(script: Script, key: str):
    p = point_by_key(script, key)
    if p is None:
        raise bad_request(f"评分点 {key} 不在本卷评分细则中", "UNKNOWN_POINT")
    return p


def _rule_override(db: Session, task: Task) -> dict | None:
    """New-rule bounds/criteria for a rule-change retrial task."""
    if not task.rule_change_id:
        return None
    from .rule_change import new_rule_view

    return new_rule_view(db, task)


def task_view(db: Session, task: Task, *, reveal: bool = False) -> dict:
    """Anonymous review view: only this task's material scope and rubric slice."""
    script = task.script
    points = task_points(task)
    rule_override = _rule_override(db, task)
    items = []
    for key in points:
        p = _point_spec(script, key)
        ov = rule_override.get(key) if rule_override else None
        items.append(
            {
                "point_key": p.point_key,
                "title": p.title + ("（新细则重评）" if ov else ""),
                "criteria": (ov or {}).get("criteria") or p.criteria,
                "max_score": fmt_decimal((ov or {}).get("max_score") or p.max_score),
                "step": fmt_decimal((ov or {}).get("step") or p.step),
                "excerpt": (script.answer_excerpts or {}).get(p.point_key) or script.answer_text,
                "rule_change_code": (ov or {}).get("rule_change_code"),
            }
        )
    draft = task.draft_items or []
    own_submission = db.execute(
        select(Submission).where(Submission.task_id == task.id)
    ).scalar_one_or_none()
    payload = {
        "task_id": task.id,
        "status": task.status,
        "script_ref": f"匿名卷 {script.script_code}",
        "mode": task.mode,
        "estimated_minutes": task.estimated_minutes,
        "items": items,
        "draft_items": draft,
        "submitted": own_submission is not None,
        "own_submission_status": own_submission.status if own_submission else None,
        "own_submission": _submission_items(db, own_submission) if own_submission else None,
    }
    return payload


def _submission_items(db: Session, submission: Submission) -> list[dict]:
    return [
        {"point_key": i.point_key, "score": fmt_decimal(i.score, 2), "comment": i.comment}
        for i in submission.items
    ]


def peer_visibility(db: Session, task: Task) -> list[dict]:
    """Peer opinions are revealed only once *both* sides of the point have submitted.

    Before both reviews exist this returns no peer content at all, which keeps
    the two reviewers independent.  In whole-script mode a point can already
    have two reviews from other tasks; we only ever expose submissions that are
    not this task's own.
    """
    script = task.script
    out = []
    for key in task_points(task):
        rows = valid_submissions(db, task.script_id, key)
        both = len(rows) >= 2
        peers = []
        if both:
            for idx, (sub, item) in enumerate(rows[:2]):
                if sub.id == (db.execute(
                    select(Submission.id).where(Submission.task_id == task.id)
                ).scalar_one_or_none() or -1):
                    continue
                peers.append(
                    {
                        "anonymous_label": REVIEWER_ANON_LABELS[idx],
                        "score": fmt_decimal(item.score, 2),
                        "comment": item.comment,
                    }
                )
        out.append({"point_key": key, "peer_visible": both, "peers": peers})
    return out


def _validate_items(
    db: Session, script: Script, task: Task, items: list[ScoreItemInput], *, partial: bool
) -> list[tuple[str, Decimal | None, str]]:
    allowed = set(task_points(task))
    seen: set[str] = set()
    override = _rule_override(db, task) or {}
    result: list[tuple[str, Decimal | None, str]] = []
    for item in items:
        if item.point_key not in allowed:
            raise bad_request(
                f"评分点 {item.point_key} 不在当前任务范围内，评阅材料范围不可越界",
                "POINT_OUT_OF_SCOPE",
                point_key=item.point_key,
            )
        if item.point_key in seen:
            raise bad_request(f"评分点 {item.point_key} 重复提交", "DUPLICATE_POINT")
        seen.add(item.point_key)
        spec = _point_spec(script, item.point_key)
        ov = override.get(item.point_key) or {}
        max_score = ov.get("max_score") or to_decimal(spec.max_score)
        step = ov.get("step") or to_decimal(spec.step)
        score: Decimal | None = None
        comment = (item.comment or "").strip()
        if item.score is not None:
            try:
                score = validate_reviewer_score(
                    item.score, max_score=max_score, step=step
                )
            except ScoreValidationError as exc:
                raise bad_request(str(exc), "INVALID_SCORE", point_key=item.point_key) from exc
        result.append((item.point_key, score, comment))
    if not partial:
        missing = allowed - seen
        if missing:
            raise bad_request(
                f"请为全部评分点给出分数与意见：{', '.join(sorted(missing))}",
                "MISSING_POINTS",
                missing=sorted(missing),
            )
        for key, score, comment in result:
            if score is None:
                raise bad_request(f"评分点 {key} 缺少分数", "MISSING_SCORE", point_key=key)
            if not comment:
                raise bad_request(f"评分点 {key} 缺少评阅意见", "MISSING_COMMENT", point_key=key)
    return result


def save_draft(db: Session, *, actor: User, task_id: int, payload: DraftRequest) -> dict:
    task = _task_for(db, task_id)
    _assert_owned(task, actor)
    if task.status not in (TASK_CLAIMED, TASK_DRAFT):
        raise conflict("当前任务状态不允许暂存", "TASK_NOT_EDITABLE", status=task.status)
    script = lock_script(db, task.script_id)
    _revalidate_qualification(db, task, script, actor)
    validated = _validate_items(db, script, task, payload.items, partial=True)
    task.draft_items = [
        {"point_key": key, "score": str(score) if score is not None else None, "comment": comment}
        for key, score, comment in validated
    ]
    task.status = TASK_DRAFT
    task.draft_saved_at = datetime.now(timezone.utc)
    audit(
        db, actor_user_id=actor.id, action="task_draft_saved", entity_type="task", entity_id=task.id,
        detail={"points": [v[0] for v in validated]},
    )
    db.commit()
    return {"task_id": task.id, "status": task.status, "draft_items": task.draft_items}


def submit_task(db: Session, *, actor: User, task_id: int, payload: SubmitRequest) -> dict:
    from .resolution import (
        collect_script_state,
        recompute_point,
        sync_publication_validity,
        sync_script_status,
    )

    task = _task_for(db, task_id)
    _assert_owned(task, actor)
    if task.status == TASK_SUBMITTED:
        raise conflict("该任务已提交，不能重复提交", "ALREADY_SUBMITTED")
    if task.status not in (TASK_CLAIMED, TASK_DRAFT):
        raise conflict("当前任务状态不允许提交", "TASK_NOT_SUBMITTABLE", status=task.status)
    script = lock_script(db, task.script_id)  # serialise submissions per script
    _revalidate_qualification(db, task, script, actor)
    from .rule_change import assert_task_not_frozen, on_formal_submission

    # An approved rule change freezes old-rule tasks: a late old-version
    # submission must never jump straight into the new total.
    assert_task_not_frozen(db, task)
    validated = _validate_items(db, script, task, payload.items, partial=False)

    # submit payload may be a superset? no — validated guaranteed every covered point.
    submission = Submission(
        task_id=task.id,
        script_id=script.id,
        reviewer_user_id=actor.id,
        reviewer_person_id=actor.person_id,
        status=SUBMISSION_VALID,
        submitted_at=datetime.now(timezone.utc),
    )
    db.add(submission)
    db.flush()
    for key, score, comment in validated:
        db.add(
            SubmissionItem(
                submission_id=submission.id,
                point_key=key,
                score=score.quantize(Decimal("0.0001")),
                comment=comment,
            )
        )
    task.status = TASK_SUBMITTED
    task.submitted_at = submission.submitted_at
    task.draft_items = []
    try:
        db.flush()
    except Exception as exc:  # unique constraint on task_id
        db.rollback()
        raise conflict("重复提交被拒绝：该任务已有提交记录", "ALREADY_SUBMITTED") from exc

    results = []
    for key in task_points(task):
        results.append(recompute_point(db, script, key))
    # Rule-change bookkeeping for new-rule retrial tasks (marks migration items
    # and refreshes case totals) before publication validity is re-evaluated.
    on_formal_submission(db, task, submission)
    sync_publication_validity(db, script)
    state = collect_script_state(db, script)
    sync_script_status(db, script)
    audit(
        db, actor_user_id=actor.id, action="task_submitted", entity_type="submission", entity_id=submission.id,
        detail={"task_id": task.id, "points": [v[0] for v in validated]},
    )
    db.commit()
    return {
        "submission_id": submission.id,
        "task_id": task.id,
        "status": TASK_SUBMITTED,
        "own_items": [
            {"point_key": key, "score": fmt_decimal(score, 2), "comment": comment}
            for key, score, comment in validated
        ],
        "script_ready": state["ready"],
    }


