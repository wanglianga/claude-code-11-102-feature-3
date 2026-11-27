from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import (
    CAPABILITY_REVIEW,
    MODE_LABELS,
    REVIEWER_ANON_LABELS,
    TASK_LABELS,
    TASK_OPEN,
)
from ..db import get_db
from ..errors import conflict, forbidden, not_found
from ..models import ReviewerQualification, Script, Submission, Task, User
from ..schemas import DraftRequest, SubmitRequest, TrialOpinionRequest
from ..security import require_roles
from ..services import dispatch as dispatch_service
from ..services import review as review_service
from ..services import rule_change as rule_change_service
from ..services.common import rubric_points

router = APIRouter(prefix="/api/reviewer", tags=["评阅人"])


def _task_or_404(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found("任务不存在")
    return task


@router.get("/dashboard")
def dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    quals = db.execute(
        select(ReviewerQualification).where(
            ReviewerQualification.user_id == user.id,
            ReviewerQualification.capability == CAPABILITY_REVIEW,
            ReviewerQualification.revoked_at.is_(None),
        )
    ).scalars().all()
    mine = db.execute(
        select(Task).where(Task.reviewer_user_id == user.id).order_by(Task.task_no)
    ).scalars().all()
    open_scripts = []
    for script in db.execute(select(Script).order_by(Script.id)).scalars().all():
        available = db.execute(
            select(Task).where(
                Task.script_id == script.id,
                Task.status == TASK_OPEN,
            )
        ).scalars().all()
        eligible = []
        for task in available:
            covered = (
                list(task.covered_point_keys or [])
                if task.mode == "WHOLE_SCRIPT"
                else [task.point_key]
            )
            qualified = all(
                any(q.subject_id == script.subject_id and q.point_key == key for q in quals)
                for key in covered
            )
            if qualified:
                eligible.append(
                    {
                        "task_id": task.id,
                        "slot": task.slot,
                        "point_key": task.point_key,
                        "covered_points": covered,
                        "estimated_minutes": task.estimated_minutes,
                    }
                )
        if eligible:
            open_scripts.append(
                {
                    "script_id": script.id,
                    "script_ref": f"匿名卷 {script.script_code}",
                    "point_estimates": {
                        p.point_key: p.estimated_minutes for p in rubric_points(script)
                    },
                    "tasks": eligible,
                }
            )
    tasks = []
    for task in mine:
        tasks.append(
            {
                "task_id": task.id,
                "script_ref": f"匿名卷 {task.script.script_code}",
                "mode": task.mode,
                "mode_label": MODE_LABELS.get(task.mode, task.mode),
                "point_key": task.point_key,
                "covered_points": task.covered_point_keys,
                "status": task.status,
                "status_label": TASK_LABELS.get(task.status, task.status),
                "estimated_minutes": task.estimated_minutes,
                "draft_saved_at": task.draft_saved_at.isoformat() if task.draft_saved_at else None,
            }
        )
    return {
        "user": {"id": user.id, "display_name": user.display_name},
        "open_tasks": open_scripts,
        "my_tasks": tasks,
    }


@router.get("/tasks/{task_id}")
def task_view(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    task = _task_or_404(db, task_id)
    if task.status == TASK_OPEN:
        raise conflict("任务尚未领取，请先领取后再进入评分", "TASK_NOT_CLAIMED")
    if task.reviewer_user_id != user.id:
        raise forbidden("该任务不属于当前评阅人")
    view = review_service.task_view(db, task)
    view["peer_visibility"] = review_service.peer_visibility(db, task)
    view["anonymous_labels"] = list(REVIEWER_ANON_LABELS)
    return view


@router.post("/tasks/{task_id}/claim")
def claim(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    return dispatch_service.claim_task(db, actor=user, task_id=task_id)


@router.post("/tasks/{task_id}/draft")
def save_draft(
    task_id: int,
    payload: DraftRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    return review_service.save_draft(db, actor=user, task_id=task_id, payload=payload)


@router.post("/tasks/{task_id}/submit")
def submit(
    task_id: int,
    payload: SubmitRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    return review_service.submit_task(db, actor=user, task_id=task_id, payload=payload)


@router.get("/trials")
def my_trials(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    """Independent rule-change trial tasks. Never formal double grading."""
    return rule_change_service.my_trial_tasks(db, user)


@router.post("/trials/{trial_task_id}/submit")
def submit_trial(
    trial_task_id: int,
    payload: TrialOpinionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    return rule_change_service.submit_trial_opinion(
        db, actor=user, trial_task_id=trial_task_id, payload=payload
    )


@router.get("/tasks/{task_id}/peers")
def peers(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("REVIEWER")),
) -> dict:
    task = _task_or_404(db, task_id)
    if task.reviewer_user_id != user.id:
        raise forbidden("该任务不属于当前评阅人")
    from ..models import Submission

    submission = db.execute(select(Submission).where(Submission.task_id == task.id)).scalar_one_or_none()
    if submission is None:
        raise conflict("请先提交您的评分，双评完成前不可见对方意见", "PEER_HIDDEN")
    return {"points": review_service.peer_visibility(db, task)}
