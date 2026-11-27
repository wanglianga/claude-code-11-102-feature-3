from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_ADJUDICATE,
    DISPUTE_ADJUDICATED,
    DISPUTE_ASSIGNED,
    DISPUTE_OPEN,
    DISPUTE_STALE,
    DISPUTE_SUPERSEDED,
    REVIEWER_ANON_LABELS,
    SUBMISSION_VALID,
)
from ..errors import bad_request, conflict, forbidden, not_found, precondition
from ..models import (
    Dispute,
    Script,
    Submission,
    SubmissionItem,
    User,
)
from ..scoring import (
    ScoreValidationError,
    fmt_decimal,
    to_decimal,
    validate_adjudication_score,
)
from .common import active_qualification, audit, lock_script, point_by_key
from .resolution import (
    collect_script_state,
    recompute_point,
    sync_publication_validity,
    sync_script_status,
    valid_submissions,
)


def _say(label_slot: int, sub: Submission, item: SubmissionItem) -> dict:
    return {
        "anonymous_label": REVIEWER_ANON_LABELS[label_slot % len(REVIEWER_ANON_LABELS)],
        "score": fmt_decimal(item.score, 2),
        "comment": item.comment,
        "submitted_at": sub.submitted_at.isoformat() if sub.submitted_at else None,
    }


def _dispute_or_404(db: Session, dispute_id: int) -> Dispute:
    dispute = db.get(Dispute, dispute_id)
    if dispute is None:
        raise not_found("裁定事项不存在")
    return dispute


def _assert_adjudicator_eligible(db: Session, dispute: Dispute, script: Script, user: User) -> None:
    point = point_by_key(script, dispute.point_key)
    if point is None:
        raise precondition("评分点不存在于细则", "UNKNOWN_POINT")
    if active_qualification(db, user.id, script.subject_id, dispute.point_key, CAPABILITY_ADJUDICATE) is None:
        raise precondition(
            f"该专家未具备评分点 {dispute.point_key} 的有效裁定资格",
            "ADJUDICATOR_NOT_QUALIFIED",
            point_key=dispute.point_key,
        )
    reviewer_person_ids = {
        s.reviewer_person_id
        for s in db.execute(
            select(Submission).where(
                Submission.script_id == script.id,
                Submission.status == SUBMISSION_VALID,
            )
        ).scalars()
        if any(i.point_key == dispute.point_key for i in s.items)
    }
    if user.person_id in reviewer_person_ids:
        raise forbidden("该专家已参与本评分点的评阅，不能同时担任裁定人", "ADJUDICATOR_CONFLICT")


