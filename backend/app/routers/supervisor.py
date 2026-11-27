from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import (
    ApproveChangeRequest,
    CreateRuleChangeRequest,
    ItemRouteRequest,
    ReturnTrialRequest,
    ScopeAmendRequest,
    StartTrialRequest,
    CloseTrialRequest,
)
from ..security import require_roles
from ..services import rule_change as rc

router = APIRouter(prefix="/api/supervisor", tags=["评分主管·细则变更"])

supervisor = require_roles("SUPERVISOR")


@router.get("/board")
def board(db: Session = Depends(get_db), _: User = Depends(supervisor)) -> dict:
    return rc.supervisor_board(db)


@router.get("/options")
def options(db: Session = Depends(get_db), _: User = Depends(supervisor)) -> dict:
    return rc.options(db)


@router.get("/changes")
def list_changes(db: Session = Depends(get_db), _: User = Depends(supervisor)) -> list[dict]:
    return rc.list_changes(db)


@router.get("/changes/{change_id}")
def change_detail(change_id: int, db: Session = Depends(get_db), _: User = Depends(supervisor)) -> dict:
    return rc.change_detail(db, change_id)


@router.get("/changes/{change_id}/plan-preview")
def plan_preview(change_id: int, db: Session = Depends(get_db), _: User = Depends(supervisor)) -> dict:
    change = rc.get_change(db, change_id)
    return rc.plan_preview(db, change)


@router.post("/changes")
def create_change(
    payload: CreateRuleChangeRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.create_change(db, actor=user, payload=payload)


@router.post("/changes/{change_id}/trial/start")
def start_trial(
    change_id: int,
    payload: StartTrialRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.start_trial(
        db, actor=user, change_id=change_id,
        reviewer_user_ids=payload.reviewer_user_ids, script_ids=payload.script_ids,
    )


@router.post("/changes/{change_id}/trial/return")
def return_trial(
    change_id: int,
    payload: ReturnTrialRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.return_trial(db, actor=user, change_id=change_id, reason=payload.reason)


@router.post("/changes/{change_id}/trial/close")
def close_trial(
    change_id: int,
    payload: CloseTrialRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.close_trial(db, actor=user, change_id=change_id, summary=payload.trial_summary)


@router.post("/changes/{change_id}/approve")
def approve(
    change_id: int,
    payload: ApproveChangeRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.approve_change(db, actor=user, change_id=change_id, payload=payload)


@router.post("/changes/{change_id}/scope")
def amend_scope(
    change_id: int,
    payload: ScopeAmendRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.amend_scope(
        db, actor=user, change_id=change_id,
        add_ids=payload.add_script_ids, remove_ids=payload.remove_script_ids,
    )


@router.post("/migration-items/{item_id}/route")
def set_route(
    item_id: int,
    payload: ItemRouteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.set_item_route(db, actor=user, item_id=item_id, route=payload.route)


@router.post("/changes/{change_id}/scripts/{script_id}/start")
def start_case(
    change_id: int,
    script_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(supervisor),
) -> dict:
    return rc.start_case(db, actor=user, change_id=change_id, script_id=script_id)
