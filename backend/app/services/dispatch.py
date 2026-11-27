from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_REVIEW,
    MODE_LABELS,
    MODE_SPLIT,
    MODE_WHOLE,
    ROLE_REVIEWER,
    SCRIPT_REVIEWING,
    SUBMISSION_VALID,
    SUBMISSION_VOIDED,
    TASK_CANCELLED,
    TASK_OPEN,
)
from ..errors import bad_request, conflict, not_found, precondition
from ..models import (
    DispatchPlan,
    ReviewerQualification,
    Submission,
    Task,
    TaskCoverage,
    User,
)
from ..schemas import DispatchRequest
from .common import (
    active_qualification,
    audit,
    estimate_plan,
    get_plan,
    lock_script,
    point_by_key,
    point_keys_of,
    rubric_points,
)


def _eligible_reviewer_count(db: Session, subject_id: int, point_key: str) -> int:
    """Count distinct *persons*.

    Duplicate accounts for one person cannot independently cover the same point,
    so they must not inflate the eligible pool used for the dispatch estimate.
    """
    return len(
        set(
            db.execute(
                select(User.person_id)
                .join(ReviewerQualification, ReviewerQualification.user_id == User.id)
                .where(
                    ReviewerQualification.subject_id == subject_id,
                    ReviewerQualification.point_key == point_key,
                    ReviewerQualification.capability == CAPABILITY_REVIEW,
                    ReviewerQualification.revoked_at.is_(None),
                    User.is_active.is_(True),
                )
            ).scalars().all()
        )
    )


def estimate(db: Session, script, mode: str, point_keys: list[str] | None = None) -> dict:
    keys = point_keys_of(script)
    selected = list(point_keys or keys)
    unknown = [k for k in selected if k not in keys]
    if unknown:
        raise bad_request(f"评分点不存在：{', '.join(unknown)}", "UNKNOWN_POINT")
    if mode == MODE_WHOLE and point_keys:
        raise bad_request("整卷双评不接受评分点子集", "WHOLE_REQUIRES_ALL")
    if not selected:
        raise bad_request("至少需要一个评分点", "EMPTY_POINTS")
    limits = estimate_plan(script, mode, selected)
    limits["eligible_shortfalls"] = [
        key for key in selected if _eligible_reviewer_count(db, script.subject_id, key) < 2
    ]
    limits["mode_label"] = MODE_LABELS[mode]
    limits["point_titles"] = {
        p.point_key: p.title for p in rubric_points(script) if p.point_key in selected
    }
    return limits


def create_dispatch(db: Session, *, actor: User, script_id: int, payload: DispatchRequest) -> dict:
    script = lock_script(db, script_id)
    if get_plan(db, script_id) is not None:
        raise conflict("该答卷已有派发方案；如需调整请先取消现有任务", "PLAN_EXISTS")

    all_keys = point_keys_of(script)
    if payload.mode == MODE_SPLIT:
        selected = list(payload.point_keys or all_keys)
        unknown = [k for k in selected if k not in all_keys]
        if unknown:
            raise bad_request(f"评分点不存在：{', '.join(unknown)}", "UNKNOWN_POINT")
        if not selected:
            raise bad_request("拆点评阅需要至少一个评分点", "EMPTY_POINTS")
    else:
        if payload.point_keys:
            raise bad_request("整卷双评不接受评分点子集", "WHOLE_REQUIRES_ALL")
        selected = all_keys

    estimates = estimate(db, script, payload.mode, selected if payload.mode == MODE_SPLIT else None)
    plan = DispatchPlan(
        script_id=script_id,
        mode=payload.mode,
        generation=1,
        created_by=actor.id,
        estimate_snapshot=estimates,
    )
    db.add(plan)
    db.flush()

    created = 0
    if payload.mode == MODE_WHOLE:
        for slot, task_no in (("A", 1), ("B", 2)):
            db.add(
                Task(
                    plan_id=plan.id,
                    script_id=script_id,
                    task_no=task_no,
                    mode=MODE_WHOLE,
                    slot=slot,
                    point_key=None,
                    covered_point_keys=list(all_keys),
                    status=TASK_OPEN,
                    estimated_minutes=int(estimates["per_task_minutes"]),
                )
            )
            created += 1
    else:
        task_no = 1
        for key in selected:
            point = point_by_key(script, key)
            for slot in ("A", "B"):
                db.add(
                    Task(
                        plan_id=plan.id,
                        script_id=script_id,
                        task_no=task_no,
                        mode=MODE_SPLIT,
                        slot=slot,
                        point_key=key,
                        covered_point_keys=[key],
                        status=TASK_OPEN,
                        estimated_minutes=int(point.estimated_minutes) if point else 0,
                    )
                )
                created += 1
                task_no += 1

    script.status = SCRIPT_REVIEWING
    audit(
        db,
        actor_user_id=actor.id,
        action="dispatch_plan_created",
        entity_type="dispatch_plan",
        entity_id=plan.id,
        detail={"mode": payload.mode, "point_keys": selected, "estimate": estimates},
    )
    db.commit()
    return {"plan_id": plan.id, "mode": payload.mode, "estimate": estimates, "task_count": created}


