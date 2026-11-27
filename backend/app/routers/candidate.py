from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require_roles
from ..services import publication as publication_service

router = APIRouter(prefix="/api/candidate", tags=["考生查询"])


@router.get("/results")
def results(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("CANDIDATE")),
) -> dict:
    return {
        "results": publication_service.candidate_results(db, user),
        "note": "考生只能看到本人已批准的正式成绩与已批准解释，不展示评分点、评阅意见或他人信息。",
    }
