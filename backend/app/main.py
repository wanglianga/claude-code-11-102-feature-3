from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .config import get_settings
from .db import SessionLocal, create_tables, engine
from .errors import ApiError
from .routers import adjudicator, auth, candidate, dispatcher, publisher, reviewer, supervisor
from .seed import seed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("blind-review")
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    if settings.seed_on_startup:
        with SessionLocal() as db:
            result = seed(db)
            if result.get("seeded"):
                logger.info("demo data seeded: %s", result)
            else:
                logger.info("demo data already present")
    yield


app = FastAPI(
    title="盲评协作平台 API",
    version="1.0.0",
    description=(
        "供派发员、评阅人、裁定专家与发布复核员使用的盲评协作平台。"
        "考生身份与答题内容分开保管；双评提交前双方互不可见；"
        "每点取得两个有效独立评分后按差值阈值决定取均值或转第三人裁定；"
        "发布时先累加各点精确得分，再对非负总分做一次四舍五入。"
    ),
    lifespan=lifespan,
)

app.openapi_version = "3.0.3"

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"code": "VALIDATION_ERROR", "message": "请求参数不合法", "detail": exc.errors()},
    )


@app.exception_handler(ApiError)
async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    body = {"code": exc.code, "message": exc.message}
    if exc.extra:
        body["detail"] = exc.extra
    return JSONResponse(status_code=exc.status_code, content=body)


@app.exception_handler(Exception)
async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover
    logger.exception("unhandled error: %s", exc)
    return JSONResponse(status_code=500, content={"code": "INTERNAL_ERROR", "message": "服务器内部错误"})


@app.get("/api/health", tags=["系统"])
def health() -> dict:
    with engine.connect() as conn:
        conn.execute(__import__("sqlalchemy").text("select 1"))
    return {"status": "ok", "app": settings.app_name, "env": settings.app_env}


@app.get("/api/meta/accounts", tags=["系统"])
def demo_accounts() -> dict:
    """Demo-only helper so reviewers can pick the right seeded account."""
    return {
        "password": "Passw0rd!",
        "staff": [
            {"username": "dispatch.li", "role": "DISPATCHER", "label": "派发员 李"},
            {"username": "dispatch.zhao", "role": "DISPATCHER", "label": "派发员 赵（并发争用用）"},
            {"username": "reviewer.a", "role": "REVIEWER", "label": "评阅人 甲（王评阅）"},
            {"username": "reviewer.b", "role": "REVIEWER", "label": "评阅人 乙（陈评阅）"},
            {"username": "reviewer.c", "role": "REVIEWER", "label": "评阅人 丙（刘评阅）"},
            {"username": "reviewer.d", "role": "REVIEWER", "label": "评阅人 丁（周评阅）"},
            {"username": "reviewer.alias", "role": "REVIEWER", "label": "评阅人 甲的第二账号（同一人员）"},
            {"username": "expert.wu", "role": "ADJUDICATOR", "label": "裁定专家 吴"},
            {"username": "expert.qian", "role": "ADJUDICATOR", "label": "裁定专家 钱"},
            {"username": "publisher.sun", "role": "PUBLICATION_REVIEWER", "label": "发布复核员 孙"},
            {"username": "supervisor.zhou", "role": "SUPERVISOR", "label": "评分主管 周（细则变更/试评/迁移）"},
        ],
        "candidates": [
            {"username": "candidate.demo", "candidate_no": "C-2026-0001"},
            {"username": "candidate.half", "candidate_no": "C-2026-0002"},
            {"username": "candidate.edge", "candidate_no": "C-2026-0003"},
            {"username": "candidate.three", "candidate_no": "C-2026-0004"},
        ],
        "note": "演示口令仅用于隔离开发环境，不作为生产配置。",
    }


for module in (auth, dispatcher, reviewer, adjudicator, publisher, candidate, supervisor):
    app.include_router(module.router)