def task_points(task: Task) -> list[str]:
    return list(task.covered_point_keys or []) if task.mode == MODE_WHOLE else [str(task.point_key)]


def check_reviewer_eligibility(db: Session, task: Task, reviewer: User, script) -> None:
    for key in task_points(task):
        if active_qualification(db, reviewer.id, script.subject_id, key, CAPABILITY_REVIEW) is None:
            raise precondition(
                f"评阅人未具备评分点 {key} 的有效资格，不能分配该任务",
                "REVIEWER_NOT_QUALIFIED",
                point_key=key,
            )


def check_person_conflict(db: Session, plan_id: int, task: Task, reviewer: User) -> None:
    for key in task_points(task):
        clash = db.execute(
            select(TaskCoverage).where(
                TaskCoverage.plan_id == plan_id,
                TaskCoverage.point_key == key,
                TaskCoverage.person_id == reviewer.person_id,
                TaskCoverage.task_id != task.id,
            )
        ).scalars().first()
        if clash is not None:
            raise conflict(
                f"该人员（账号所属人员）已覆盖评分点 {key} 的另一份任务；同一人不能用两个账号完成同点评阅",
                "SAME_PERSON_DOUBLE_REVIEW",
                point_key=key,
            )


def attach_coverage(db: Session, task: Task, reviewer: User) -> None:
    for key in task_points(task):
        db.add(
            TaskCoverage(
                plan_id=task.plan_id,
                task_id=task.id,
                point_key=key,
                person_id=reviewer.person_id,
            )
        )


def _stamp_assignment(task: Task, actor_id: int) -> None:
    now = datetime.now(timezone.utc)
    task.assigned_by = actor_id
    task.assigned_at = now
    task.claimed_at = now


def assign_task(db: Session, *, actor: User, task_id: int, reviewer_user_id: int) -> dict:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    if task.status != TASK_OPEN:
        raise conflict("只有待领取任务可以指派", "TASK_NOT_OPEN")
    script = lock_script(db, task.script_id)
    reviewer = db.get(User, reviewer_user_id)
    if reviewer is None or not reviewer.is_active or reviewer.role != ROLE_REVIEWER:
        raise bad_request("评阅人账号无效", "REVIEWER_INVALID")
    check_reviewer_eligibility(db, task, reviewer, script)
    check_person_conflict(db, task.plan_id, task, reviewer)

    task.reviewer_user_id = reviewer.id
    task.status = "CLAIMED"
    _stamp_assignment(task, actor.id)
    attach_coverage(db, task, reviewer)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("任务分配冲突：同一人员已覆盖该评分点", "COVERAGE_CONFLICT") from exc
    audit(
        db,
        actor_user_id=actor.id,
        action="task_assigned",
        entity_type="task",
        entity_id=task.id,
        detail={"reviewer_user_id": reviewer.id, "person_id": reviewer.person_id},
    )
    db.commit()
    return {"task_id": task.id, "status": task.status, "reviewer_user_id": reviewer.id}


