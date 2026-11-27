from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import AdjudicationRequest
from ..security import require_roles
from ..services import adjudication as adjudication_service

router = APIRouter(prefix="/api/adjudicator", tags=["裁定专家"])


@router.get("/queue")
def queue(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("ADJUDICATOR", "REVIEWER")),
) -> dict:
    return {
        "assigned": adjudication_service.my_adjudications(db, user),
        "all_open": adjudication_service.open_disputes(db),
    }


@router.get("/disputes/{dispute_id}")
def dispute(
    dispute_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("ADJUDICATOR", "REVIEWER")),
) -> dict:
    return adjudication_service.dispute_detail(db, actor=user, dispute_id=dispute_id)


@router.post("/disputes/{dispute_id}/adjudicate")
def adjudicate(
    dispute_id: int,
    payload: AdjudicationRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("ADJUDICATOR", "REVIEWER")),
) -> dict:
    return adjudication_service.adjudicate(
        db, actor=user, dispute_id=dispute_id, final_score=payload.final_score, reason=payload.reason
    )
