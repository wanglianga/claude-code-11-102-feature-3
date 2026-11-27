from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    POINT_ADJUDICATED,
    POINT_STATUS_LABELS as _POINT_LABELS,
    POINT_MEAN_RESOLVED,
    PUBLICATION_APPROVED,
    ROLE_PUBLISHER,
    SCRIPT_LABELS,
)
from ..errors import bad_request, conflict, forbidden, precondition
from ..models import (
    CandidateIdentityMap,
    Publication,
    PublicationPreview,
    Script,
    User,
)
from ..scoring import fmt_exact_total, round_half_up_nonnegative, to_decimal
from .common import audit, get_plan
from .resolution import (
    collect_script_state,
    current_publication,
    publication_payload,
    sync_publication_validity,
)

READY_STATUSES = (POINT_MEAN_RESOLVED, POINT_ADJUDICATED)


def describe_rounding(exact: Decimal, published: int) -> str:
    whole = int(exact)
    fraction = exact - whole
    if fraction >= Decimal("0.5"):
        return f"精确总分 {exact:.2f}：小数部分 {fraction:.2f} ≥ 0.5，进 1 → {published}"
    return f"精确总分 {exact:.2f}：小数部分 {fraction:.2f} < 0.5，舍去 → {published}"


def incomplete_list(db: Session) -> list[dict]:
    scripts = db.execute(select(Script).order_by(Script.id)).scalars().all()
    out = []
    for script in scripts:
        state = collect_script_state(db, script)
        if state["ready"]:
            continue
        plan = get_plan(db, script.id)
        pub = current_publication(db, script.id)
        out.append(
            {
                "script_id": script.id,
                "script_ref": f"匿名卷 {script.script_code}",
                "status": script.status,
                "status_label": SCRIPT_LABELS.get(script.status, script.status),
                "mode": plan.mode if plan else None,
                "unresolved_points": [
                    {
                        "point_key": p["point_key"],
                        "title": p["title"],
                        "status": p["status"],
                        "status_label": _POINT_LABELS.get(p["status"], p["status"]),
                    }
                    for p in state["points"]
                    if p["status"] not in READY_STATUSES
                ],
                "published": pub.status if pub else None,
            }
        )
    return out


def workload_summary(db: Session) -> dict:
    dispatching = []  # scripts awaiting publish decisions
    scripts = db.execute(select(Script).order_by(Script.id)).scalars().all()
    rows = []
    for script in scripts:
        plan = get_plan(db, script.id)
        state = collect_script_state(db, script)
        pub = current_publication(db, script.id)
        rows.append(
            {
                "script_id": script.id,
                "script_ref": f"匿名卷 {script.script_code}",
                "mode": plan.mode if plan else None,
                "ready": state["ready"],
                "unresolved": state["unresolved"],
                "script_status": script.status,
                "publication_status": pub.status if pub else None,
            }
        )
    return {"scripts": rows}