def open_disputes(db: Session) -> list[dict]:
    rows = db.execute(
        select(Dispute).where(Dispute.status.in_((DISPUTE_OPEN, DISPUTE_ASSIGNED))).order_by(Dispute.created_at)
    ).scalars().all()
    out = []
    for d in rows:
        script = db.get(Script, d.script_id)
        point = point_by_key(script, d.point_key) if script else None
        out.append(
            {
                "dispute_id": d.id,
                "script_id": d.script_id,
                "script_ref": f"匿名卷 {script.script_code}" if script else None,
                "point_key": d.point_key,
                "point_title": point.title if point else None,
                "status": d.status,
                "score_a": fmt_decimal(d.score_a, 2),
                "score_b": fmt_decimal(d.score_b, 2),
                "diff": fmt_decimal(d.diff, 2),
                "range_min": "0.00",
                "range_max": fmt_decimal(point.max_score, 2) if point else None,
                "adjudicator_user_id": d.adjudicator_user_id,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
        )
    return out


def dispute_detail(db: Session, *, actor: User, dispute_id: int) -> dict:
    dispute = _dispute_or_404(db, dispute_id)
    script = db.get(Script, dispute.script_id)
    point = point_by_key(script, dispute.point_key)
    rows = valid_submissions(db, script.id, dispute.point_key)
    opinions = []
    for sub, item in rows:
        if sub.id in (dispute.submission_a_id, dispute.submission_b_id):
            opinions.append(_say(0 if sub.id == dispute.submission_a_id else 1, sub, item))
    return {
        "dispute_id": dispute.id,
        "script_id": script.id,
        "script_ref": f"匿名卷 {script.script_code}",
        "point_key": dispute.point_key,
        "point_title": point.title if point else None,
        "criteria": point.criteria if point else None,
        "range_min": "0.00",
        "range_max": fmt_decimal(point.max_score, 2) if point else None,
        "status": dispute.status,
        "assigned_to_me": dispute.adjudicator_user_id == actor.id,
        "answer_excerpt": (script.answer_excerpts or {}).get(dispute.point_key) or script.answer_text,
        "opinions": opinions,
        "final_score": fmt_decimal(dispute.final_score, 2) if dispute.final_score is not None else None,
        "reason": dispute.reason,
    }


def assign_adjudicator(db: Session, *, actor: User, dispute_id: int, adjudicator_user_id: int) -> dict:
    dispute = _dispute_or_404(db, dispute_id)
    if dispute.status not in (DISPUTE_OPEN, DISPUTE_ASSIGNED):
        raise conflict("该裁定事项当前不可分配", "DISPUTE_NOT_ASSIGNABLE", status=dispute.status)
    script = lock_script(db, dispute.script_id)
    user = db.get(User, adjudicator_user_id)
    if user is None or not user.is_active or user.role not in ("ADJUDICATOR", "REVIEWER"):
        raise bad_request("裁定专家账号无效", "ADJUDICATOR_INVALID")
    _assert_adjudicator_eligible(db, dispute, script, user)

    if dispute.status == DISPUTE_ASSIGNED and dispute.adjudicator_user_id == user.id:
        return {"dispute_id": dispute.id, "status": dispute.status, "adjudicator_user_id": user.id}

    # Fast, deterministic check for the "last available expert" race across
    # different scripts; the partial unique index is the concurrency backstop.
    busy = db.execute(
        select(Dispute).where(
            Dispute.adjudicator_person_id == user.person_id,
            Dispute.status == DISPUTE_ASSIGNED,
            Dispute.id != dispute.id,
        )
    ).scalars().first()
    if busy is not None:
        raise conflict(
            "该专家已被指派给另一项进行中的裁定，请选择其他未参与的专家",
            "ADJUDICATOR_BUSY",
            adjudicator_user_id=user.id,
            busy_dispute_id=busy.id,
        )

    dispute.status = DISPUTE_ASSIGNED
    dispute.adjudicator_user_id = user.id
    dispute.adjudicator_person_id = user.person_id
    dispute.assigned_by = actor.id
    dispute.assigned_at = datetime.now(timezone.utc)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict(
            "该专家已被指派给另一项进行中的裁定，请选择其他未参与的专家",
            "ADJUDICATOR_BUSY",
            adjudicator_user_id=user.id,
        ) from exc
    audit(
        db,
        actor_user_id=actor.id,
        action="adjudicator_assigned",
        entity_type="dispute",
        entity_id=dispute.id,
        detail={"adjudicator_user_id": user.id, "person_id": user.person_id},
    )
    db.commit()
    return {"dispute_id": dispute.id, "status": dispute.status, "adjudicator_user_id": user.id}


def adjudicate(db: Session, *, actor: User, dispute_id: int, final_score, reason: str) -> dict:
    dispute = _dispute_or_404(db, dispute_id)
    if dispute.status == DISPUTE_ADJUDICATED:
        raise conflict("该裁定事项已完成裁定", "ALREADY_ADJUDICATED")
    if dispute.status not in (DISPUTE_ASSIGNED, DISPUTE_OPEN):
        raise conflict("该裁定事项已失效，不能裁定", "DISPUTE_STALE", status=dispute.status)
    if dispute.adjudicator_user_id != actor.id:
        raise forbidden("只有被指派的裁定专家可以提交裁定")
    script = lock_script(db, dispute.script_id)
    # Re-derive the point from current material before accepting the decision;
    # if the material changed the dispute would have become STALE/SUPERSEDED.
    state = recompute_point(db, script, dispute.point_key)
    if dispute.status in (DISPUTE_STALE, DISPUTE_SUPERSEDED) or dispute.status != DISPUTE_ASSIGNED:
        raise conflict("评分材料已变化，本次裁定失效，请以最新分歧为准", "DISPUTE_NO_LONGER_CURRENT")
    if state.get("dispute_id") != dispute.id:
        raise conflict("评分材料已变化，本次裁定对应的分歧已不是当前分歧", "DISPUTE_NO_LONGER_CURRENT")
    point = point_by_key(script, dispute.point_key)
    try:
        score = validate_adjudication_score(final_score, max_score=to_decimal(point.max_score))
    except ScoreValidationError as exc:
        raise bad_request(str(exc), "INVALID_ADJUDICATION_SCORE") from exc
    if not reason or len(reason.strip()) < 5:
        raise bad_request("裁定必须写明理由（至少 5 个字符）", "MISSING_REASON")

    dispute.final_score = score
    dispute.reason = reason.strip()
    dispute.status = DISPUTE_ADJUDICATED
    dispute.adjudicated_at = datetime.now(timezone.utc)
    # Free the adjudicator slot for future disputes.
    dispute.adjudicator_person_id = None
    db.flush()

    recompute_point(db, script, dispute.point_key)
    sync_publication_validity(db, script)
    sync_script_status(db, script)
    state_after = collect_script_state(db, script)
    audit(
        db,
        actor_user_id=actor.id,
        action="adjudication_submitted",
        entity_type="dispute",
        entity_id=dispute.id,
        detail={
            "point_key": dispute.point_key,
            "final_score": str(score),
            "score_a": str(dispute.score_a),
            "score_b": str(dispute.score_b),
        },
    )
    db.commit()
    return {
        "dispute_id": dispute.id,
        "status": dispute.status,
        "final_score": fmt_decimal(score, 2),
        "script_ready": state_after["ready"],
        "unresolved": state_after["unresolved"],
    }


def my_adjudications(db: Session, actor: User) -> list[dict]:
    rows = db.execute(
        select(Dispute)
        .where(Dispute.adjudicator_user_id == actor.id, Dispute.status == DISPUTE_ASSIGNED)
        .order_by(Dispute.assigned_at)
    ).scalars().all()
    out = []
    for d in rows:
        script = db.get(Script, d.script_id)
        point = point_by_key(script, d.point_key)
        out.append(
            {
                "dispute_id": d.id,
                "script_ref": f"匿名卷 {script.script_code}",
                "point_key": d.point_key,
                "point_title": point.title if point else None,
                "score_a": fmt_decimal(d.score_a, 2),
                "score_b": fmt_decimal(d.score_b, 2),
                "diff": fmt_decimal(d.diff, 2),
                "assigned_at": d.assigned_at.isoformat() if d.assigned_at else None,
            }
        )
    return out
