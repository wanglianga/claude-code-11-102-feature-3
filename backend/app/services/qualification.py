from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_ADJUDICATE,
    CAPABILITY_REVIEW,
    SUBMISSION_VALID,
    TASK_CANCELLED,
)
from ..errors import bad_request, conflict, not_found
from ..models import Dispute, ReviewerQualification, Script, Submission, Task, TaskCoverage, User
from ..schemas import QualificationRequest
from .common import audit, lock_script
from .resolution import recompute_script


def grant(db: Session, *, actor: User, payload: QualificationRequest) -> dict:
    user = db.get(User, payload.user_id)
    if user is None or not user.is_active:
        raise bad_request("账号无效", "USER_INVALID")
    if payload.capability == CAPABILITY_ADJUDICATE:
        if user.role not in ("ADJUDICATOR", "REVIEWER"):
            raise bad_request("只有裁定专家或评阅人账号可以取得裁定资格", "ROLE_UNSUITABLE")
    existing = db.execute(
        select(ReviewerQualification).where(
            ReviewerQualification.user_id == payload.user_id,
            ReviewerQualification.subject_id == payload.subject_id,
            ReviewerQualification.point_key == payload.point_key,
            ReviewerQualification.capability == payload.capability,
        )
    ).scalar_one_or_none()
    if existing is not None and existing.revoked_at is None:
        raise conflict("该资格已存在且有效", "QUALIFICATION_EXISTS")
    if existing is not None:
        existing.revoked_at = None
        existing.revoked_reason = None
        existing.granted_at = datetime.now(timezone.utc)
    else:
        db.add(
            ReviewerQualification(
                user_id=payload.user_id,
                subject_id=payload.subject_id,
                point_key=payload.point_key,
                capability=payload.capability,
            )
        )
    audit(
        db,
        actor_user_id=actor.id,
        action="qualification_granted",
        entity_type="qualification",
        entity_id=payload.user_id,
        detail=payload.model_dump(),
    )
    db.commit()
    return {"status": "GRANTED", **payload.model_dump()}


def revoke(
    db: Session,
    *,
    actor: User,
    subject_id: int,
    point_key: str,
    user_id: int,
    reason: str,
    capability: str = CAPABILITY_REVIEW,
) -> dict:
    qual = db.execute(
        select(ReviewerQualification).where(
            ReviewerQualification.user_id == user_id,
            ReviewerQualification.subject_id == subject_id,
            ReviewerQualification.point_key == point_key,
            ReviewerQualification.capability == capability,
        )
    ).scalar_one_or_none()
    if qual is None or qual.revoked_at is not None:
        raise not_found("该资格不存在或已撤销")
    now = datetime.now(timezone.utc)
    qual.revoked_at = now
    qual.revoked_reason = reason

    # Invalidate any active task the reviewer holds for scripts in this subject
    # that cover the revoked point.  A task that was already submitted is
    # cancelled too, which voids its submission: the score was produced under a
    # qualification that no longer exists, so it must not count.
    affected_tasks: list[int] = []
    affected_scripts: list[int] = []
    scripts = db.execute(
        select(Script).where(Script.subject_id == subject_id)
    ).scalars().all() if capability == CAPABILITY_REVIEW else []
    for script in scripts:
        for task in db.execute(
            select(Task).where(
                Task.script_id == script.id,
                Task.reviewer_user_id == user_id,
                Task.status.in_(("CLAIMED", "DRAFT", "SUBMITTED")),
            )
        ).scalars():
            covered = list(task.covered_point_keys or []) if task.mode == "WHOLE_SCRIPT" else [task.point_key]
            if point_key in covered:
                task.status = TASK_CANCELLED
                task.cancelled_at = now
                task.cancelled_by = actor.id
                task.cancel_reason = f"评阅资格被撤销：{reason}"
                db.execute(
                    __import__("sqlalchemy").delete(TaskCoverage).where(TaskCoverage.task_id == task.id)
                )
                affected_tasks.append(task.id)
                affected_scripts.append(script.id)
                submission = db.execute(
                    select(Submission).where(Submission.task_id == task.id)
                ).scalar_one_or_none()
                if submission is not None and submission.status == SUBMISSION_VALID:
                    submission.status = "VOIDED"
                    submission.void_reason = f"资格撤销：{reason}"
                    submission.voided_at = now

    # Any dispute this user was adjudicating for the subject/point loses its
    # adjudicator and returns to the open pool.
    if capability == CAPABILITY_ADJUDICATE:
        disputes = db.execute(
            select(Dispute).where(
                Dispute.status == "ASSIGNED",
                Dispute.adjudicator_user_id == user_id,
            )
        ).scalars().all()
        for dispute in disputes:
            dispute.status = "OPEN"
            dispute.adjudicator_user_id = None
            dispute.adjudicator_person_id = None
            dispute.assigned_at = None
            dispute.assigned_by = None
            db.add(dispute)

    db.flush()
    for script_id in affected_scripts:
        script = lock_script(db, script_id)
        recompute_script(db, script)
    audit(
        db,
        actor_user_id=actor.id,
        action="qualification_revoked",
        entity_type="qualification",
        entity_id=qual.id,
        detail={
            "subject_id": subject_id,
            "point_key": point_key,
            "user_id": user_id,
            "reason": reason,
            "capability": capability,
            "cancelled_tasks": affected_tasks,
        },
    )
    db.commit()
    return {
        "status": "REVOKED",
        "revoked_tasks": affected_tasks,
        "affected_scripts": sorted(set(affected_scripts)),
    }
