from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/blind_review_test"
)
os.environ["DATABASE_URL"] = TEST_DB
os.environ["SEED_ON_STARTUP"] = "false"
os.environ["JWT_SECRET"] = "test-secret-do-not-reuse"
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def app_client():
    from fastapi.testclient import TestClient

    from app.db import drop_tables
    from app.main import app
    from app.seed import seed
    from app.db import SessionLocal

    drop_tables()
    from app.db import create_tables

    create_tables()
    with SessionLocal() as db:
        seed(db)
    with TestClient(app) as client:
        yield client


@pytest.fixture(autouse=True)
def _reset_state(app_client):
    """Each test starts from a freshly reseeded database."""
    from app.db import SessionLocal, drop_tables, create_tables
    from app.seed import seed

    drop_tables()
    create_tables()
    with SessionLocal() as db:
        seed(db)
    yield


@pytest.fixture
def login(app_client):
    # app_client only exists to scope the database; see conftest setup.

    def _login(username: str) -> dict:
        r = app_client.post("/api/auth/login", json={"username": username, "password": "Passw0rd!"})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return _login


@pytest.fixture
def world(app_client, login):
    """A logged-in cast of accounts plus a resolver for seeded anonymous scripts."""
    client = app_client
    dispatcher = login("dispatch.li")
    dispatcher2 = login("dispatch.zhao")
    publisher = login("publisher.sun")
    reviewers = {
        name: login(f"reviewer.{name}") for name in ("a", "b", "c", "d", "alias")
    }
    experts = {"wu": login("expert.wu"), "qian": login("expert.qian")}
    candidates = {"demo": login("candidate.demo"), "half": login("candidate.half")}
    scripts = {row["script_ref"].split()[-1]: row["script_id"] for row in client.get("/api/dispatcher/scripts", headers=dispatcher).json()}
    reviewer_ids = {row["user_id"]: row for row in client.get("/api/dispatcher/reviewers", headers=dispatcher).json()}
    reviewer_user_ids = {
        "a": next(uid for uid, row in reviewer_ids.items() if row["display_name"].startswith("评阅人 甲") and "别名" not in row["display_name"]),
        "b": next(uid for uid, row in reviewer_ids.items() if row["display_name"].startswith("评阅人 乙")),
        "c": next(uid for uid, row in reviewer_ids.items() if row["display_name"].startswith("评阅人 丙")),
        "d": next(uid for uid, row in reviewer_ids.items() if row["display_name"].startswith("评阅人 丁")),
    }
    adjudicators = client.get("/api/dispatcher/adjudicators", headers=dispatcher).json()
    expert_ids = {
        "wu": next(a["user_id"] for a in adjudicators if a["display_name"].endswith("吴")),
        "qian": next(a["user_id"] for a in adjudicators if a["display_name"].endswith("钱")),
    }
    return {
        "client": client,
        "dispatcher": dispatcher,
        "dispatcher2": dispatcher2,
        "publisher": publisher,
        "reviewers": reviewers,
        "reviewer_ids": reviewer_ids,
        "reviewer_user_ids": reviewer_user_ids,
        "experts": experts,
        "expert_ids": expert_ids,
        "candidates": candidates,
        "scripts": scripts,
        "login": login,
    }
