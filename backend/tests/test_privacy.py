"""Privacy, snapshot integrity and misc guard-rail tests."""

from __future__ import annotations

import json

import pytest


def setup_whole(client, dispatcher, script_id):
    r = client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch",
        json={"mode": "WHOLE_SCRIPT"},
        headers=dispatcher,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_review_and_dispatcher_views_never_leak_candidate_identity(world):
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    setup_whole(client, world["dispatcher"], script_id)

    # Every read-only surface a reviewer/dispatcher can reach is serialised and
    # checked for candidate identity strings.
    surfaces = [
        ("/api/dispatcher/scripts", world["dispatcher"]),
        (f"/api/dispatcher/scripts/{script_id}", world["dispatcher"]),
        ("/api/dispatcher/reviewers", world["dispatcher"]),
        ("/api/dispatcher/qualifications", world["dispatcher"]),
        ("/api/reviewer/dashboard", world["reviewers"]["a"]),
    ]
    tasks = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()["tasks"]
    task_id = tasks[0]["task_id"]
    client.post(f"/api/reviewer/tasks/{task_id}/claim", headers=world["reviewers"]["a"])
    surfaces.append((f"/api/reviewer/tasks/{task_id}", world["reviewers"]["a"]))

    for path, headers in surfaces:
        body = json.dumps(client.get(path, headers=headers).json(), ensure_ascii=False)
        for forbidden in ("考生样例", "C-2026-0001", "candidate.demo", "考生 样例"):
            assert forbidden not in body, f"{path} leaked {forbidden}"

    # Candidate view has no rubric points / reviewer comments.
    cand = client.get("/api/candidate/results", headers=world["candidates"]["demo"]).json()
    body = json.dumps(cand, ensure_ascii=False)
    for forbidden in ("P1", "评阅人甲", "论点与结构", "score_a"):
        assert forbidden not in body


def test_candidate_cannot_reach_staff_endpoints(world):
    client = world["client"]
    headers = world["candidates"]["demo"]
    for path in (
        "/api/dispatcher/scripts",
        "/api/reviewer/dashboard",
        "/api/adjudicator/queue",
        "/api/publisher/overview",
    ):
        r = client.get(path, headers=headers)
        assert r.status_code == 403, (path, r.status_code)


def test_reviewer_cannot_see_rubric_outside_task_scope(world):
    """A split-point task exposes only its own point."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    p1_task = next(t for t in detail["tasks"] if t["point_key"] == "P1" and t["slot"] == "A")
    client.post(f"/api/reviewer/tasks/{p1_task['task_id']}/claim", headers=world["reviewers"]["a"])
    view = client.get(f"/api/reviewer/tasks/{p1_task['task_id']}", headers=world["reviewers"]["a"]).json()
    assert [item["point_key"] for item in view["items"]] == ["P1"]
    # And the excerpt is the P1 excerpt, not the full P2 material.
    assert view["items"][0]["excerpt"].startswith("开篇提出核心观点")


def test_publish_snapshot_mismatch_is_rejected(world):
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    tasks = {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}
    for reviewer, (point, slot), score in (
        (world["reviewers"]["a"], ("P1", "A"), 4),
        (world["reviewers"]["b"], ("P1", "B"), 6),
        (world["reviewers"]["c"], ("P2", "A"), 1),
        (world["reviewers"]["d"], ("P2", "B"), 5),
    ):
        tid = tasks[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": "意见"}]},
            headers=reviewer,
        )
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d = next(x for x in disputes if x["script_id"] == script_id)
    adjudicators = client.get("/api/dispatcher/adjudicators", headers=world["dispatcher"]).json()
    wu = next(a["user_id"] for a in adjudicators if a["display_name"].endswith("吴"))
    client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign", json={"adjudicator_user_id": wu}, headers=world["dispatcher"]
    )
    client.post(
        f"/api/adjudicator/disputes/{d['dispute_id']}/adjudicate",
        json={"final_score": "2", "reason": "两份意见差异过大，结合原作答取较严分数"},
        headers=world["experts"]["wu"],
    )
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "尝试使用过期快照发布测试", "expected_snapshot_hash": "stale-hash"},
        headers=world["publisher"],
    )
    assert r.status_code == 409
    assert r.json()["code"] == "SNAPSHOT_CHANGED"
    assert r.json()["detail"]["current_snapshot_hash"] == preview["snapshot_hash"]


def test_missing_review_never_zero_filled(world):
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    p1a = next(t for t in detail["tasks"] if t["point_key"] == "P1" and t["slot"] == "A")
    client.post(f"/api/reviewer/tasks/{p1a['task_id']}/claim", headers=world["reviewers"]["a"])
    client.post(
        f"/api/reviewer/tasks/{p1a['task_id']}/submit",
        json={"items": [{"point_key": "P1", "score": 4, "comment": "意见"}]},
        headers=world["reviewers"]["a"],
    )
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    assert preview["ready"] is False
    assert preview["unresolved"] == ["P1", "P2"]
    # No exact_total is fabricated from partial data.
    assert preview.get("exact_total") is None
    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "在评分未齐备的情况下强行发布测试"},
        headers=world["publisher"],
    )
    assert r.status_code == 412


def test_adjudicator_cannot_be_a_reviewer_of_same_point(world):
    client = world["client"]
    # Reviewer.a is also given adjudication capability, but participates in P1
    # review of this script, so they must be refused as adjudicator for P1.
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    tasks = {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}
    for reviewer, (point, slot), score in (
        (world["reviewers"]["a"], ("P1", "A"), 1),
        (world["reviewers"]["b"], ("P1", "B"), 6),
    ):
        tid = tasks[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": "意见"}]},
            headers=reviewer,
        )
    subjects = client.get("/api/dispatcher/subjects", headers=world["dispatcher"]).json()
    subject_id = next(s["id"] for s in subjects if s["name"] == "议论文写作")
    r = client.post(
        "/api/dispatcher/qualifications",
        json={
            "user_id": world["reviewer_user_ids"]["a"],
            "subject_id": subject_id,
            "point_key": "P1",
            "capability": "ADJUDICATE",
        },
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d = next(x for x in disputes if x["script_id"] == script_id and x["point_key"] == "P1")
    r = client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
        json={"adjudicator_user_id": world["reviewer_user_ids"]["a"]},
        headers=world["dispatcher"],
    )
    assert r.status_code == 403
    assert r.json()["code"] == "ADJUDICATOR_CONFLICT"


def test_raw_opinions_survive_publication(world):
    """Publishing must not overwrite the reviewer's original scores/comments."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-002"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    tasks = {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}
    for reviewer, (point, slot), score in (
        (world["reviewers"]["a"], ("H1", "A"), "4.5"),
        (world["reviewers"]["b"], ("H1", "B"), "6"),
        (world["reviewers"]["c"], ("H2", "A"), "4.5"),
        (world["reviewers"]["d"], ("H2", "B"), "6"),
    ):
        tid = tasks[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": f"{point}-{slot} 原文意见"}]},
            headers=reviewer,
        )
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "双评齐备后按发布精度取整并正式发布", "expected_snapshot_hash": preview["snapshot_hash"]},
        headers=world["publisher"],
    )
    assert r.status_code == 200, r.text
    # Reviewer can still read their own submission after publish.
    tid = tasks[("H1", "A")]
    view = client.get(f"/api/reviewer/tasks/{tid}", headers=world["reviewers"]["a"]).json()
    assert view["own_submission"][0]["score"] == "4.50"
    assert "原文意见" in view["own_submission"][0]["comment"]
