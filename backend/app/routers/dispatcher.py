from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_ADJUDICATE,
    CAPABILITY_REVIEW,
    MODE_SPLIT,
    MODE_WHOLE,
    SCRIPT_LABELS,
    TASK_LABELS,
)
from ..db import get_db
from ..errors import not_found
from ..models import ReviewerQualification, Script, Subject, Task, User
from ..schemas import (
    AssignAdjudicatorRequest,
    AssignTaskRequest,
    CancelTaskRequest,
    DispatchRequest,
    QualificationRequest,
    RevokeQualificationRequest,
)
from ..security import require_roles
from ..services import adjudication as adjudication_service
from ..services import dispatch as dispatch_service
from ..services import qualification as qualification_service
from ..services.common import get_plan, rubric_points
from ..services.resolution import collect_script_state

router = APIRouter(prefix="/api/dispatcher", tags=["派发员"])


@router.get("/subjects")
def list_subjects(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    rows = db.execute(select(Subject).order_by(Subject.id)).scalars().all()
    return [{"id": s.id, "code": s.code, "name": s.name} for s in rows]


@router.get("/scripts")
def list_scripts(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    """Anonymous script catalogue: codes only, never candidate identities."""
    rows = db.execute(select(Script).order_by(Script.id)).scalars().all()
    out = []
    for script in rows:
        plan = get_plan(db, script.id)
        state = collect_script_state(db, script)
        out.append(
            {
                "script_id": script.id,
                "script_ref": f"匿名卷 {script.script_code}",
                "subject": script.subject.name,
                "rubric": script.rubric.name,
                "mode": plan.mode if plan else None,
                "status": script.status,
                "status_label": SCRIPT_LABELS.get(script.status, script.status),
                "ready": state["ready"],
                "unresolved": state["unresolved"],
            }
        )
    return out


@router.get("/scripts/{script_id}")
def script_detail(
    script_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    script = db.get(Script, script_id)
    if script is None:
        raise not_found("答卷不存在")
    plan = get_plan(db, script.id)
    whole = dispatch_service.estimate(db, script, MODE_WHOLE) if plan is None else None
    split = (
        dispatch_service.estimate(db, script, MODE_SPLIT) if plan is None else None
    )
    state = collect_script_state(db, script)
    tasks = []
    if plan is not None:
        for task in db.execute(
            select(Task).where(Task.plan_id == plan.id).order_by(Task.task_no)
        ).scalars():
            reviewer = db.get(User, task.reviewer_user_id) if task.reviewer_user_id else None
            tasks.append(
                {
                    "task_id": task.id,
                    "task_no": task.task_no,
                    "slot": task.slot,
                    "mode": task.mode,
                    "point_key": task.point_key,
                    "covered_points": task.covered_point_keys,
                    "status": task.status,
                    "status_label": TASK_LABELS.get(task.status, task.status),
                    "reviewer_user_id": task.reviewer_user_id,
                    "reviewer_name": reviewer.display_name if reviewer else None,
                    "estimated_minutes": task.estimated_minutes,
                    "replaces_task_id": task.replaces_task_id,
                    "cancel_reason": task.cancel_reason,
                    "has_submission": False,
                }
            )
    out = {
        "script_id": script.id,
        "script_ref": f"匿名卷 {script.script_code}",
        "subject": script.subject.name,
        "subject_id": script.subject_id,
        "rubric": {
            "id": script.rubric.id,
            "name": script.rubric.name,
            "diff_threshold": str(script.rubric.diff_threshold),
            "points": [
                {
                    "point_key": p.point_key,
                    "title": p.title,
                    "criteria": p.criteria,
                    "max_score": f"{p.max_score:.2f}",
                    "step": f"{p.step:.2f}",
                    "estimated_minutes": p.estimated_minutes,
                }
                for p in rubric_points(script)
            ],
        },
        "status": script.status,
        "state": state,
        "plan": {
            "id": plan.id,
            "mode": plan.mode,
            "estimate": plan.estimate_snapshot,
        }
        if plan
        else None,
        "estimates": {"whole": whole, "split": split} if plan is None else None,
        "tasks": tasks,
        "answer_excerpt": script.answer_text[:200] + ("…" if len(script.answer_text) > 200 else ""),
    }
    return out


@router.post("/scripts/{script_id}/dispatch")
def dispatch_script(
    script_id: int,
    payload: DispatchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return dispatch_service.create_dispatch(db, actor=user, script_id=script_id, payload=payload)


@router.get("/scripts/{script_id}/estimate")
def estimate(
    script_id: int,
    mode: str = Query(pattern="WHOLE_SCRIPT|SPLIT_POINTS"),
    point_keys: str | None = Query(default=None, description="逗号分隔的评分点（拆点模式）"),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    script = db.get(Script, script_id)
    if script is None:
        raise not_found("答卷不存在")
    keys = [k for k in (point_keys or "").split(",") if k] or None
    return dispatch_service.estimate(db, script, mode, keys)


@router.get("/tasks/{task_id}")
def task_detail(
    task_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    return {
        "task_id": task.id,
        "script_id": task.script_id,
        "status": task.status,
        "status_label": TASK_LABELS.get(task.status, task.status),
        "mode": task.mode,
        "point_key": task.point_key,
        "covered_points": task.covered_point_keys,
        "reviewer_user_id": task.reviewer_user_id,
        "cancel_reason": task.cancel_reason,
    }


@router.post("/tasks/{task_id}/assign")
def assign(
    task_id: int,
    payload: AssignTaskRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return dispatch_service.assign_task(
        db, actor=user, task_id=task_id, reviewer_user_id=payload.reviewer_user_id
    )


@router.post("/tasks/{task_id}/cancel")
def cancel(
    task_id: int,
    payload: CancelTaskRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return dispatch_service.cancel_task(db, actor=user, task_id=task_id, reason=payload.reason)


@router.post("/tasks/{task_id}/replace")
def replace(
    task_id: int,
    payload: CancelTaskRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return dispatch_service.replacement_task(db, actor=user, task_id=task_id, reason=payload.reason)


@router.get("/reviewers")
def reviewers(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    rows = db.execute(
        select(User).where(User.role == "REVIEWER", User.is_active.is_(True)).order_by(User.id)
    ).scalars().all()
    out = []
    for user in rows:
        quals = db.execute(
            select(ReviewerQualification).where(
                ReviewerQualification.user_id == user.id,
                ReviewerQualification.capability == CAPABILITY_REVIEW,
                ReviewerQualification.revoked_at.is_(None),
            )
        ).scalars().all()
        active_tasks = db.execute(
            select(Task).where(
                Task.reviewer_user_id == user.id,
                Task.status.in_(("CLAIMED", "DRAFT", "SUBMITTED")),
            )
        ).scalars().all()
        out.append(
            {
                "user_id": user.id,
                "display_name": user.display_name,
                "person_id": user.person_id,
                "qualified_points": [
                    {"subject_id": q.subject_id, "point_key": q.point_key} for q in quals
                ],
                "active_tasks": len(active_tasks),
                "alias_note": "同一人员若存在多个账号，系统按人员而非账号判重",
            }
        )
    return out


@router.get("/qualifications")
def list_qualifications(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    rows = db.execute(select(ReviewerQualification).order_by(ReviewerQualification.id)).scalars().all()
    out = []
    users = {u.id: u for u in db.execute(select(User)).scalars().all()}
    subjects = {s.id: s for s in db.execute(select(Subject)).scalars().all()}
    for q in rows:
        out.append(
            {
                "id": q.id,
                "user_id": q.user_id,
                "user_name": users[q.user_id].display_name if q.user_id in users else None,
                "subject": subjects[q.subject_id].name if q.subject_id in subjects else None,
                "point_key": q.point_key,
                "capability": q.capability,
                "revoked_at": q.revoked_at.isoformat() if q.revoked_at else None,
                "revoked_reason": q.revoked_reason,
            }
        )
    return out


@router.post("/qualifications")
def grant_qualification(
    payload: QualificationRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return qualification_service.grant(db, actor=user, payload=payload)


@router.post("/qualifications/revoke")
def revoke_qualification(
    subject_id: int,
    point_key: str,
    user_id: int,
    payload: RevokeQualificationRequest,
    capability: str = Query(default="REVIEW", pattern="REVIEW|ADJUDICATE"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return qualification_service.revoke(
        db,
        actor=user,
        subject_id=subject_id,
        point_key=point_key,
        user_id=user_id,
        reason=payload.reason,
        capability=capability,
    )


@router.get("/disputes")
def disputes(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    return adjudication_service.open_disputes(db)


@router.post("/disputes/{dispute_id}/assign")
def assign_adjudicator(
    dispute_id: int,
    payload: AssignAdjudicatorRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("DISPATCHER")),
) -> dict:
    return adjudication_service.assign_adjudicator(
        db, actor=user, dispute_id=dispute_id, adjudicator_user_id=payload.adjudicator_user_id
    )


@router.get("/adjudicators")
def adjudicators(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    users = db.execute(
        select(User).where(User.role.in_(("ADJUDICATOR", "REVIEWER")), User.is_active.is_(True)).order_by(User.id)
    ).scalars().all()
    out = []
    for user in users:
        quals = db.execute(
            select(ReviewerQualification).where(
                ReviewerQualification.user_id == user.id,
                ReviewerQualification.capability == CAPABILITY_ADJUDICATE,
                ReviewerQualification.revoked_at.is_(None),
            )
        ).scalars().all()
        out.append(
            {
                "user_id": user.id,
                "display_name": user.display_name,
                "role": user.role,
                "person_id": user.person_id,
                "qualified_points": [q.point_key for q in quals],
            }
        )
    return out


@router.get("/audit")
def audit_trail(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("DISPATCHER")),
) -> list[dict]:
    from ..models import AuditLog as AuditLogRow

    rows = db.execute(select(AuditLogRow).order_by(AuditLogRow.id.desc()).limit(limit)).scalars().all()
    users = {u.id: u.display_name for u in db.execute(select(User)).scalars().all()}
    return [
        {
            "id": row.id,
            "action": row.action,
            "actor": users.get(row.actor_user_id),
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "detail": row.detail,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
