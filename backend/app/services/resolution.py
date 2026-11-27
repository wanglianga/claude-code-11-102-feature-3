from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    DISPUTE_ADJUDICATED,
    DISPUTE_ASSIGNED,
    DISPUTE_OPEN,
    DISPUTE_STALE,
    DISPUTE_SUPERSEDED,
    ITEM_VALID,
    POINT_ADJUDICATED,
    POINT_DISPUTE_ASSIGNED,
    POINT_DISPUTE_OPEN,
    POINT_INCOMPLETE,
    POINT_MEAN_RESOLVED,
    POINT_NO_TASK,
    POINT_ONE_SUBMISSION,
    PUBLICATION_APPROVED,
    PUBLICATION_INVALIDATED,
    SOURCE_ADJUDICATION,
    SOURCE_MEAN,
    SUBMISSION_VALID,
    TASK_ACTIVE_STATUSES,
)
from ..models import (
    Dispute,
    PointResolution,
    Publication,
    Script,
    Submission,
    SubmissionItem,
    Task,
)
from ..scoring import DIFF_THRESHOLD, exact_total, score_diff, to_decimal
from .common import (
    get_plan,
    point_resolution,
    point_keys_of,
    rubric_points,
)

RESOLVED_STATUSES = (POINT_MEAN_RESOLVED, POINT_ADJUDICATED)
ZERO = Decimal("0")
Q4 = Decimal("0.0001")


def valid_submissions(
    db: Session, script_id: int, point_key: str, plan_id: int | None = None
) -> list[tuple[Submission, SubmissionItem]]:
    """VALID submissions for a point that originate from ACTIVE tasks only.

    A cancelled task may already have a stored submission row (the spec's
    "cancel then old submission" case).  Because we filter on the *task* status
    rather than only on ``Submission.status``, such a row can never count.
    """
    stmt = (
        select(Submission, SubmissionItem)
        .join(SubmissionItem, SubmissionItem.submission_id == Submission.id)
        .join(Task, Task.id == Submission.task_id)
        .where(
            Submission.script_id == script_id,
            SubmissionItem.point_key == point_key,
            SubmissionItem.item_status == ITEM_VALID,
            Submission.status == SUBMISSION_VALID,
            Task.status.in_(TASK_ACTIVE_STATUSES),
        )
        .order_by(Submission.submitted_at, Submission.id)
    )
    if plan_id is not None:
        stmt = stmt.where(Task.plan_id == plan_id)
    return list(db.execute(stmt).all())


def _active_disputes(db: Session, script_id: int, point_key: str) -> list[Dispute]:
    return list(
        db.execute(
            select(Dispute).where(
                Dispute.script_id == script_id,
                Dispute.point_key == point_key,
                Dispute.status != DISPUTE_STALE,
            )
        ).scalars()
    )


def _record_resolution(
    db: Session,
    *,
    script_id: int,
    point_key: str,
    status: str,
    source: str | None = None,
    effective_score: Decimal | None = None,
    mean: Decimal | None = None,
    sub_a: int | None = None,
    sub_b: int | None = None,
    dispute_id: int | None = None,
) -> PointResolution:
    row = point_resolution(db, script_id, point_key)
    if row is None:
        row = PointResolution(script_id=script_id, point_key=point_key)
        db.add(row)
    row.status = status
    row.source = source
    row.mean_exact = mean.quantize(Q4) if mean is not None else None
    row.effective_score = effective_score.quantize(Q4) if effective_score is not None else None
    row.submission_a_id = sub_a
    row.submission_b_id = sub_b
    row.dispute_id = dispute_id
    return row


def _supersede(db: Session, disputes: list[Dispute], *, adjudicated_becomes: str) -> None:
    for d in disputes:
        if d.status == DISPUTE_ADJUDICATED:
            d.status = adjudicated_becomes
        elif d.status != DISPUTE_STALE and d.status != DISPUTE_SUPERSEDED:
            d.status = DISPUTE_STALE
        if d.status != DISPUTE_ADJUDICATED:
            d.adjudicator_person_id = None
            d.adjudicator_user_id = None
        d.updated_at = datetime.now(timezone.utc)