def publication_preview(db: Session, *, actor: User, script_id: int) -> dict:
    script = db.get(Script, script_id)
    if script is None:
        from ..errors import not_found

        raise not_found("答卷不存在")
    state = collect_script_state(db, script)
    payload = publication_payload(db, script)
    if not state["ready"]:
        return {
            "script_id": script.id,
            "ready": False,
            "unresolved": state["unresolved"],
            "points": state["points"],
            "message": "未齐双评或未结裁定，不得发布总分",
        }
    exact = to_decimal(payload["exact_total"])
    published = round_half_up_nonnegative(exact)
    preview = {
        "script_id": script.id,
        "ready": True,
        "points": payload["points"],
        "exact_total": payload["exact_total"],
        "published_score": published,
        "rounding_note": describe_rounding(exact, published),
        "snapshot_hash": payload["snapshot_hash"],
        "rule_change_notes": payload.get("rule_change_notes", []),
        "release_note_suggestion": payload.get("rule_change_release_note", ""),
        "pending_rule_changes": payload.get("pending_rule_changes", []),
    }
    existing = db.execute(
        select(PublicationPreview).where(
            PublicationPreview.script_id == script.id,
            PublicationPreview.snapshot_hash == payload["snapshot_hash"],
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            PublicationPreview(
                script_id=script.id,
                snapshot_hash=payload["snapshot_hash"],
                payload=preview,
                created_by=actor.id,
            )
        )
        db.commit()
    return preview


def publish(db: Session, *, actor: User, script_id: int, explanation: str, expected_snapshot_hash: str | None) -> dict:
    if actor.role != ROLE_PUBLISHER:
        raise forbidden("只有发布复核员可以批准发布")
    script = db.get(Script, script_id)
    if script is None:
        from ..errors import not_found

        raise not_found("答卷不存在")
    pub = current_publication(db, script.id)
    if pub is not None and pub.status == PUBLICATION_APPROVED:
        raise conflict("该答卷已发布，不能重复发布", "ALREADY_PUBLISHED")
    sync_publication_validity(db, script)
    state = collect_script_state(db, script)
    if not state["ready"]:
        raise precondition(
            "存在未齐双评或未结裁定的评分点，不得发布总分",
            "SCRIPT_NOT_READY",
            unresolved=state["unresolved"],
        )
    payload = publication_payload(db, script)
    if expected_snapshot_hash and payload["snapshot_hash"] != expected_snapshot_hash:
        raise conflict(
            "评分快照在复核期间发生变化，请刷新预览后重新确认发布",
            "SNAPSHOT_CHANGED",
            current_snapshot_hash=payload["snapshot_hash"],
        )
    # Confirm the preview the reviewer actually approved is still current.
    preview = db.execute(
        select(PublicationPreview).where(
            PublicationPreview.script_id == script.id,
            PublicationPreview.snapshot_hash == payload["snapshot_hash"],
        )
    ).scalar_one_or_none()
    if preview is None:
        # Force an explicit re-confirmation rather than silently publishing a
        # snapshot nobody saw; the caller can fetch /preview then retry.
        raise conflict(
            "请先刷新发布预览并确认当前评分快照",
            "PREVIEW_REQUIRED",
            current_snapshot_hash=payload["snapshot_hash"],
        )

    exact = to_decimal(payload["exact_total"])
    published_score = round_half_up_nonnegative(exact)
    explain = explanation.strip()
    if len(explain) < 10:
        raise bad_request("发布解释至少需要 10 个字符", "EXPLANATION_TOO_SHORT")
    publication = Publication(
        script_id=script.id,
        exact_total=exact,
        published_score=published_score,
        breakdown={
            "score_revision": script.score_revision,
            "points": payload["points"],
            "exact_total": payload["exact_total"],
            "rule_change_notes": payload.get("rule_change_notes", []),
            "rule_change_release_note": payload.get("rule_change_release_note", ""),
        },
        explanation=explain,
        snapshot_hash=payload["snapshot_hash"],
        snapshot={k: v for k, v in payload.items() if k != "snapshot_hash"},
        approved_by=actor.id,
        status=PUBLICATION_APPROVED,
    )
    db.add(publication)
    script.status = "PUBLISHED"
    try:
        db.commit()
    except Exception as exc:  # unique script_id
        db.rollback()
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            raise conflict("该答卷已发布，不能重复发布", "ALREADY_PUBLISHED") from exc
        raise
    audit(
        db,
        actor_user_id=actor.id,
        action="publication_approved",
        entity_type="publication",
        entity_id=publication.id,
        detail={
            "exact_total": payload["exact_total"],
            "published_score": published_score,
            "snapshot_hash": payload["snapshot_hash"],
        },
    )
    db.commit()
    return {
        "publication_id": publication.id,
        "script_id": script.id,
        "exact_total": fmt_exact_total(exact),
        "published_score": published_score,
        "snapshot_hash": payload["snapshot_hash"],
    }


def publications_overview(db: Session, *, actor: User) -> list[dict]:
    scripts = db.execute(select(Script).order_by(Script.id)).scalars().all()
    out = []
    for script in scripts:
        state = collect_script_state(db, script)
        pub = current_publication(db, script.id)
        row = {
            "script_id": script.id,
            "script_ref": f"匿名卷 {script.script_code}",
            "ready": state["ready"],
            "unresolved": state["unresolved"],
            "publication": None,
        }
        if pub is not None:
            row["publication"] = {
                "id": pub.id,
                "status": pub.status,
                "exact_total": fmt_exact_total(pub.exact_total),
                "published_score": pub.published_score,
                "explanation": pub.explanation,
                "approved_at": pub.approved_at.isoformat() if pub.approved_at else None,
                "invalidated_reason": pub.invalidated_reason,
            }
        out.append(row)
    return out


def candidate_results(db: Session, actor: User) -> list[dict]:
    """Candidate self-service: only their own approved result and explanation."""
    if actor.role != "CANDIDATE":
        raise forbidden("该查询只对考生本人开放")
    mapping = db.execute(
        select(CandidateIdentityMap).where(CandidateIdentityMap.candidate_user_id == actor.id)
    ).scalars().all()
    out = []
    for m in mapping:
        script = db.get(Script, m.script_id)
        pub = current_publication(db, script.id) if script else None
        if pub is None or pub.status != PUBLICATION_APPROVED:
            continue
        out.append(
            {
                "script_ref": f"答卷 {script.script_code}",
                "published_score": pub.published_score,
                "explanation": pub.explanation,
                "approved_at": pub.approved_at.isoformat() if pub.approved_at else None,
            }
        )
    return out