def claim_task(db: Session, *, actor: User, task_id: int) -> dict:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    if actor.role != ROLE_REVIEWER:
        raise precondition("只有评阅人可以领取任务", "ROLE_NOT_REVIEWER")
    if task.status != TASK_OPEN:
        raise conflict("该任务已被领取或已取消", "TASK_UNAVAILABLE")
    script = lock_script(db, task.script_id)
    check_reviewer_eligibility(db, task, actor, script)
    check_person_conflict(db, task.plan_id, task, actor)
    task.reviewer_user_id = actor.id
    task.status = "CLAIMED"
    task.claimed_at = datetime.now(timezone.utc)
    attach_coverage(db, task, actor)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("你不能同时覆盖同一评分点的两份任务；同一人不能用两个账号完成同点评阅", "SAME_PERSON_DOUBLE_REVIEW") from exc
    audit(
        db,
        actor_user_id=actor.id,
        action="task_claimed",
        entity_type="task",
        entity_id=task.id,
        detail={"person_id": actor.person_id},
    )
    db.commit()
    return {"task_id": task.id, "status": task.status}


def task_counts(db: Session, plan_id: int) -> dict:
    statuses = db.execute(
        select(Task.status).where(Task.plan_id == plan_id)
    ).scalars().all()
    counts: dict[str, int] = {}
    for status in statuses:
        counts[status] = counts.get(status, 0) + 1
    return counts


def cancel_task(db: Session, *, actor: User, task_id: int, reason: str) -> dict:
    """Cancel an active task; a submission already filed on it is voided.

    The stored submission row is kept immutable for audit, but it is no longer
    tied to a current task, so ``valid_submissions`` stops counting it.
    """
    from .resolution import recompute_script

    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    if task.status == TASK_CANCELLED:
        raise conflict("该任务已取消", "ALREADY_CANCELLED")
    script = lock_script(db, task.script_id)
    previous_reviewer = task.reviewer_user_id
    task.status = TASK_CANCELLED
    task.cancelled_at = datetime.now(timezone.utc)
    task.cancelled_by = actor.id
    task.cancel_reason = reason
    db.execute(delete(TaskCoverage).where(TaskCoverage.task_id == task.id))

    submission = db.execute(
        select(Submission).where(Submission.task_id == task.id)
    ).scalar_one_or_none()
    if submission is not None and submission.status == SUBMISSION_VALID:
        submission.status = SUBMISSION_VOIDED
        submission.void_reason = f"任务取消：{reason}"
        submission.voided_at = datetime.now(timezone.utc)

    db.flush()
    audit(
        db,
        actor_user_id=actor.id,
        action="task_cancelled",
        entity_type="task",
        entity_id=task.id,
        detail={
            "reason": reason,
            "previous_reviewer": previous_reviewer,
            "voided_submission_id": submission.id if submission else None,
        },
    )
    recompute_script(db, script)
    db.commit()
    return {
        "task_id": task.id,
        "status": task.status,
        "voided_submission_id": submission.id if submission else None,
    }


def replacement_task(db: Session, *, actor: User, task_id: int, reason: str) -> dict:
    """Cancel then open a fresh task in the same slot (re-review after voiding)."""
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    if task.status == TASK_CANCELLED:
        raise conflict("该任务已取消", "ALREADY_CANCELLED")
    cancel_task(db, actor=actor, task_id=task_id, reason=reason)
    task_no = db.execute(
        select(Task.task_no).where(Task.plan_id == task.plan_id)
    ).scalars().all()
    new = Task(
        plan_id=task.plan_id,
        script_id=task.script_id,
        task_no=(max(task_no) if task_no else 0) + 1,
        mode=task.mode,
        slot=task.slot,
        point_key=task.point_key,
        covered_point_keys=list(task.covered_point_keys or []),
        status=TASK_OPEN,
        estimated_minutes=task.estimated_minutes,
        replaces_task_id=task.id,
        rule_change_id=task.rule_change_id,
    )
    db.add(new)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("无法创建替代任务，请稍后重试", "REPLACEMENT_FAILED") from exc
    # Keep rule-change migration bookkeeping pointed at the live retrial task.
    if task.rule_change_id:
        from ..models import MigrationItem

        mi = db.execute(
            select(MigrationItem).where(MigrationItem.retrial_task_id == task.id)
        ).scalar_one_or_none()
        if mi is not None:
            mi.retrial_task_id = new.id
            from ..constants import MIG_ITEM_RETRIAL_OPEN

            mi.state = MIG_ITEM_RETRIAL_OPEN
    audit(
        db,
        actor_user_id=actor.id,
        action="task_replaced",
        entity_type="task",
        entity_id=new.id,
        detail={"replaces_task_id": task.id},
    )
    db.commit()
    return {"task_id": new.id, "replaces_task_id": task.id}