def recompute_point(db: Session, script: Script, point_key: str) -> dict:
    """Re-derive a point's effective state from current, valid material."""
    plan = get_plan(db, script.id)
    plan_id = plan.id if plan else None
    rows = valid_submissions(db, script.id, point_key, plan_id)
    disputes = _active_disputes(db, script.id, point_key)

    if not rows:
        _supersede(db, disputes, adjudicated_becomes=DISPUTE_SUPERSEDED)
        status = POINT_NO_TASK if plan is None else POINT_INCOMPLETE
        _record_resolution(db, script_id=script.id, point_key=point_key, status=status)
        return {"point_key": point_key, "status": status, "resolved": False}

    if len(rows) == 1:
        sub, _item = rows[0]
        _supersede(db, disputes, adjudicated_becomes=DISPUTE_SUPERSEDED)
        _record_resolution(
            db, script_id=script.id, point_key=point_key, status=POINT_ONE_SUBMISSION,
            sub_a=sub.id,
        )
        return {"point_key": point_key, "status": POINT_ONE_SUBMISSION, "resolved": False,
                "waiting_second": True}

    sub_a, item_a = rows[0]
    sub_b, item_b = rows[1]
    a = to_decimal(item_a.score)
    b = to_decimal(item_b.score)
    diff = score_diff(a, b)
    threshold = to_decimal(script.rubric.diff_threshold or DIFF_THRESHOLD)

    if diff <= threshold:
        _supersede(db, disputes, adjudicated_becomes=DISPUTE_SUPERSEDED)
        mean = (a + b) / 2
        _record_resolution(
            db, script_id=script.id, point_key=point_key, status=POINT_MEAN_RESOLVED,
            source=SOURCE_MEAN, effective_score=mean, mean=mean,
            sub_a=sub_a.id, sub_b=sub_b.id,
        )
        return {"point_key": point_key, "status": POINT_MEAN_RESOLVED, "resolved": True,
                "mean_exact": str(mean)}

    # diff > threshold -> adjudication by a third expert.
    existing: Dispute | None = None
    for d in disputes:
        if d.status == DISPUTE_STALE:
            continue
        if d.submission_a_id == sub_a.id and d.submission_b_id == sub_b.id and d.status in (
            DISPUTE_OPEN, DISPUTE_ASSIGNED, DISPUTE_ADJUDICATED
        ):
            existing = d
            break

    if existing is None:
        # A different pair now disagrees; supersede any prior decision.
        _supersede(db, disputes, adjudicated_becomes=DISPUTE_SUPERSEDED)
        dispute = Dispute(
            script_id=script.id,
            point_key=point_key,
            submission_a_id=sub_a.id,
            submission_b_id=sub_b.id,
            score_a=a,
            score_b=b,
            diff=diff,
            status=DISPUTE_OPEN,
        )
        db.add(dispute)
        db.flush()
        _record_resolution(
            db, script_id=script.id, point_key=point_key, status=POINT_DISPUTE_OPEN,
            sub_a=sub_a.id, sub_b=sub_b.id, dispute_id=dispute.id,
        )
        return {"point_key": point_key, "status": POINT_DISPUTE_OPEN, "resolved": False,
                "dispute_id": dispute.id}

    # Keep the same dispute but refresh its stored snapshot of the pair.
    existing.score_a = a
    existing.score_b = b
    existing.diff = diff
    existing.updated_at = datetime.now(timezone.utc)

    if existing.status == DISPUTE_ADJUDICATED and existing.final_score is not None:
        _record_resolution(
            db, script_id=script.id, point_key=point_key, status=POINT_ADJUDICATED,
            source=SOURCE_ADJUDICATION, effective_score=to_decimal(existing.final_score),
            sub_a=sub_a.id, sub_b=sub_b.id, dispute_id=existing.id,
        )
        return {"point_key": point_key, "status": POINT_ADJUDICATED, "resolved": True,
                "dispute_id": existing.id}

    status = POINT_DISPUTE_ASSIGNED if existing.status == DISPUTE_ASSIGNED else POINT_DISPUTE_OPEN
    _record_resolution(
        db, script_id=script.id, point_key=point_key, status=status,
        sub_a=sub_a.id, sub_b=sub_b.id, dispute_id=existing.id,
    )
    return {"point_key": point_key, "status": status, "resolved": False, "dispute_id": existing.id}


