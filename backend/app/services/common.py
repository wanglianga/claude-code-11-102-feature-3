from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_REVIEW,
    MODE_SPLIT,
    MODE_WHOLE,
    TASK_CANCELLED,
    TASK_OPEN,
    TASK_SUBMITTED,
)
from ..models import (
    AuditLog,
    DispatchPlan,
    PointResolution,
    ReviewerQualification,
    RubricPoint,
    Script,
    Task,
    TaskCoverage,
)

ZERO = Decimal("0")


def lock_script(db: Session, script_id: int) -> Script:
    script = db.execute(
        select(Script).where(Script.id == script_id).with_for_update()
    ).scalar_one_or_none()
    if script is None:
        from ..errors import not_found

        raise not_found("答卷不存在")
    return script


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def active_qualification(
    db: Session,
    user_id: int,
    subject_id: int,
    point_key: str,
    capability: str = CAPABILITY_REVIEW,
) -> ReviewerQualification | None:
    return db.execute(
        select(ReviewerQualification).where(
            ReviewerQualification.user_id == user_id,
            ReviewerQualification.subject_id == subject_id,
            ReviewerQualification.point_key == point_key,
            ReviewerQualification.capability == capability,
            ReviewerQualification.revoked_at.is_(None),
        )
    ).scalar_one_or_none()


def has_qualification(
    db: Session,
    user_id: int,
    subject_id: int,
    point_key: str,
    capability: str = CAPABILITY_REVIEW,
) -> bool:
    return active_qualification(db, user_id, subject_id, point_key, capability) is not None


def rubric_points(script: Script) -> list[RubricPoint]:
    return list(script.rubric.points)


def point_keys_of(script: Script) -> list[str]:
    return [p.point_key for p in rubric_points(script)]


def point_by_key(script: Script, point_key: str) -> RubricPoint | None:
    for p in rubric_points(script):
        if p.point_key == point_key:
            return p
    return None


def task_covered_points(task: Task, script: Script) -> list[str]:
    if task.mode == MODE_WHOLE:
        return point_keys_of(script)
    if task.point_key:
        return [task.point_key]
    return list(task.covered_point_keys or [])


def task_requires_all_points(task: Task) -> bool:
    return task.mode == MODE_WHOLE


def estimate_plan(script: Script, mode: str, point_keys: list[str] | None = None) -> dict:
    """Compute task count and completion time for the two dispatch modes.

    whole: two reviewers each take the entire script; wall clock is the sum of
    the per-point estimates (they are sequential for one reviewer).
    split: two reviewers per point; wall clock is the longest single point
    estimate because eligible reviewers work in parallel.
    """
    points = rubric_points(script)
    if point_keys is not None:
        points = [p for p in points if p.point_key in set(point_keys)]
    total_minutes = sum(int(p.estimated_minutes) for p in points)
    if mode == MODE_WHOLE:
        return {
            "mode": MODE_WHOLE,
            "task_count": 2,
            "reviewer_slots": 2,
            "completion_minutes": total_minutes,
            "per_task_minutes": total_minutes,
            "point_estimates": {p.point_key: int(p.estimated_minutes) for p in points},
        }
    longest = max((int(p.estimated_minutes) for p in points), default=0)
    return {
        "mode": MODE_SPLIT,
        "task_count": 2 * len(points),
        "reviewer_slots": 2 * len(points),
        "completion_minutes": longest,
        "per_task_minutes": {p.point_key: int(p.estimated_minutes) for p in points},
        "point_estimates": {p.point_key: int(p.estimated_minutes) for p in points},
    }


def audit(
    db: Session,
    *,
    actor_user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | None,
    detail: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            detail=detail or {},
        )
    )


def get_plan(db: Session, script_id: int) -> DispatchPlan | None:
    return db.execute(
        select(DispatchPlan).where(DispatchPlan.script_id == script_id)
    ).scalar_one_or_none()


def active_tasks(db: Session, plan_id: int) -> list[Task]:
    return list(
        db.execute(
            select(Task).where(Task.plan_id == plan_id, Task.status != TASK_CANCELLED).order_by(Task.task_no)
        ).scalars()
    )


def submitted_tasks(db: Session, plan_id: int) -> list[Task]:
    return list(
        db.execute(
            select(Task).where(Task.plan_id == plan_id, Task.status == TASK_SUBMITTED).order_by(Task.task_no)
        ).scalars()
    )


def open_tasks(db: Session, plan_id: int) -> list[Task]:
    return list(
        db.execute(
            select(Task).where(Task.plan_id == plan_id, Task.status == TASK_OPEN).order_by(Task.task_no)
        ).scalars()
    )


def coverage_for_task(db: Session, task: Task) -> list[TaskCoverage]:
    return list(
        db.execute(select(TaskCoverage).where(TaskCoverage.task_id == task.id)).scalars()
    )


def point_resolution(db: Session, script_id: int, point_key: str) -> PointResolution | None:
    return db.execute(
        select(PointResolution).where(
            PointResolution.script_id == script_id, PointResolution.point_key == point_key
        )
    ).scalar_one_or_none()


def plan_mode_of(script_id: int, db: Session) -> str | None:
    plan = get_plan(db, script_id)
    return plan.mode if plan else None
