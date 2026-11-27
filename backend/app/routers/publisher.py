from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import PublishRequest
from ..security import require_roles
from ..services import publication as publication_service

router = APIRouter(prefix="/api/publisher", tags=["发布复核员"])


@router.get("/overview")
def overview(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("PUBLICATION_REVIEWER")),
) -> dict:
    return {
        "scripts": publication_service.publications_overview(db, actor=user),
        "rounding_rule": "先累加各点精确得分，再对非负总分做一次四舍五入：小数部分 <0.5 舍去，>=0.5 进 1（不采用银行家舍入，不逐点取整）。",
    }


@router.get("/incomplete")
def incomplete(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("PUBLICATION_REVIEWER")),
) -> list[dict]:
    return publication_service.incomplete_list(db)


@router.get("/scripts/{script_id}/preview")
def preview(
    script_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("PUBLICATION_REVIEWER")),
) -> dict:
    return publication_service.publication_preview(db, actor=user, script_id=script_id)


@router.post("/scripts/{script_id}/publish")
def publish(
    script_id: int,
    payload: PublishRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("PUBLICATION_REVIEWER")),
) -> dict:
    return publication_service.publish(
        db,
        actor=user,
        script_id=script_id,
        explanation=payload.explanation,
        expected_snapshot_hash=payload.expected_snapshot_hash,
    )