def point_status(db: Session, script: Script) -> list[dict]:
    out = []
    for p in rubric_points(script):
        res = point_resolution(db, script.id, p.point_key)
        out.append(
            {
                "point_key": p.point_key,
                "title": p.title,
                "criteria": p.criteria,
                "max_score": f"{to_decimal(p.max_score):.2f}",
                "step": f"{to_decimal(p.step):.2f}",
                "estimated_minutes": p.estimated_minutes,
                "status": res.status if res else POINT_NO_TASK,
                "source": res.source if res else None,
                "mean_exact": f"{res.mean_exact:.4f}" if res and res.mean_exact is not None else None,
                "effective_score": f"{res.effective_score:.4f}" if res and res.effective_score is not None else None,
                "dispute_id": res.dispute_id if res else None,
            }
        )
    return out


def collect_script_state(db: Session, script: Script) -> dict:
    points = point_status(db, script)
    unresolved = [p["point_key"] for p in points if p["status"] not in RESOLVED_STATUSES]
    return {"points": points, "unresolved": unresolved, "ready": len(unresolved) == 0}


def publication_payload(db: Session, script: Script) -> dict:
    state = collect_script_state(db, script)
    scores = [to_decimal(p["effective_score"]) for p in state["points"] if p["effective_score"]]
    total = exact_total(scores) if state["ready"] else None
    # Rule-change release notes / score deltas are part of the frozen snapshot so
    # a publication cannot silently drop the change explanation.
    from .rule_change import publication_rule_context

    rule_ctx = publication_rule_context(db, script, total)
    payload = {
        "script_id": script.id,
        "script_code": script.script_code,
        "score_revision": script.score_revision,
        "points": [
            {
                "point_key": p["point_key"],
                "title": p["title"],
                "max_score": p["max_score"],
                "step": p["step"],
                "status": p["status"],
                "source": p["source"],
                "effective_score": p["effective_score"],
                "mean_exact": p["mean_exact"],
            }
            for p in state["points"]
        ],
        "exact_total": f"{total:.4f}" if total is not None else None,
        "ready": state["ready"],
        "unresolved": state["unresolved"],
        "rule_change_notes": rule_ctx["notes"],
        "rule_change_release_note": rule_ctx["suggestion"],
        "pending_rule_changes": rule_ctx["pending_changes"],
    }
    payload["snapshot_hash"] = snapshot_hash(payload)
    return payload


def snapshot_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:40]


def current_publication(db: Session, script_id: int) -> Publication | None:
    return db.execute(
        select(Publication)
        .where(Publication.script_id == script_id)
        .order_by(Publication.id.desc())
    ).scalars().first()


def _core(payload: dict) -> dict:
    return {k: v for k, v in payload.items() if k != "snapshot_hash"}


def sync_publication_validity(db: Session, script: Script) -> Publication | None:
    """Invalidate an approved publication if the scoring basis has changed."""
    pub = current_publication(db, script.id)
    if pub is None or pub.status != PUBLICATION_APPROVED:
        return pub
    live = publication_payload(db, script)
    live_matches = snapshot_hash(_core(live)) == pub.snapshot_hash
    frozen_matches = True
    if pub.snapshot:
        frozen_matches = snapshot_hash(_core(pub.snapshot)) == pub.snapshot_hash
    if not live_matches or not frozen_matches:
        pub.status = PUBLICATION_INVALIDATED
        pub.invalidated_at = datetime.now(timezone.utc)
        pub.invalidated_reason = "评分材料在发布后发生变化，需重新复核发布"
    return pub


def sync_script_status(db: Session, script: Script) -> str:
    """Keep the script's coarse status consistent with its publication state."""
    state = collect_script_state(db, script)
    pub = current_publication(db, script.id)
    if pub is not None and pub.status == PUBLICATION_APPROVED and state["ready"]:
        script.status = "PUBLISHED"
    elif state["ready"]:
        script.status = "READY"
    else:
        script.status = "REVIEWING"
    return script.status


def recompute_script(db: Session, script: Script, *, bump_revision: bool = True) -> dict:
    if bump_revision:
        script.score_revision = int(script.score_revision or 0) + 1
    for key in point_keys_of(script):
        recompute_point(db, script, key)
    sync_publication_validity(db, script)
    sync_script_status(db, script)
    return collect_script_state(db, script)
