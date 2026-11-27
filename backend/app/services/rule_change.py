"""Scoring-rule change governance and affected-opinion migration.

Lifecycle::

    DRAFT -> TRIAL_OPEN -> TRIAL_CLOSED -> APPROVED -> COMPLETED
                    \\-> TRIAL_RETURNED -> (reopen) TRIAL_OPEN

The supervisor runs an independent comparative trial first, then approves a
migration plan.  Old independent opinions are never edited or averaged first:
each opinion keeps its A/B detail judgments and is either

* converted by an *approved detail mapping* (only when the new rule adds no new
  judgment and the stored detail is sufficient), or
* replaced by fresh independent review tasks under the new rule.

Cut-over is per scoring point and atomic: every old item of the point is marked
SUPERSEDED in the same transaction that creates the mapped formal opinions /
opens retrial tasks.  Therefore a half-migrated point can never present a valid
old/new pair to the double-grading engine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..constants import (
    CASE_DONE,
    CASE_PENDING,
    CASE_STARTED,
    CHANGE_APPROVED,
    CHANGE_COMPLETED,
    CHANGE_DRAFT,
    CHANGE_STATUS_LABELS,
    CHANGE_TRIAL_CLOSED,
    CHANGE_TRIAL_OPEN,
    CHANGE_TRIAL_RETURNED,
    ITEM_SUPERSEDED,
    ITEM_VALID,
    MIG_ITEM_APPLIED,
    MIG_ITEM_BLOCKED,
    MIG_ITEM_PENDING,
    MIG_ITEM_RETRIAL_OPEN,
    MIG_ITEM_RETRIAL_SUBMITTED,
    MODE_SPLIT,
    MODE_WHOLE,
    ROUTE_MAPPING,
    ROUTE_RETRIAL,
    ROUTE_LABELS,
    SUBMISSION_VALID,
    TASK_ACTIVE_STATUSES,
    TASK_MODE_MIGRATION,
    TASK_OPEN,
    TASK_SUBMITTED,
    TRIAL_ROUND_CLOSED,
    TRIAL_ROUND_OPEN,
    TRIAL_ROUND_RETURNED,
    TRIAL_TASK_PENDING,
    TRIAL_TASK_SUBMITTED,
)
from ..errors import bad_request, conflict, not_found, precondition
from ..models import (
    MigrationCase,
    MigrationItem,
    Person,
    Rubric,
    RubricPoint,
    RuleChangeRequest,
    Script,
    Submission,
    SubmissionItem,
    Task,
    TrialOpinion,
    TrialRound,
    TrialTask,
    User,
)
from ..scoring import (
    ScoreValidationError,
    fmt_decimal,
    to_decimal,
    validate_reviewer_score,
)
from .common import audit, get_plan, lock_script
from .resolution import (
    collect_script_state,
    point_status,
    recompute_point,
    sync_publication_validity,
    sync_script_status,
    valid_submissions,
)

Q4 = Decimal("0.0001")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def get_change(db: Session, change_id: int) -> RuleChangeRequest:
    row = db.get(RuleChangeRequest, change_id)
    if row is None:
        raise not_found("细则变更申请不存在", "CHANGE_NOT_FOUND")
    return row


def _script_or_404(db: Session, script_id: int) -> Script:
    script = db.get(Script, script_id)
    if script is None:
        raise not_found("答卷不存在")
    return script


def _user_name(db: Session, user_id: int | None) -> str | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    return user.display_name if user else None


def _point_row(db: Session, rubric_id: int, point_key: str) -> RubricPoint | None:
    return db.execute(
        select(RubricPoint).where(
            RubricPoint.rubric_id == rubric_id, RubricPoint.point_key == point_key
        )
    ).scalar_one_or_none()


# ---------------------------------------------------------------------------
# mapping evaluation — never reconstructs a score from the old total
# ---------------------------------------------------------------------------
def mapping_global_validity(change: RuleChangeRequest) -> tuple[bool, str | None, dict | None]:
    spec = change.mapping_spec
    if not spec:
        return False, "未配置细目映射；该评分点只能重新独立评阅", None
    keys = list(spec.get("detail_keys") or [])
    if not keys:
        return False, "映射没有声明可依据的旧细目键", spec
    if not spec.get("no_new_judgment") or not (spec.get("proof") or "").strip():
        return False, "映射必须证明新规则不新增判断、且旧细目足以表达新分", spec
    changed = set(change.changed_conditions or [])
    overlap = [k for k in keys if k in changed]
    if overlap:
        return (
            False,
            f"新规则改变了细目 {('、'.join(overlap))} 的成立条件，旧判定不能直接沿用，原映射失效",
            spec,
        )
    return True, None, spec


def evaluate_mapping(
    change: RuleChangeRequest, findings: dict | None
) -> dict:
    """Return {eligible, new_score, reason, has_detail}.

    The new score is derived solely from stored detail flags, never from the
    old total score.
    """
    valid, global_reason, spec = mapping_global_validity(change)
    keys = list((spec or {}).get("detail_keys") or [])
    has_detail = bool(findings) and all(
        findings.get(k) is not None for k in keys
    ) if keys else False

    if not has_detail:
        return {
            "eligible": False,
            "new_score": None,
            "has_detail": False,
            "reason": (
                "该意见只保存了旧总分而缺少 "
                f"{'/'.join(keys) or '细目'} 判定，不能由总分反推新分；"
                "须把受影响评分点重新送独立评阅人，或补充细目证据后再映射"
            ),
        }
    if not valid:
        return {
            "eligible": False,
            "new_score": None,
            "has_detail": True,
            "reason": global_reason or "该映射当前不可用",
        }

    weights = spec.get("weights") or {}
    total = Decimal("0")
    for key in keys:
        raw_w = weights.get(key)
        if raw_w is None:
            return {
                "eligible": False,
                "new_score": None,
                "has_detail": True,
                "reason": f"映射缺少细目 {key} 的新权重",
            }
        flag = findings.get(key)
        if isinstance(flag, str):
            flag = flag.strip().lower() in {"1", "true", "yes", "y", "成立"}
        total += to_decimal(raw_w) * (Decimal("1") if flag else Decimal("0"))

    cap_raw = spec.get("cap") or (change.new_rule or {}).get("max_score")
    if cap_raw is not None:
        total = min(total, to_decimal(cap_raw))
    total = total.quantize(Q4)

    step_raw = spec.get("step") or (change.new_rule or {}).get("step")
    if step_raw is not None:
        step = to_decimal(step_raw)
        if step > 0 and (total % step) != 0:
            return {
                "eligible": False,
                "new_score": fmt_decimal(total, 2),
                "has_detail": True,
                "reason": f"映射结果 {fmt_decimal(total, 2)} 不符合新细则 {fmt_decimal(step, 2)} 分步长",
            }
    return {"eligible": True, "new_score": total, "has_detail": True, "reason": None}


# ---------------------------------------------------------------------------
# application
# ---------------------------------------------------------------------------
def create_change(db: Session, *, actor: User, payload) -> dict:
    subject = db.get(__import__("app.models", fromlist=["Subject"]).Subject, payload.subject_id)
    if subject is None:
        raise bad_request("科目不存在", "SUBJECT_NOT_FOUND")
    rubric = db.get(Rubric, payload.rubric_id)
    if rubric is None or rubric.subject_id != payload.subject_id:
        raise bad_request("细则不存在或不属于该科目", "RUBRIC_NOT_FOUND")
    point = _point_row(db, rubric.id, payload.point_key)
    if point is None:
        raise bad_request(f"评分点 {payload.point_key} 不在该细则中", "POINT_NOT_FOUND")

    scripts = []
    for sid in dict.fromkeys(payload.scope_session_ids):
        script = db.get(Script, sid)
        if script is None:
            raise bad_request(f"适用场次（匿名卷）{sid} 不存在", "SCRIPT_NOT_FOUND")
        if script.subject_id != payload.subject_id:
            raise bad_request(f"匿名卷 {script.script_code} 不属于申请科目", "SUBJECT_MISMATCH")
        if _point_row(db, script.rubric_id, payload.point_key) is None:
            raise bad_request(
                f"匿名卷 {script.script_code} 的细则不含评分点 {payload.point_key}",
                "POINT_NOT_IN_SCOPE",
            )
        scripts.append(script)

    max_id = db.execute(select(func.max(RuleChangeRequest.id))).scalar() or 0
    code = payload.code or f"RC-{int(max_id) + 1:03d}"
    clash = db.execute(
        select(RuleChangeRequest).where(RuleChangeRequest.code == code)
    ).scalar_one_or_none()
    if clash is not None:
        raise conflict(f"变更编号 {code} 已存在", "CODE_EXISTS")

    old_rule = {
        "criteria": point.criteria,
        "max_score": str(to_decimal(point.max_score)),
        "step": str(to_decimal(point.step)),
        "title": point.title,
    }
    weight_change = _jsonable(payload.weight_change)
    if weight_change:
        old_rule["weights"] = weight_change.get("old")
    new_rule = _jsonable(payload.new_rule.model_dump())
    if payload.mapping_spec is not None:
        mapping_spec = _jsonable(payload.mapping_spec.model_dump())
    else:
        mapping_spec = None

    change = RuleChangeRequest(
        code=code,
        title=payload.title,
        subject_id=payload.subject_id,
        rubric_id=rubric.id,
        point_key=payload.point_key,
        status=CHANGE_DRAFT,
        change_summary=payload.change_summary,
        changed_conditions=list(payload.changed_conditions or []),
        weight_change=weight_change,
        effective_scope=payload.effective_scope,
        scope_session_ids=[s.id for s in scripts],
        old_rule=old_rule,
        new_rule=new_rule,
        mapping_spec=mapping_spec,
        mapping_approved=False,
        created_by=actor.id,
    )
    db.add(change)
    audit(
        db,
        actor_user_id=actor.id,
        action="rule_change_created",
        entity_type="rule_change",
        entity_id=None,
        detail={"code": code, "point_key": payload.point_key, "scope": [s.id for s in scripts]},
    )
    db.commit()
    db.refresh(change)
    return change_detail(db, change.id)


# ---------------------------------------------------------------------------
# trial
# ---------------------------------------------------------------------------
def start_trial(db: Session, *, actor: User, change_id: int, reviewer_user_ids: list[int],
                script_ids: list[int] | None) -> dict:
    change = get_change(db, change_id)
    if change.status not in (CHANGE_DRAFT, CHANGE_TRIAL_RETURNED):
        raise conflict("只有草稿或被退回的申请可以安排/重新开放试评", "TRIAL_NOT_STARTABLE",
                       status=change.status)

    scope = list(change.scope_session_ids or [])
    target_scripts = scope if not script_ids else [sid for sid in script_ids if sid in set(scope)]
    if not target_scripts:
        raise bad_request("试评至少需要一个适用场次", "EMPTY_TRIAL_SCOPE")

    reviewers = []
    for uid in dict.fromkeys(reviewer_user_ids):
        user = db.get(User, uid)
        if user is None or not user.is_active or user.role != "REVIEWER":
            raise bad_request(f"试评评阅账号 {uid} 无效", "REVIEWER_INVALID")
        reviewers.append(user)

    last_no = db.execute(
        select(func.max(TrialRound.round_no)).where(TrialRound.change_id == change.id)
    ).scalar() or 0
    round_row = TrialRound(
        change_id=change.id, round_no=int(last_no) + 1, status=TRIAL_ROUND_OPEN, opened_by=actor.id
    )
    db.add(round_row)
    db.flush()
    for sid in target_scripts:
        for user in reviewers:
            db.add(
                TrialTask(
                    change_id=change.id,
                    round_id=round_row.id,
                    script_id=sid,
                    point_key=change.point_key,
                    reviewer_user_id=user.id,
                    status=TRIAL_TASK_PENDING,
                )
            )
    change.status = CHANGE_TRIAL_OPEN
    audit(db, actor_user_id=actor.id, action="rule_change_trial_started",
          entity_type="rule_change", entity_id=change.id,
          detail={"round_no": round_row.round_no, "tasks": len(target_scripts) * len(reviewers)})
    db.commit()
    return change_detail(db, change.id)


def return_trial(db: Session, *, actor: User, change_id: int, reason: str) -> dict:
    change = get_change(db, change_id)
    if change.status != CHANGE_TRIAL_OPEN:
        raise conflict("只有试评中的申请可以退回试评", "TRIAL_NOT_OPEN", status=change.status)
    round_row = db.execute(
        select(TrialRound).where(
            TrialRound.change_id == change.id, TrialRound.status == TRIAL_ROUND_OPEN
        ).order_by(TrialRound.round_no.desc())
    ).scalars().first()
    if round_row is not None:
        round_row.status = TRIAL_ROUND_RETURNED
        round_row.return_reason = reason
        round_row.returned_by = actor.id
    change.status = CHANGE_TRIAL_RETURNED
    audit(db, actor_user_id=actor.id, action="rule_change_trial_returned",
          entity_type="rule_change", entity_id=change.id, detail={"reason": reason})
    db.commit()
    return change_detail(db, change.id)


def close_trial(db: Session, *, actor: User, change_id: int, summary: str | None) -> dict:
    change = get_change(db, change_id)
    if change.status != CHANGE_TRIAL_OPEN:
        raise conflict("只有试评中的申请可以完成试评", "TRIAL_NOT_OPEN", status=change.status)
    opinion_count = db.execute(
        select(func.count(TrialOpinion.id)).where(TrialOpinion.change_id == change.id)
    ).scalar() or 0
    if opinion_count == 0:
        raise precondition("尚无可确认影响的试评意见，不能完成试评", "TRIAL_EMPTY")
    round_row = db.execute(
        select(TrialRound).where(
            TrialRound.change_id == change.id, TrialRound.status == TRIAL_ROUND_OPEN
        ).order_by(TrialRound.round_no.desc())
    ).scalars().first()
    if round_row is not None:
        round_row.status = TRIAL_ROUND_CLOSED
        round_row.closed_at = _now()
    if summary and summary.strip():
        change.trial_summary = summary.strip()
    change.status = CHANGE_TRIAL_CLOSED
    audit(db, actor_user_id=actor.id, action="rule_change_trial_closed",
          entity_type="rule_change", entity_id=change.id, detail={"opinions": opinion_count})
    db.commit()
    return change_detail(db, change.id)


def my_trial_tasks(db: Session, user: User) -> dict:
    rows = db.execute(
        select(TrialTask).where(TrialTask.reviewer_user_id == user.id).order_by(TrialTask.id.desc())
    ).scalars().all()
    out = []
    for t in rows:
        change = get_change(db, t.change_id)
        if change.status in (CHANGE_DRAFT,):
            continue
        script = _script_or_404(db, t.script_id)
        opinion = db.execute(
            select(TrialOpinion).where(TrialOpinion.trial_task_id == t.id)
        ).scalar_one_or_none()
        out.append({
            "trial_task_id": t.id,
            "change_id": change.id,
            "change_code": change.code,
            "change_title": change.title,
            "round_id": t.round_id,
            "script_id": script.id,
            "script_ref": f"匿名卷 {script.script_code}",
            "point_key": t.point_key,
            "status": t.status,
            "new_rule": change.new_rule,
            "answer_excerpt": (script.answer_excerpts or {}).get(t.point_key) or script.answer_text,
            "submitted_opinion": None if opinion is None else {
                "score": fmt_decimal(opinion.score, 2),
                "findings": opinion.findings,
                "comment": opinion.comment,
            },
            "submitted_at": opinion.created_at.isoformat() if opinion else None,
        })
    return {"trial_tasks": out}


def submit_trial_opinion(db: Session, *, actor: User, trial_task_id: int, payload) -> dict:
    task = db.get(TrialTask, trial_task_id)
    if task is None:
        raise not_found("试评任务不存在", "TRIAL_TASK_NOT_FOUND")
    if task.reviewer_user_id != actor.id:
        from ..errors import forbidden

        raise forbidden("该试评任务不属于当前评阅人")
    if task.status == TRIAL_TASK_SUBMITTED:
        raise conflict("试评意见已提交并独立存档，不能重复提交", "TRIAL_ALREADY_SUBMITTED")
    change = get_change(db, task.change_id)
    if change.status not in (CHANGE_TRIAL_OPEN,):
        raise conflict("当前试评轮次不在进行中，不能提交试评意见", "TRIAL_ROUND_CLOSED")
    new_rule = change.new_rule or {}
    try:
        score = validate_reviewer_score(
            payload.score,
            max_score=to_decimal(new_rule.get("max_score", 6)),
            step=to_decimal(new_rule.get("step", 1)),
        )
    except ScoreValidationError as exc:
        raise bad_request(str(exc), "INVALID_TRIAL_SCORE") from exc

    opinion = TrialOpinion(
        trial_task_id=task.id,
        change_id=change.id,
        round_id=task.round_id,
        script_id=task.script_id,
        reviewer_user_id=actor.id,
        score=score.quantize(Q4),
        findings=dict(payload.findings or {}),
        comment=payload.comment.strip(),
    )
    db.add(opinion)
    task.status = TRIAL_TASK_SUBMITTED
    task.submitted_at = _now()
    audit(db, actor_user_id=actor.id, action="trial_opinion_submitted",
          entity_type="trial_task", entity_id=task.id,
          detail={"change_id": change.id, "script_id": task.script_id, "score": str(score)})
    db.commit()
    return {"trial_task_id": task.id, "status": task.status, "score": fmt_decimal(score, 2)}


# ---------------------------------------------------------------------------
# plan preview (both routes on the same complete batch)
# ---------------------------------------------------------------------------
def _formal_opinions(db: Session, script: Script, point_key: str):
    return valid_submissions(db, script.id, point_key)


def plan_preview(db: Session, change: RuleChangeRequest) -> dict:
    valid, global_reason, _ = mapping_global_validity(change)
    scripts = []
    total_opinions = 0
    mappable_opinions = 0
    retrial_tasks_if_all = 0
    for sid in change.scope_session_ids or []:
        script = db.get(Script, sid)
        if script is None:
            continue
        opinions = []
        rows = _formal_opinions(db, script, change.point_key)
        for sub, item in rows:
            total_opinions += 1
            ev = evaluate_mapping(change, item.findings)
            if ev["eligible"]:
                mappable_opinions += 1
            else:
                retrial_tasks_if_all += 1
            opinions.append({
                "origin_item_id": item.id,
                "origin_submission_id": sub.id,
                "task_id": sub.task_id,
                "reviewer_user_id": sub.reviewer_user_id,
                "reviewer_name": _user_name(db, sub.reviewer_user_id),
                "old_score": fmt_decimal(item.score, 2),
                "old_findings": item.findings,
                "comment": item.comment,
                "has_detail": ev["has_detail"],
                "mapping": {
                    "eligible": ev["eligible"],
                    "new_score": fmt_decimal(ev["new_score"], 2) if ev["new_score"] is not None else None,
                    "reason": ev["reason"],
                },
                "retrial": {
                    "needed_new_tasks": 1,
                    "independent_reviewer_required": True,
                    "note": "重新按新细则独立评阅；该点需两侧新意见齐备后重新判断双评分歧",
                },
            })
        scripts.append({
            "script_id": script.id,
            "script_ref": f"匿名卷 {script.script_code}",
            "opinion_count": len(opinions),
            "opinions": opinions,
            "mapping_route": {
                "new_scores": [o["mapping"]["new_score"] for o in opinions if o["mapping"]["eligible"]],
                "new_review_tasks": 0,
                "note": "映射不占用评阅时间，但以映射获准且旧细目充分为前提",
            },
            "retrial_route": {
                "new_review_tasks": len(opinions),
                "note": "每个独立意见一侧一个新评任务；整点需等待新双评与可能的分歧处理",
            },
        })
    return {
        "mapping_global_valid": valid,
        "mapping_global_reason": global_reason,
        "opinion_count": total_opinions,
        "mappable_count": mappable_opinions,
        "unmappable_count": total_opinions - mappable_opinions,
        "all_mapping_possible": total_opinions > 0 and mappable_opinions == total_opinions,
        "retrial_tasks_if_retrial_for_unmappable": retrial_tasks_if_all,
        "retrial_tasks_if_full_retrial": total_opinions,
        "scripts": scripts,
    }


# ---------------------------------------------------------------------------
# approval and migration records
# ---------------------------------------------------------------------------
def _snapshot_old_total(db: Session, script: Script):
    from .resolution import publication_payload

    payload = publication_payload(db, script)
    total = to_decimal(payload["exact_total"]) if payload.get("exact_total") else None
    return payload, total


def approve_change(db: Session, *, actor: User, change_id: int, payload) -> dict:
    change = get_change(db, change_id)
    if change.status != CHANGE_TRIAL_CLOSED:
        raise conflict("只有完成试评的申请可以批准投用", "CHANGE_NOT_APPROVABLE",
                       status=change.status)
    if payload.mapping_spec is not None:
        change.mapping_spec = _jsonable(payload.mapping_spec.model_dump())
    if payload.mapping_approved:
        ok, reason, _ = mapping_global_validity(change)
        if not ok:
            raise bad_request(
                f"细目映射不满足批准边界：{reason}。请修正映射/证明，或对相关意见改走重新评阅",
                "MAPPING_NOT_APPROVABLE",
            )
        change.mapping_approved = True
    else:
        change.mapping_approved = False

    route_overrides = {int(k): v for k, v in (payload.routes or {}).items()}

    # Recreate plan rows idempotently only if none exist yet.
    existing_cases = db.execute(
        select(MigrationCase).where(MigrationCase.change_id == change.id)
    ).scalars().all()
    if existing_cases:
        raise conflict("该申请已生成批准计划，不能重复批准", "ALREADY_APPROVED")

    preview = plan_preview(db, change)
    eval_by_item: dict[int, dict] = {}
    for sc in preview["scripts"]:
        for op in sc["opinions"]:
            eval_by_item[op["origin_item_id"]] = op

    for sid in change.scope_session_ids or []:
        script = db.get(Script, sid)
        if script is None:
            continue
        old_payload, old_total = _snapshot_old_total(db, script)
        case = MigrationCase(
            change_id=change.id,
            script_id=script.id,
            point_key=change.point_key,
            status=CASE_PENDING,
            old_snapshot=_jsonable({k: v for k, v in old_payload.items() if k != "snapshot_hash"}),
            old_exact_total=old_total,
        )
        db.add(case)
        db.flush()
        for sub, item in _formal_opinions(db, script, change.point_key):
            ev = evaluate_mapping(change, item.findings)
            choice = route_overrides.get(item.id)
            if choice is None:
                choice = ROUTE_MAPPING if (
                    payload.default_route == "AUTO" and ev["eligible"]
                ) else (ROUTE_MAPPING if payload.default_route == "MAPPING" else ROUTE_RETRIAL)
            if choice == ROUTE_MAPPING and not ev["eligible"]:
                raise bad_request(
                    f"原意见细目项 #{item.id} 不能使用映射：{ev['reason']}",
                    "MAPPING_INELIGIBLE",
                    origin_item_id=item.id,
                )
            db.add(MigrationItem(
                change_id=change.id,
                case_id=case.id,
                script_id=script.id,
                point_key=change.point_key,
                origin_submission_id=sub.id,
                origin_item_id=item.id,
                origin_reviewer_user_id=sub.reviewer_user_id,
                origin_person_id=sub.reviewer_person_id,
                old_score=to_decimal(item.score),
                old_findings=item.findings,
                has_detail=ev["has_detail"],
                mappable=ev["eligible"],
                unmappable_reason=None if ev["eligible"] else ev["reason"],
                mapping_score=ev["new_score"],
                route=choice,
                state=MIG_ITEM_PENDING,
            ))

    change.approval_note = payload.approval_note.strip()
    change.approved_by = actor.id
    change.approved_at = _now()
    change.status = CHANGE_APPROVED
    audit(db, actor_user_id=actor.id, action="rule_change_approved",
          entity_type="rule_change", entity_id=change.id,
          detail={"mapping_approved": change.mapping_approved,
                  "default_route": payload.default_route})
    db.commit()
    return change_detail(db, change.id)


def amend_scope(db: Session, *, actor: User, change_id: int, add_ids: list[int],
                remove_ids: list[int]) -> dict:
    change = get_change(db, change_id)
    if change.status not in (CHANGE_APPROVED,):
        raise conflict("只有已批准投用的申请可以调整适用场次", "SCOPE_NOT_AMENDABLE",
                       status=change.status)
    scope = list(change.scope_session_ids or [])

    for sid in remove_ids:
        case = db.execute(
            select(MigrationCase).where(
                MigrationCase.change_id == change.id, MigrationCase.script_id == sid
            )
        ).scalar_one_or_none()
        if case is not None and case.status != CASE_PENDING:
            raise conflict(
                f"匿名卷 {db.get(Script, sid).script_code if db.get(Script, sid) else sid} "
                "已开始迁移，不能移出生效范围",
                "SCOPE_CASE_STARTED",
                script_id=sid,
            )
        if case is not None:
            db.execute(delete(MigrationItem).where(MigrationItem.case_id == case.id))
            db.flush()
            db.delete(case)
            db.flush()
        if sid in scope:
            scope.remove(sid)

    for sid in add_ids:
        if sid in scope:
            continue
        script = db.get(Script, sid)
        if script is None:
            raise bad_request(f"场次 {sid} 不存在", "SCRIPT_NOT_FOUND")
        if _point_row(db, script.rubric_id, change.point_key) is None:
            raise bad_request(f"匿名卷 {script.script_code} 不含评分点 {change.point_key}",
                              "POINT_NOT_IN_SCOPE")
        scope.append(sid)
        old_payload, old_total = _snapshot_old_total(db, script)
        case = MigrationCase(
            change_id=change.id, script_id=script.id, point_key=change.point_key,
            status=CASE_PENDING,
            old_snapshot=_jsonable({k: v for k, v in old_payload.items() if k != "snapshot_hash"}),
            old_exact_total=old_total,
        )
        db.add(case)
        db.flush()
        for sub, item in _formal_opinions(db, script, change.point_key):
            ev = evaluate_mapping(change, item.findings)
            db.add(MigrationItem(
                change_id=change.id, case_id=case.id, script_id=script.id,
                point_key=change.point_key, origin_submission_id=sub.id, origin_item_id=item.id,
                origin_reviewer_user_id=sub.reviewer_user_id,
                origin_person_id=sub.reviewer_person_id,
                old_score=to_decimal(item.score), old_findings=item.findings,
                has_detail=ev["has_detail"], mappable=ev["eligible"],
                unmappable_reason=None if ev["eligible"] else ev["reason"],
                mapping_score=ev["new_score"],
                route=ROUTE_MAPPING if ev["eligible"] else ROUTE_RETRIAL,
                state=MIG_ITEM_PENDING,
            ))

    change.scope_session_ids = scope
    audit(db, actor_user_id=actor.id, action="rule_change_scope_amended",
          entity_type="rule_change", entity_id=change.id,
          detail={"added": add_ids, "removed": remove_ids, "scope": scope})
    db.commit()
    return change_detail(db, change.id)


def set_item_route(db: Session, *, actor: User, item_id: int, route: str) -> dict:
    item = db.get(MigrationItem, item_id)
    if item is None:
        raise not_found("迁移意见项不存在", "MIGRATION_ITEM_NOT_FOUND")
    case = db.get(MigrationCase, item.case_id)
    if case is not None and case.status != CASE_PENDING:
        raise conflict("本卷已开始切换，路线不能再修改", "CASE_ALREADY_STARTED")
    if item.state != MIG_ITEM_PENDING and item.state != MIG_ITEM_BLOCKED:
        raise conflict("该意见已形成迁移结果，不能改路线", "ITEM_ALREADY_MIGRATED")
    change = get_change(db, item.change_id)
    if route == ROUTE_MAPPING:
        ev = evaluate_mapping(change, item.old_findings)
        if not ev["eligible"]:
            raise bad_request(f"不能改用映射：{ev['reason']}", "MAPPING_INELIGIBLE")
        item.mappable = True
        item.mapping_score = ev["new_score"]
        item.unmappable_reason = None
    item.route = route
    item.state = MIG_ITEM_PENDING
    item.block_reason = None
    audit(db, actor_user_id=actor.id, action="migration_route_changed",
          entity_type="migration_item", entity_id=item.id, detail={"route": route})
    db.commit()
    return {"migration_item_id": item.id, "route": route, "state": item.state}


# ---------------------------------------------------------------------------
# freeze old-rule late submissions
# ---------------------------------------------------------------------------
def assert_task_not_frozen(db: Session, task: Task) -> None:
    if task.rule_change_id:
        return  # a new-rule retrial task, explicitly created by an approved plan
    script = db.get(Script, task.script_id)
    if script is None:
        return
    if task.mode == MODE_WHOLE:
        keys = [p.point_key for p in script.rubric.points]
    else:
        keys = [task.point_key] if task.point_key else list(task.covered_point_keys or [])
    changes = db.execute(
        select(RuleChangeRequest).where(
            RuleChangeRequest.point_key.in_(keys),
            RuleChangeRequest.status.in_((CHANGE_APPROVED, CHANGE_COMPLETED)),
        )
    ).scalars().all()
    for change in changes:
        if script.id in list(change.scope_session_ids or []):
            raise conflict(
                f"细则变更 {change.code} 已批准投用，评分点 {change.point_key} 的旧规则任务"
                "已停止产生正式意见；请联系评分主管按批准的迁移计划处理（映射或重新评阅）",
                "RULE_OLD_VERSION_FROZEN",
                change_code=change.code,
                point_key=change.point_key,
            )


def new_rule_view(db: Session, task: Task) -> dict | None:
    """Override rubric display/validation for a task created by a change."""
    if not task.rule_change_id:
        return None
    change = db.get(RuleChangeRequest, task.rule_change_id)
    if change is None:
        return None
    rule = change.new_rule or {}
    return {
        change.point_key: {
            "criteria": rule.get("criteria"),
            "max_score": to_decimal(rule.get("max_score", 6)),
            "step": to_decimal(rule.get("step", 1)),
            "rule_change_code": change.code,
        }
    }


# ---------------------------------------------------------------------------
# cut-over
# ---------------------------------------------------------------------------
def _source_active(db: Session, item: MigrationItem) -> tuple[bool, str | None]:
    sub = db.get(Submission, item.origin_submission_id)
    if sub is None or sub.status != SUBMISSION_VALID:
        return False, "原独立意见已被撤销或作废"
    task = db.get(Task, sub.task_id)
    if task is None or task.status not in TASK_ACTIVE_STATUSES:
        return False, "原意见所属任务已取消/失效"
    origin_item = db.get(SubmissionItem, item.origin_item_id)
    if origin_item is None or origin_item.item_status != ITEM_VALID:
        return False, "原细目意见已被后续迁移取代或撤销"
    return True, None


def _ensure_plan(db: Session, script: Script, actor_id: int | None):
    plan = get_plan(db, script.id)
    if plan is not None:
        return plan
    from ..models import DispatchPlan

    plan = DispatchPlan(
        script_id=script.id, mode=MODE_SPLIT, generation=1, status="ACTIVE",
        created_by=actor_id or 1, estimate_snapshot={},
    )
    db.add(plan)
    db.flush()
    return plan


def _next_task_no(db: Session, plan_id: int) -> int:
    return int(db.execute(select(func.max(Task.task_no)).where(Task.plan_id == plan_id)).scalar() or 0) + 1


def _alloc_split_slot(db: Session, plan_id: int, point_key: str) -> str:
    used = {
        row[0]
        for row in db.execute(
            select(Task.slot).where(
                Task.plan_id == plan_id, Task.point_key == point_key, Task.status != "CANCELLED"
            )
        ).all()
    }
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for n in range(0, 32 * 32):
        if n < len(alphabet):
            slot = alphabet[n]
        else:
            slot = alphabet[(n // len(alphabet)) % len(alphabet)] + alphabet[n % len(alphabet)]
        if slot not in used:
            return slot
    return f"X{n}"  # pragma: no cover


def start_case(db: Session, *, actor: User, change_id: int, script_id: int) -> dict:
    change = get_change(db, change_id)
    if change.status not in (CHANGE_APPROVED, CHANGE_COMPLETED):
        raise conflict("申请尚未批准投用，不能执行迁移切换", "CHANGE_NOT_APPROVED",
                       status=change.status)
    case = db.execute(
        select(MigrationCase).where(
            MigrationCase.change_id == change.id, MigrationCase.script_id == script_id
        )
    ).scalar_one_or_none()
    if case is None:
        raise not_found("该场次不在批准的迁移范围内", "CASE_NOT_FOUND")
    script = lock_script(db, script_id)
    items = list(db.execute(
        select(MigrationItem).where(MigrationItem.case_id == case.id).order_by(MigrationItem.id)
    ).scalars())

    if case.status == CASE_PENDING:
        blocked: list[dict] = []
        for mi in items:
            active, reason = _source_active(db, mi)
            if not active and mi.route == ROUTE_MAPPING:
                mi.state = MIG_ITEM_BLOCKED
                mi.block_reason = reason
                blocked.append({"migration_item_id": mi.id, "reason": reason})
            elif mi.route == ROUTE_MAPPING:
                ev = evaluate_mapping(change, mi.old_findings)
                if not ev["eligible"]:
                    mi.state = MIG_ITEM_BLOCKED
                    mi.block_reason = ev["reason"]
                    blocked.append({"migration_item_id": mi.id, "reason": ev["reason"]})
        if blocked:
            audit(db, actor_user_id=actor.id, action="migration_blocked_withdrawn",
                  entity_type="migration_case", entity_id=case.id, detail={"blocked": blocked})
            db.commit()
            raise conflict(
                "存在不能映射的原意见（可能已被撤销，或细目不再充分）；"
                "请将这些意见改走重新评阅后再切换本点",
                "MIGRATION_ITEM_BLOCKED",
                blocked=blocked,
            )

        plan = _ensure_plan(db, script, actor.id)
        idx = 0
        for mi in items:
            idx += 1
            origin_item = db.get(SubmissionItem, mi.origin_item_id)
            if mi.route == ROUTE_MAPPING:
                score = mi.mapping_score if mi.mapping_score is not None else evaluate_mapping(
                    change, mi.old_findings
                )["new_score"]
                now = _now()
                task = Task(
                    plan_id=plan.id, script_id=script.id, task_no=_next_task_no(db, plan.id),
                    mode=TASK_MODE_MIGRATION, slot=f"M{idx}"[:2], point_key=change.point_key,
                    covered_point_keys=[change.point_key], status=TASK_SUBMITTED,
                    reviewer_user_id=mi.origin_reviewer_user_id, assigned_by=actor.id,
                    assigned_at=now, claimed_at=now, submitted_at=now,
                    estimated_minutes=0, rule_change_id=change.id,
                )
                db.add(task)
                db.flush()
                sub = Submission(
                    task_id=task.id, script_id=script.id,
                    reviewer_user_id=mi.origin_reviewer_user_id or actor.id,
                    reviewer_person_id=mi.origin_person_id or actor.person_id,
                    status=SUBMISSION_VALID, submitted_at=now,
                )
                db.add(sub)
                db.flush()
                new_item = SubmissionItem(
                    submission_id=sub.id, point_key=change.point_key,
                    score=to_decimal(score).quantize(Q4),
                    comment=(
                        f"{origin_item.comment if origin_item else ''}\n"
                        f"[细则映射 {change.code}] 依据获准细目映射，由原 A/B 判定直接换算，"
                        "保留原独立意见来源，未做“先平均再换算”。"
                    ).strip(),
                    item_status=ITEM_VALID,
                    findings=dict(mi.old_findings or {}),
                    provenance={
                        "type": "MAPPED_DETAIL",
                        "change_id": change.id,
                        "change_code": change.code,
                        "origin_submission_id": mi.origin_submission_id,
                        "origin_item_id": mi.origin_item_id,
                    },
                )
                db.add(new_item)
                db.flush()
                if origin_item is not None:
                    origin_item.item_status = ITEM_SUPERSEDED
                    origin_item.superseded_by_item_id = new_item.id
                    origin_item.provenance = {
                        **dict(origin_item.provenance or {}),
                        "superseded_by_change_id": change.id,
                        "mapped_to_item_id": new_item.id,
                    }
                mi.state = MIG_ITEM_APPLIED
                mi.candidate_score = to_decimal(score).quantize(Q4)
                mi.candidate_submission_id = sub.id
                mi.block_reason = None
            else:
                # Retrial route: open a fresh independent split task and remove
                # the old item from current grading in the same transaction.
                slot = _alloc_split_slot(db, plan.id, change.point_key)
                task = Task(
                    plan_id=plan.id, script_id=script.id, task_no=_next_task_no(db, plan.id),
                    mode=MODE_SPLIT, slot=slot, point_key=change.point_key,
                    covered_point_keys=[change.point_key], status=TASK_OPEN,
                    estimated_minutes=int(_point_row(db, script.rubric_id, change.point_key).estimated_minutes or 5),
                    rule_change_id=change.id,
                )
                db.add(task)
                db.flush()
                if origin_item is not None and origin_item.item_status == ITEM_VALID:
                    origin_item.item_status = ITEM_SUPERSEDED
                    origin_item.provenance = {
                        **dict(origin_item.provenance or {}),
                        "superseded_by_change_id": change.id,
                        "reason": "该意见按批准计划改走重新独立评阅",
                        "retrial_task_id": task.id,
                    }
                mi.state = MIG_ITEM_RETRIAL_OPEN
                mi.retrial_task_id = task.id
        case.status = CASE_STARTED
        case.started_at = _now()
        db.flush()
        audit(db, actor_user_id=actor.id, action="migration_case_cutover",
              entity_type="migration_case", entity_id=case.id,
              detail={"items": len(items)})

    # Re-judge double grading from the new formal material.  Old disputes never
    # carry over: pair ids/scores differ and resolution supersedes them.
    recompute_point(db, script, change.point_key)
    _refresh_case_progress(db, case, script)
    sync_publication_validity(db, script)
    sync_script_status(db, script)

    # If every case of the change is done, mark the change completed.
    remaining = db.execute(
        select(func.count(MigrationCase.id)).where(
            MigrationCase.change_id == change.id, MigrationCase.status != CASE_DONE
        )
    ).scalar() or 0
    if remaining == 0 and change.status == CHANGE_APPROVED:
        change.status = CHANGE_COMPLETED
        change.completed_at = _now()
    db.commit()
    return case_board(db, change.id, case.id)


def _refresh_case_progress(db: Session, case: MigrationCase, script: Script) -> None:
    state = collect_script_state(db, script)
    point = next((p for p in state["points"] if p["point_key"] == case.point_key), None)
    ready = point is not None and point["status"] in ("MEAN_RESOLVED", "ADJUDICATED")
    if ready:
        from .resolution import publication_payload

        payload = publication_payload(db, script)
        total = to_decimal(payload["exact_total"]) if payload.get("exact_total") else None
        case.status = CASE_DONE
        case.done_at = _now()
        case.new_exact_total = total
        if total is not None and case.old_exact_total is not None:
            case.score_delta = (total - case.old_exact_total).quantize(Q4)
        case.release_note = build_release_note(db, case)
    else:
        case.status = CASE_STARTED
        # reflect retrial submission state on items
        for mi in db.execute(select(MigrationItem).where(MigrationItem.case_id == case.id)).scalars():
            if mi.route == ROUTE_RETRIAL and mi.retrial_task_id and mi.state == MIG_ITEM_RETRIAL_OPEN:
                task = db.get(Task, mi.retrial_task_id)
                if task is not None and task.status == TASK_SUBMITTED:
                    mi.state = MIG_ITEM_RETRIAL_SUBMITTED


def on_formal_submission(db: Session, task: Task, submission: Submission) -> None:
    """Hook from review.submit_task for new-rule retrial tasks."""
    if not task.rule_change_id:
        return
    mi = db.execute(
        select(MigrationItem).where(MigrationItem.retrial_task_id == task.id)
    ).scalar_one_or_none()
    if mi is None and task.replaces_task_id:
        mi = db.execute(
            select(MigrationItem).where(MigrationItem.retrial_task_id == task.replaces_task_id)
        ).scalar_one_or_none()
        if mi is not None:
            mi.retrial_task_id = task.id
    if mi is None:
        return
    item_row = db.execute(
        select(SubmissionItem).where(
            SubmissionItem.submission_id == submission.id,
            SubmissionItem.point_key == mi.point_key,
        )
    ).scalar_one_or_none()
    mi.state = MIG_ITEM_RETRIAL_SUBMITTED
    mi.candidate_submission_id = submission.id
    if item_row is not None:
        mi.candidate_score = to_decimal(item_row.score)
    case = db.get(MigrationCase, mi.case_id)
    if case is not None:
        script = db.get(Script, case.script_id)
        if script is not None:
            _refresh_case_progress(db, case, script)


def build_release_note(db: Session, case: MigrationCase) -> str:
    change = db.get(RuleChangeRequest, case.change_id)
    script = db.get(Script, case.script_id)
    delta_txt = ""
    if case.old_exact_total is not None and case.new_exact_total is not None:
        delta = case.new_exact_total - case.old_exact_total
        sign = "增加" if delta > 0 else ("减少" if delta < 0 else "保持不变")
        delta_txt = f"整卷精确总分由 {fmt_decimal(case.old_exact_total, 2)} 变为 {fmt_decimal(case.new_exact_total, 2)}（{sign} {fmt_decimal(abs(delta), 2)}）。"
    w = (change.weight_change or {}) if change else {}
    weight_txt = ""
    if w.get("old") and w.get("new"):
        weight_txt = "权重由 " + "、".join(
            f"{k} {w['old'].get(k)}→{w['new'].get(k)} 分" for k in w["new"]
        ) + "；"
    return (
        f"评分点 {case.point_key} 已按获准细则变更 {change.code if change else ''} 投用新细则"
        f"（{weight_txt}未改总分上限）。受影响独立意见经细目映射或重新双评迁移，"
        f"旧意见与旧裁定仅作存档、不再作为新细则正式结果。{delta_txt}"
        "整卷以同一批准适用组合重新核算，发布分仍只做一次四舍五入。"
    )


def publication_rule_context(db: Session, script: Script, current_total: Decimal | None) -> dict:
    cases = db.execute(
        select(MigrationCase).where(
            MigrationCase.script_id == script.id,
            MigrationCase.status.in_((CASE_STARTED, CASE_DONE)),
        )
    ).scalars().all()
    notes = []
    suggestions = []
    for case in cases:
        change = db.get(RuleChangeRequest, case.change_id)
        note = {
            "change_code": change.code if change else None,
            "change_id": case.change_id,
            "point_key": case.point_key,
            "status": case.status,
            "weight_change": change.weight_change if change else None,
            "old_exact_total": fmt_decimal(case.old_exact_total, 2) if case.old_exact_total is not None else None,
            "recorded_new_exact_total": fmt_decimal(case.new_exact_total, 2) if case.new_exact_total is not None else None,
            "current_exact_total": fmt_decimal(current_total, 4) if current_total is not None else None,
            "release_note": case.release_note or build_release_note(db, case),
        }
        notes.append(note)
        suggestions.append(note["release_note"])
    pending = db.execute(
        select(MigrationCase).where(
            MigrationCase.script_id == script.id, MigrationCase.status == CASE_PENDING
        )
    ).scalars().all()
    pending_changes = [
        {"change_id": c.change_id, "point_key": c.point_key,
         "change_code": db.get(RuleChangeRequest, c.change_id).code}
        for c in pending
    ]
    suggestion = " ".join(suggestions)
    return {"notes": notes, "suggestion": suggestion, "pending_changes": pending_changes}


# ---------------------------------------------------------------------------
# serialization
# ---------------------------------------------------------------------------
def _trial_view(db: Session, change: RuleChangeRequest) -> list[dict]:
    rounds = db.execute(
        select(TrialRound).where(TrialRound.change_id == change.id).order_by(TrialRound.round_no)
    ).scalars().all()
    out = []
    for r in rounds:
        tasks = db.execute(select(TrialTask).where(TrialTask.round_id == r.id)).scalars().all()
        task_views = []
        for t in tasks:
            script = db.get(Script, t.script_id)
            opinion = db.execute(
                select(TrialOpinion).where(TrialOpinion.trial_task_id == t.id)
            ).scalar_one_or_none()
            task_views.append({
                "trial_task_id": t.id,
                "script_id": t.script_id,
                "script_ref": f"匿名卷 {script.script_code}" if script else None,
                "reviewer_user_id": t.reviewer_user_id,
                "reviewer_name": _user_name(db, t.reviewer_user_id),
                "status": t.status,
                "opinion": None if opinion is None else {
                    "score": fmt_decimal(opinion.score, 2),
                    "findings": opinion.findings,
                    "comment": opinion.comment,
                    "created_at": opinion.created_at.isoformat() if opinion.created_at else None,
                },
            })
        out.append({
            "round_id": r.id,
            "round_no": r.round_no,
            "status": r.status,
            "return_reason": r.return_reason,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "tasks": task_views,
        })
    return out


def case_board(db: Session, change_id: int, case_id: int) -> dict:
    case = db.get(MigrationCase, case_id)
    change = get_change(db, change_id)
    script = db.get(Script, case.script_id)
    items = db.execute(
        select(MigrationItem).where(MigrationItem.case_id == case.id).order_by(MigrationItem.id)
    ).scalars().all()
    state = collect_script_state(db, script)
    point_state = next((p for p in state["points"] if p["point_key"] == case.point_key), None)
    return {
        "case_id": case.id,
        "script_id": script.id,
        "script_ref": f"匿名卷 {script.script_code}",
        "point_key": case.point_key,
        "status": case.status,
        "old_exact_total": fmt_decimal(case.old_exact_total, 2) if case.old_exact_total is not None else None,
        "new_exact_total": fmt_decimal(case.new_exact_total, 2) if case.new_exact_total is not None else None,
        "score_delta": fmt_decimal(case.score_delta, 2) if case.score_delta is not None else None,
        "release_note": case.release_note,
        "point_state": point_state,
        "script_ready": state["ready"],
        "items": [_migration_item_view(db, mi) for mi in items],
    }


def _migration_item_view(db: Session, mi: MigrationItem) -> dict:
    retrial_task = db.get(Task, mi.retrial_task_id) if mi.retrial_task_id else None
    return {
        "migration_item_id": mi.id,
        "origin_item_id": mi.origin_item_id,
        "origin_submission_id": mi.origin_submission_id,
        "reviewer_name": _user_name(db, mi.origin_reviewer_user_id),
        "old_score": fmt_decimal(mi.old_score, 2),
        "old_findings": mi.old_findings,
        "has_detail": mi.has_detail,
        "mappable": mi.mappable,
        "unmappable_reason": mi.unmappable_reason,
        "mapping_score": fmt_decimal(mi.mapping_score, 2) if mi.mapping_score is not None else None,
        "route": mi.route,
        "route_label": ROUTE_LABELS.get(mi.route, mi.route),
        "state": mi.state,
        "candidate_score": fmt_decimal(mi.candidate_score, 2) if mi.candidate_score is not None else None,
        "candidate_submission_id": mi.candidate_submission_id,
        "retrial_task_id": mi.retrial_task_id,
        "retrial_task_status": retrial_task.status if retrial_task else None,
        "block_reason": mi.block_reason,
    }


def change_detail(db: Session, change_id: int) -> dict:
    change = get_change(db, change_id)
    subject = db.get(__import__("app.models", fromlist=["Subject"]).Subject, change.subject_id)
    scope_scripts = []
    for sid in change.scope_session_ids or []:
        s = db.get(Script, sid)
        if s is not None:
            scope_scripts.append({"script_id": s.id, "script_ref": f"匿名卷 {s.script_code}"})
    cases = db.execute(
        select(MigrationCase).where(MigrationCase.change_id == change.id).order_by(MigrationCase.id)
    ).scalars().all()
    return {
        "id": change.id,
        "code": change.code,
        "title": change.title,
        "status": change.status,
        "status_label": CHANGE_STATUS_LABELS.get(change.status, change.status),
        "subject_id": change.subject_id,
        "subject_name": subject.name if subject else None,
        "rubric_id": change.rubric_id,
        "point_key": change.point_key,
        "change_summary": change.change_summary,
        "changed_conditions": change.changed_conditions or [],
        "weight_change": change.weight_change,
        "effective_scope": change.effective_scope,
        "scope_session_ids": change.scope_session_ids or [],
        "scope_scripts": scope_scripts,
        "old_rule": change.old_rule,
        "new_rule": change.new_rule,
        "mapping_spec": change.mapping_spec,
        "mapping_approved": change.mapping_approved,
        "trial_summary": change.trial_summary,
        "approval_note": change.approval_note,
        "approved_at": change.approved_at.isoformat() if change.approved_at else None,
        "created_at": change.created_at.isoformat() if change.created_at else None,
        "rounds": _trial_view(db, change),
        "plan_preview": plan_preview(db, change),
        "cases": [case_board(db, change.id, c.id) for c in cases],
    }


def list_changes(db: Session) -> list[dict]:
    rows = db.execute(select(RuleChangeRequest).order_by(RuleChangeRequest.id.desc())).scalars().all()
    out = []
    for c in rows:
        case_count = db.execute(
            select(func.count(MigrationCase.id)).where(MigrationCase.change_id == c.id)
        ).scalar() or 0
        done_count = db.execute(
            select(func.count(MigrationCase.id)).where(
                MigrationCase.change_id == c.id, MigrationCase.status == CASE_DONE
            )
        ).scalar() or 0
        out.append({
            "id": c.id,
            "code": c.code,
            "title": c.title,
            "status": c.status,
            "status_label": CHANGE_STATUS_LABELS.get(c.status, c.status),
            "point_key": c.point_key,
            "subject_id": c.subject_id,
            "scope_count": len(c.scope_session_ids or []),
            "case_count": case_count,
            "done_count": done_count,
            "mapping_approved": c.mapping_approved,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        })
    return out


def options(db: Session) -> dict:
    from ..models import Subject

    subjects = []
    for s in db.execute(select(Subject).order_by(Subject.id)).scalars():
        rubrics = db.execute(select(Rubric).where(Rubric.subject_id == s.id)).scalars().all()
        subjects.append({
            "id": s.id, "code": s.code, "name": s.name,
            "rubrics": [{
                "id": r.id, "code": r.code, "name": r.name,
                "diff_threshold": str(r.diff_threshold),
                "points": [{
                    "point_key": p.point_key, "title": p.title, "criteria": p.criteria,
                    "max_score": fmt_decimal(p.max_score, 2), "step": fmt_decimal(p.step, 2),
                } for p in r.points],
            } for r in rubrics],
        })
    scripts = [{
        "script_id": s.id,
        "script_ref": f"匿名卷 {s.script_code}",
        "subject_id": s.subject_id,
        "rubric_id": s.rubric_id,
        "point_keys": [p.point_key for p in s.rubric.points],
    } for s in db.execute(select(Script).order_by(Script.id)).scalars()]
    reviewers = [{
        "user_id": u.id, "display_name": u.display_name,
    } for u in db.execute(
        select(User).where(User.role == "REVIEWER", User.is_active.is_(True)).order_by(User.id)
    ).scalars()]
    return {"subjects": subjects, "scripts": scripts, "reviewers": reviewers}


def supervisor_board(db: Session) -> dict:
    todos: list[dict] = []
    for c in db.execute(select(RuleChangeRequest).order_by(RuleChangeRequest.id)).scalars():
        base = {"change_id": c.id, "code": c.code, "point_key": c.point_key}
        if c.status == CHANGE_DRAFT:
            todos.append({**base, "kind": "DRAFT", "severity": "info",
                          "message": "变更申请待安排对照试评"})
        elif c.status == CHANGE_TRIAL_RETURNED:
            todos.append({**base, "kind": "TRIAL_RETURNED", "severity": "danger",
                          "message": "试评已退回：请按退回意见调整后重新开放试评"})
        elif c.status == CHANGE_TRIAL_OPEN:
            pending = db.execute(
                select(func.count(TrialTask.id)).where(
                    TrialTask.change_id == c.id, TrialTask.status == TRIAL_TASK_PENDING
                )
            ).scalar() or 0
            todos.append({**base, "kind": "TRIAL_OPEN", "severity": "info",
                          "message": f"对照试评进行中，尚有 {pending} 份试评意见未提交"})
        elif c.status == CHANGE_TRIAL_CLOSED:
            todos.append({**base, "kind": "APPROVE", "severity": "warning",
                          "message": "试评已完成，待确认迁移计划与批准投用"})
        elif c.status in (CHANGE_APPROVED, CHANGE_COMPLETED):
            cases = db.execute(
                select(MigrationCase).where(MigrationCase.change_id == c.id)
            ).scalars().all()
            for case in cases:
                script = db.get(Script, case.script_id)
                ref = f"匿名卷 {script.script_code}" if script else str(case.script_id)
                blocked = db.execute(
                    select(MigrationItem).where(
                        MigrationItem.case_id == case.id,
                        MigrationItem.state == MIG_ITEM_BLOCKED,
                    )
                ).scalars().all()
                for mi in blocked:
                    todos.append({**base, "kind": "BLOCKED_WITHDRAWN", "severity": "danger",
                                  "script_id": case.script_id, "script_ref": ref,
                                  "case_id": case.id, "migration_item_id": mi.id,
                                  "message": f"{ref} 原意见 #{mi.origin_item_id} 无法映射：{mi.block_reason}；请改走重评"})
                if case.status != CASE_DONE:
                    state = collect_script_state(db, script) if script else None
                    ps = next((p for p in (state["points"] if state else [])
                               if p["point_key"] == c.point_key), None)
                    status = ps["status"] if ps else case.status
                    if status in ("DISPUTE_OPEN",):
                        todos.append({**base, "kind": "NEW_DISPUTE_ASSIGN", "severity": "warning",
                                      "script_id": case.script_id, "script_ref": ref, "case_id": case.id,
                                      "message": f"{ref} 新细则双评分歧待派发员分配裁定"})
                    elif status == "DISPUTE_ASSIGNED":
                        todos.append({**base, "kind": "NEW_DISPUTE_ADJUDICATE", "severity": "warning",
                                      "script_id": case.script_id, "script_ref": ref, "case_id": case.id,
                                      "message": f"{ref} 新细则分歧裁定中，需等待专家按新细则裁定"})
                    elif status in ("INCOMPLETE", "ONE_SUBMISSION", "NO_TASK"):
                        open_tasks = db.execute(
                            select(func.count(Task.id)).where(
                                Task.rule_change_id == c.id,
                                Task.script_id == case.script_id,
                                Task.status.in_(("OPEN", "CLAIMED", "DRAFT")),
                            )
                        ).scalar() or 0
                        todos.append({**base, "kind": "WAIT_RETRIAL", "severity": "info",
                                      "script_id": case.script_id, "script_ref": ref, "case_id": case.id,
                                      "message": f"{ref} 迁移未完成（{status}），{open_tasks} 个重评任务待完成"})
                    else:
                        todos.append({**base, "kind": "REFRESH_CASE", "severity": "info",
                                      "script_id": case.script_id, "script_ref": ref, "case_id": case.id,
                                      "message": f"{ref} 可核对并收尾迁移结果"})
                else:
                    # ready but publication may need republish
                    pub = None
                    from .resolution import current_publication

                    pub = current_publication(db, case.script_id)
                    if pub is not None and pub.status == "INVALIDATED":
                        todos.append({**base, "kind": "REPUBLISH", "severity": "warning",
                                      "script_id": case.script_id, "script_ref": ref, "case_id": case.id,
                                      "message": f"{ref} 成绩已按新细则变化，发布旧快照已失效，需发布复核员重新发布并附变更说明"})
    return {"changes": list_changes(db), "todos": todos, "pending_count": len(todos)}
