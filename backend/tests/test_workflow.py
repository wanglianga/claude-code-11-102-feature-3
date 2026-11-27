"""End-to-end workflow tests exercising the collaboration rules.

Every test runs against a freshly reseeded PostgreSQL test database.
"""

from __future__ import annotations

import pytest


def _scripts(client, headers):
    r = client.get("/api/dispatcher/scripts", headers=headers)
    assert r.status_code == 200, r.text
    return {s["script_ref"].split()[-1]: s["script_id"] for s in r.json()}


def _detail(client, headers, script_id):
    r = client.get(f"/api/dispatcher/scripts/{script_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _reviewer_ids(client, headers):
    r = client.get("/api/dispatcher/reviewers", headers=headers)
    assert r.status_code == 200, r.text
    return {row["user_id"]: row for row in r.json()}


def _dispatch(client, headers, script_id, mode, point_keys=None):
    body = {"mode": mode}
    if point_keys is not None:
        body["point_keys"] = point_keys
    return client.post(f"/api/dispatcher/scripts/{script_id}/dispatch", json=body, headers=headers)


def _tasks(client, headers, script_id):
    detail = _detail(client, headers, script_id)
    return {t["task_id"]: t for t in detail["tasks"]}


def _assign(client, headers, task_id, reviewer_user_id):
    return client.post(
        f"/api/dispatcher/tasks/{task_id}/assign",
        json={"reviewer_user_id": reviewer_user_id},
        headers=headers,
    )


def _claim(client, headers, task_id):
    return client.post(f"/api/reviewer/tasks/{task_id}/claim", headers=headers)


def _submit(client, headers, task_id, items):
    return client.post(f"/api/reviewer/tasks/{task_id}/submit", json={"items": items}, headers=headers)


def _draft(client, headers, task_id, items):
    return client.post(f"/api/reviewer/tasks/{task_id}/draft", json={"items": items}, headers=headers)


def _find_task_for_point(tasks, point_key, slot=None, status=None):
    for task in tasks.values():
        if task["point_key"] != point_key:
            continue
        if slot and task["slot"] != slot:
            continue
        if status and task["status"] != status:
            continue
        return task
    raise AssertionError(f"no task for point {point_key}")


def setup_split_two_point(client, w):
    """Dispatch S-2026-001 in split mode; return (script_id, tasks, reviewer ids)."""
    script_id = w["scripts"]["S-2026-001"]
    _dispatch(client, w["dispatcher"], script_id, "SPLIT_POINTS")
    tasks = _tasks(client, w["dispatcher"], script_id)
    ids = {name: info["user_id"] for name, info in w["reviewer_ids"].items()}
    return script_id, tasks, ids


# ---------------------------------------------------------------------------
# Core demo: 4/6 -> 5, 1/5 -> adjudicated, publish
# ---------------------------------------------------------------------------
def test_two_point_demo_full_flow(world):
    client = world["client"]
    w = world
    script_id, tasks, _ids = setup_split_two_point(client, w)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    p1b = _find_task_for_point(tasks, "P1", slot="B")
    p2a = _find_task_for_point(tasks, "P2", slot="A")
    p2b = _find_task_for_point(tasks, "P2", slot="B")

    reviewer_a = w["reviewers"]["a"]
    reviewer_b = w["reviewers"]["b"]
    reviewer_c = w["reviewers"]["c"]
    reviewer_d = w["reviewers"]["d"]

    assert _claim(client, reviewer_a, p1a["task_id"]).status_code == 200
    assert _claim(client, reviewer_b, p1b["task_id"]).status_code == 200
    assert _claim(client, reviewer_c, p2a["task_id"]).status_code == 200
    assert _claim(client, reviewer_d, p2b["task_id"]).status_code == 200

    r = _submit(client, reviewer_a, p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "论点一般"}])
    assert r.status_code == 200, r.text
    # Peer must be hidden before the second review arrives.
    view = client.get(f"/api/reviewer/tasks/{p1a['task_id']}", headers=reviewer_a).json()
    assert view["peer_visibility"][0]["peer_visible"] is False
    assert all(not p["peers"] for p in view["peer_visibility"])

    r = _submit(client, reviewer_b, p1b["task_id"], [{"point_key": "P1", "score": 6, "comment": "结构清晰"}])
    assert r.status_code == 200, r.text

    r = _submit(client, reviewer_c, p2a["task_id"], [{"point_key": "P2", "score": 1, "comment": "论据薄弱"}])
    assert r.status_code == 200, r.text
    r = _submit(client, reviewer_d, p2b["task_id"], [{"point_key": "P2", "score": 5, "comment": "证据尚可"}])
    assert r.status_code == 200, r.text

    detail = _detail(client, w["dispatcher"], script_id)
    point_states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert point_states["P1"]["status"] == "MEAN_RESOLVED"
    assert point_states["P1"]["mean_exact"] == "5.0000"
    assert point_states["P2"]["status"] == "DISPUTE_OPEN"

    disputes = client.get("/api/dispatcher/disputes", headers=w["dispatcher"]).json()
    p2_dispute = next(d for d in disputes if d["script_id"] == script_id and d["point_key"] == "P2")
    assert p2_dispute["score_a"] == "1.00" and p2_dispute["score_b"] == "5.00"
    assert p2_dispute["range_max"] == "10.00"

    # Publishing is refused while the dispute is unresolved.
    preview = client.get(
        f"/api/publisher/scripts/{script_id}/preview", headers=w["publisher"]
    ).json()
    assert preview["ready"] is False
    assert "P2" in preview["unresolved"]

    r = client.post(
        f"/api/dispatcher/disputes/{p2_dispute['dispute_id']}/assign",
        json={"adjudicator_user_id": w["expert_ids"]["wu"]},
        headers=w["dispatcher"],
    )
    assert r.status_code == 200, r.text

    detail_view = client.get(
        f"/api/adjudicator/disputes/{p2_dispute['dispute_id']}", headers=w["experts"]["wu"]
    ).json()
    assert detail_view["range_max"] == "10.00"
    assert len(detail_view["opinions"]) == 2
    assert {o["score"] for o in detail_view["opinions"]} == {"1.00", "5.00"}

    # out-of-range adjudication is rejected, then a valid one accepted
    bad = client.post(
        f"/api/adjudicator/disputes/{p2_dispute['dispute_id']}/adjudicate",
        json={"final_score": "12", "reason": "裁量理由"},
        headers=w["experts"]["wu"],
    )
    assert bad.status_code == 400
    ok = client.post(
        f"/api/adjudicator/disputes/{p2_dispute['dispute_id']}/adjudicate",
        json={"final_score": "3", "reason": "两份意见均未充分评价论证链条，综合取较严分数"},
        headers=w["experts"]["wu"],
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["final_score"] == "3.00"

    detail = _detail(client, w["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P2"]["status"] == "ADJUDICATED"
    assert states["P2"]["effective_score"] == "3.0000"
    assert detail["state"]["ready"] is True

    preview = client.get(
        f"/api/publisher/scripts/{script_id}/preview", headers=w["publisher"]
    ).json()
    assert preview["ready"] is True
    assert preview["exact_total"] == "8.0000"
    assert preview["published_score"] == 8

    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "双评与裁定均已完成，按发布精度取整后发布。", "expected_snapshot_hash": preview["snapshot_hash"]},
        headers=w["publisher"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["published_score"] == 8
    assert r.json()["exact_total"] == "8.00"

    # Candidate sees own approved result only.
    res = client.get("/api/candidate/results", headers=w["candidates"]["demo"]).json()
    assert len(res["results"]) == 1
    assert res["results"][0]["published_score"] == 8
    other = client.get("/api/candidate/results", headers=w["candidates"]["half"]).json()
    assert other["results"] == []


# ---------------------------------------------------------------------------
# Exact mean 5.25 and publication precision 10.50 -> 11, 10.25 -> 10, 10.75 -> 11
# ---------------------------------------------------------------------------
def _complete_half_script(client, w, script_id, h1_scores, h2_scores):
    _dispatch(client, w["dispatcher"], script_id, "SPLIT_POINTS")
    tasks = _tasks(client, w["dispatcher"], script_id)
    reviewers = [w["reviewers"]["a"], w["reviewers"]["b"], w["reviewers"]["c"], w["reviewers"]["d"]]
    mapping = [("H1", "A", h1_scores[0]), ("H1", "B", h1_scores[1]), ("H2", "A", h2_scores[0]), ("H2", "B", h2_scores[1])]
    for (point, slot, score), reviewer in zip(mapping, reviewers):
        task = _find_task_for_point(tasks, point, slot=slot)
        assert _claim(client, reviewer, task["task_id"]).status_code == 200
        r = _submit(
            client, reviewer, task["task_id"],
            [{"point_key": point, "score": score, "comment": f"{point} 评阅意见"}],
        )
        assert r.status_code == 200, r.text
    return script_id


def test_half_step_mean_is_5_25_and_total_10_50_rounds_to_11(world):
    client = world["client"]
    script_id = _complete_half_script(client, world, world["scripts"]["S-2026-002"], (4.5, 6), (4.5, 6))
    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["H1"]["mean_exact"] == "5.2500"
    assert states["H2"]["mean_exact"] == "5.2500"
    assert states["H1"]["effective_score"] == "5.2500"

    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    assert preview["exact_total"] == "10.5000"
    assert preview["published_score"] == 11

    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "两点精确均值均为 5.25，先累加得 10.50，再一次性四舍五入发布为 11。", "expected_snapshot_hash": preview["snapshot_hash"]},
        headers=world["publisher"],
    )
    assert r.status_code == 200, r.text
    overview = client.get("/api/publisher/overview", headers=world["publisher"]).json()
    row = next(x for x in overview["scripts"] if x["script_id"] == script_id)
    assert row["publication"]["exact_total"] == "10.50"
    assert row["publication"]["published_score"] == 11


def test_total_10_25_publishes_as_10(world):
    client = world["client"]
    script_id = _complete_half_script(client, world, world["scripts"]["S-2026-003"], (4.5, 6), (5, 5))
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    assert preview["exact_total"] == "10.2500"
    assert preview["published_score"] == 10


def test_total_10_75_publishes_as_11(world):
    client = world["client"]
    script_id = _complete_half_script(client, world, world["scripts"]["S-2026-003"], (4.5, 6), (5, 6))
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    assert preview["exact_total"] == "10.7500"
    assert preview["published_score"] == 11


# ---------------------------------------------------------------------------
# Data-integrity scenarios
# ---------------------------------------------------------------------------
def test_same_person_cannot_use_two_accounts_for_same_point(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    p1b = _find_task_for_point(tasks, "P1", slot="B")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    # reviewer.alias shares the same person id as reviewer.a
    r = _claim(client, world["reviewers"]["alias"], p1b["task_id"])
    assert r.status_code == 409
    assert r.json()["code"] == "SAME_PERSON_DOUBLE_REVIEW"


def test_duplicate_submit_rejected(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    items = [{"point_key": "P1", "score": 4, "comment": "初评"}]
    assert _submit(client, world["reviewers"]["a"], p1a["task_id"], items).status_code == 200
    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], items)
    assert r.status_code == 409
    assert r.json()["code"] == "ALREADY_SUBMITTED"


def test_step_validation_and_scope(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4.5, "comment": "步长不符"}])
    assert r.status_code == 400 and r.json()["code"] == "INVALID_SCORE"
    # A P1-only task cannot submit a P2 item.
    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P2", "score": 3, "comment": "越界"}])
    assert r.status_code == 400 and r.json()["code"] == "POINT_OUT_OF_SCOPE"
    # Missing points on the (only) covered point
    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], [])
    assert r.status_code == 400 and r.json()["code"] == "MISSING_POINTS"


def test_draft_then_submit(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    r = _draft(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "暂存草稿"}])
    assert r.status_code == 200
    assert r.json()["status"] == "DRAFT"
    view = client.get(f"/api/reviewer/tasks/{p1a['task_id']}", headers=world["reviewers"]["a"]).json()
    assert view["draft_items"][0]["score"] == "4"
    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "提交定稿"}])
    assert r.status_code == 200
    assert r.json()["status"] == "SUBMITTED"


def test_qualification_revocation_blocks_submission(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    assert _draft(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "draft"}]).status_code == 200

    quals = client.get("/api/dispatcher/qualifications", headers=world["dispatcher"]).json()
    target = next(
        q for q in quals
        if q["user_id"] == world["reviewer_user_ids"]["a"] and q["point_key"] == "P1"
    )
    subjects = client.get("/api/dispatcher/subjects", headers=world["dispatcher"]).json()
    subject_id = next(x["id"] for x in subjects if x["name"] == target["subject"])
    r = client.post(
        "/api/dispatcher/qualifications/revoke",
        params={"subject_id": subject_id, "point_key": "P1", "user_id": target["user_id"]},
        json={"reason": "资格复核发现利益冲突，撤销该点评阅资格"},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    assert p1a["task_id"] in r.json()["revoked_tasks"]

    r = _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "应被拒绝"}])
    assert r.status_code == 409 or r.status_code == 412
    detail = _detail(client, world["dispatcher"], script_id)
    task_after = next(t for t in detail["tasks"] if t["task_id"] == p1a["task_id"])
    assert task_after["status"] == "CANCELLED"

    # Qualified replacement sine qualification revoked cannot be restored without regrant
    regrant = client.post(
        "/api/dispatcher/qualifications",
        json={"user_id": target["user_id"], "subject_id": subject_id, "point_key": "P1", "capability": "REVIEW"},
        headers=world["dispatcher"],
    )
    assert regrant.status_code == 200


def test_cancelled_task_voids_old_submission(world):
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    p1b = _find_task_for_point(tasks, "P1", slot="B")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    assert _claim(client, world["reviewers"]["b"], p1b["task_id"]).status_code == 200
    assert _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "甲"}]).status_code == 200
    assert _submit(client, world["reviewers"]["b"], p1b["task_id"], [{"point_key": "P1", "score": 6, "comment": "乙"}]).status_code == 200

    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P1"]["status"] == "MEAN_RESOLVED"

    r = client.post(
        f"/api/dispatcher/tasks/{p1a['task_id']}/cancel",
        json={"reason": "发现该评阅人与考生存在利益关系，取消任务"},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["voided_submission_id"] is not None

    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P1"]["status"] == "ONE_SUBMISSION"
    # Original opinions remain stored for audit (not overwritten by any total).
    audit_rows = client.get("/api/dispatcher/audit", headers=world["dispatcher"]).json()
    assert any(a["action"] == "task_cancelled" for a in audit_rows)


def test_last_adjudicator_contention_two_dispatchers(world):
    client = world["client"]
    # Two disputed points from two different scripts.
    script_a = world["scripts"]["S-2026-001"]
    script_b = world["scripts"]["S-2026-002"]
    _dispatch(client, world["dispatcher"], script_a, "SPLIT_POINTS")
    _dispatch(client, world["dispatcher"], script_b, "SPLIT_POINTS")

    tasks_a = _tasks(client, world["dispatcher"], script_a)
    tasks_b = _tasks(client, world["dispatcher"], script_b)
    p2a = _find_task_for_point(tasks_a, "P2", slot="A")
    p2b = _find_task_for_point(tasks_a, "P2", slot="B")
    h1a = _find_task_for_point(tasks_b, "H1", slot="A")
    h1b = _find_task_for_point(tasks_b, "H1", slot="B")
    # P2: 1 vs 5 -> dispute. H1: 1 vs 6 -> dispute.
    for task, reviewer, score, key in [
        (p2a, world["reviewers"]["a"], 1, "P2"),
        (p2b, world["reviewers"]["b"], 5, "P2"),
        (h1a, world["reviewers"]["c"], 1, "H1"),
        (h1b, world["reviewers"]["d"], 6, "H1"),
    ]:
        assert _claim(client, reviewer, task["task_id"]).status_code == 200
        assert _submit(client, reviewer, task["task_id"], [{"point_key": key, "score": score, "comment": f"{key} 意见"}]).status_code == 200

    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d_a = next(d for d in disputes if d["script_id"] == script_a)
    d_b = next(d for d in disputes if d["script_id"] == script_b)
    wu_id = world["expert_ids"]["wu"]

    r1 = client.post(
        f"/api/dispatcher/disputes/{d_a['dispute_id']}/assign",
        json={"adjudicator_user_id": wu_id},
        headers=world["dispatcher"],
    )
    assert r1.status_code == 200, r1.text
    # The other dispatcher races for the same last expert.
    r2 = client.post(
        f"/api/dispatcher/disputes/{d_b['dispute_id']}/assign",
        json={"adjudicator_user_id": wu_id},
        headers=world["dispatcher2"],
    )
    assert r2.status_code == 409
    assert r2.json()["code"] == "ADJUDICATOR_BUSY"
    # After the first adjudication completes the expert is free again.
    r = client.post(
        f"/api/adjudicator/disputes/{d_a['dispute_id']}/adjudicate",
        json={"final_score": "2", "reason": "两份意见差异大，取较严的中间分"},
        headers=world["experts"]["wu"],
    )
    assert r.status_code == 200, r.text
    r3 = client.post(
        f"/api/dispatcher/disputes/{d_b['dispute_id']}/assign",
        json={"adjudicator_user_id": wu_id},
        headers=world["dispatcher2"],
    )
    assert r3.status_code == 200, r3.text


def test_new_dispute_at_publication_invalidates_release(world):
    client = world["client"]
    # Complete S-2026-001 cleanly and publish.
    script_id = world["scripts"]["S-2026-001"]
    _dispatch(client, world["dispatcher"], script_id, "SPLIT_POINTS")
    tasks = _tasks(client, world["dispatcher"], script_id)
    pairs = [
        ("P1", "A", world["reviewers"]["a"], 4),
        ("P1", "B", world["reviewers"]["b"], 6),
        ("P2", "A", world["reviewers"]["c"], 1),
        ("P2", "B", world["reviewers"]["d"], 5),
    ]
    for key, slot, reviewer, score in pairs:
        task = _find_task_for_point(tasks, key, slot=slot)
        assert _claim(client, reviewer, task["task_id"]).status_code == 200
        assert _submit(client, reviewer, task["task_id"], [{"point_key": key, "score": score, "comment": f"{key}-{slot}"}]).status_code == 200
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d = next(x for x in disputes if x["script_id"] == script_id and x["point_key"] == "P2")
    assert client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
        json={"adjudicator_user_id": world["expert_ids"]["wu"]},
        headers=world["dispatcher"],
    ).status_code == 200
    assert client.post(
        f"/api/adjudicator/disputes/{d['dispute_id']}/adjudicate",
        json={"final_score": "2", "reason": "取偏严评分"},
        headers=world["experts"]["wu"],
    ).status_code == 200
    preview = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    pub = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "评分齐备，按规则发布。", "expected_snapshot_hash": preview["snapshot_hash"]},
        headers=world["publisher"],
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["published_score"] == 7  # (4+6)/2=5, adjudicated 2 -> 7

    # Now a re-review of P2 yields a materially different pair -> new dispute.
    p2a = _find_task_for_point(tasks, "P2", slot="A")
    r = client.post(
        f"/api/dispatcher/tasks/{p2a['task_id']}/replace",
        json={"reason": "复核发现原评阅材料不完整，取消后重派"},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    new_task_id = r.json()["task_id"]
    # Need to claim/assign the replacement task; tasks mapping was captured earlier.
    detail = _detail(client, world["dispatcher"], script_id)
    task = next(t for t in detail["tasks"] if t["task_id"] == new_task_id)
    r = _claim(client, world["reviewers"]["a"], new_task_id)
    if r.status_code != 200:
        r = _assign(client, world["dispatcher"], new_task_id, world["reviewer_ids"]["a"])
    assert r.status_code == 200, r.text
    assert _submit(client, world["reviewers"]["a"], new_task_id, [{"point_key": "P2", "score": 9, "comment": "重新评阅后显著不同"}]).status_code == 200

    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P2"]["status"] == "DISPUTE_OPEN"

    preview2 = client.get(f"/api/publisher/scripts/{script_id}/preview", headers=world["publisher"]).json()
    assert preview2["ready"] is False
    overview = client.get("/api/publisher/overview", headers=world["publisher"]).json()
    row = next(x for x in overview["scripts"] if x["script_id"] == script_id)
    assert row["publication"]["status"] == "INVALIDATED"
    # Attempting a fresh publish of the same script is refused while unresolved.
    r = client.post(
        f"/api/publisher/scripts/{script_id}/publish",
        json={"explanation": "尝试在存在新分歧时重新发布"},
        headers=world["publisher"],
    )
    assert r.status_code == 412


def test_whole_script_mode_creates_two_tasks_and_blocks_same_person(world):
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    r = _dispatch(client, world["dispatcher"], script_id, "WHOLE_SCRIPT")
    assert r.status_code == 200, r.text
    assert r.json()["task_count"] == 2
    assert r.json()["estimate"]["completion_minutes"] == 8
    detail = _detail(client, world["dispatcher"], script_id)
    assert all(t["mode"] == "WHOLE_SCRIPT" for t in detail["tasks"])
    assert len(detail["tasks"]) == 2
    # Splitting the same script isn't allowed after a plan exists.
    r = client.post(f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"])
    assert r.status_code == 409

    tasks = _tasks(client, world["dispatcher"], script_id)
    t_a = next(t for t in tasks.values() if t["slot"] == "A")
    t_b = next(t for t in tasks.values() if t["slot"] == "B")
    assert _claim(client, world["reviewers"]["a"], t_a["task_id"]).status_code == 200
    r = _claim(client, world["reviewers"]["alias"], t_b["task_id"])
    assert r.status_code == 409 and r.json()["code"] == "SAME_PERSON_DOUBLE_REVIEW"

    # Whole task requires both rubric points and enforces the publication step.
    r = _submit(
        client, world["reviewers"]["a"], t_a["task_id"],
        [{"point_key": "P1", "score": 4, "comment": "P1"}],
    )
    assert r.status_code == 400 and r.json()["code"] == "MISSING_POINTS"
    r = _submit(
        client, world["reviewers"]["a"], t_a["task_id"],
        [{"point_key": "P1", "score": 4, "comment": "P1"}, {"point_key": "P2", "score": 1, "comment": "P2"}],
    )
    assert r.status_code == 200, r.text


def test_peer_hidden_until_both_submit(world):
    """Double-blind enforcement: neither side sees the other until both submit."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    tasks = {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}
    p1a, p1b = tasks[("P1", "A")], tasks[("P1", "B")]

    client.post(f"/api/reviewer/tasks/{p1a}/claim", headers=world["reviewers"]["a"])
    client.post(f"/api/reviewer/tasks/{p1b}/claim", headers=world["reviewers"]["b"])
    client.post(
        f"/api/reviewer/tasks/{p1a}/submit",
        json={"items": [{"point_key": "P1", "score": 4, "comment": "甲的意见"}]},
        headers=world["reviewers"]["a"],
    )

    # Reviewer A has submitted but B has not: A must see nothing of B.
    a_view = client.get(f"/api/reviewer/tasks/{p1a}", headers=world["reviewers"]["a"]).json()
    assert a_view["peer_visibility"][0]["peer_visible"] is False
    assert a_view["peer_visibility"][0]["peers"] == []

    # B has not submitted yet, so B also cannot see A's opinion.
    b_view = client.get(f"/api/reviewer/tasks/{p1b}", headers=world["reviewers"]["b"]).json()
    assert b_view["peer_visibility"][0]["peer_visible"] is False
    assert b_view["peer_visibility"][0]["peers"] == []

    client.post(
        f"/api/reviewer/tasks/{p1b}/submit",
        json={"items": [{"point_key": "P1", "score": 6, "comment": "乙的意见"}]},
        headers=world["reviewers"]["b"],
    )
    a_view = client.get(f"/api/reviewer/tasks/{p1a}", headers=world["reviewers"]["a"]).json()
    b_view = client.get(f"/api/reviewer/tasks/{p1b}", headers=world["reviewers"]["b"]).json()
    for view in (a_view, b_view):
        assert view["peer_visibility"][0]["peer_visible"] is True
        assert len(view["peer_visibility"][0]["peers"]) == 1

    # 4 vs 6 is within the 2-point threshold -> averaged, not disputed.
    assert _detail(client, world["dispatcher"], script_id)["state"]["points"][0]["status"] == "MEAN_RESOLVED"


def test_qualification_revocation_voids_already_submitted_review(world):
    """A submitted review is revoked together with the qualification that produced it."""
    client = world["client"]
    script_id, tasks, _ids = setup_split_two_point(client, world)
    p1a = _find_task_for_point(tasks, "P1", slot="A")
    p1b = _find_task_for_point(tasks, "P1", slot="B")
    assert _claim(client, world["reviewers"]["a"], p1a["task_id"]).status_code == 200
    assert _claim(client, world["reviewers"]["b"], p1b["task_id"]).status_code == 200
    assert _submit(client, world["reviewers"]["a"], p1a["task_id"], [{"point_key": "P1", "score": 4, "comment": "甲"}]).status_code == 200
    assert _submit(client, world["reviewers"]["b"], p1b["task_id"], [{"point_key": "P1", "score": 6, "comment": "乙"}]).status_code == 200
    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P1"]["status"] == "MEAN_RESOLVED"

    quals = client.get("/api/dispatcher/qualifications", headers=world["dispatcher"]).json()
    target = next(
        q for q in quals
        if q["user_id"] == world["reviewer_user_ids"]["a"] and q["point_key"] == "P1"
    )
    subjects = client.get("/api/dispatcher/subjects", headers=world["dispatcher"]).json()
    subject_id = next(x["id"] for x in subjects if x["name"] == target["subject"])
    r = client.post(
        "/api/dispatcher/qualifications/revoke",
        params={"subject_id": subject_id, "point_key": "P1", "user_id": target["user_id"]},
        json={"reason": "复核发现该评阅人与考生存在利益关系，撤销资格"},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text

    detail = _detail(client, world["dispatcher"], script_id)
    states = {p["point_key"]: p for p in detail["state"]["points"]}
    assert states["P1"]["status"] == "ONE_SUBMISSION"
    assert states["P1"]["mean_exact"] is None


def test_adjudicator_qualification_revocation_releases_dispute(world):
    """Revoking an expert's adjudication qualification frees the dispute they held."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    client.post(
        f"/api/dispatcher/scripts/{script_id}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=world["dispatcher"]).json()
    tasks = {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}
    for reviewer, (point, slot), score in (
        (world["reviewers"]["a"], ("P2", "A"), 1),
        (world["reviewers"]["b"], ("P2", "B"), 5),
    ):
        tid = tasks[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": "意见"}]},
            headers=reviewer,
        )
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d = next(x for x in disputes if x["point_key"] == "P2")
    assert client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
        json={"adjudicator_user_id": world["expert_ids"]["wu"]},
        headers=world["dispatcher"],
    ).status_code == 200

    quals = client.get("/api/dispatcher/qualifications", headers=world["dispatcher"]).json()
    target = next(
        q for q in quals
        if q["user_id"] == world["expert_ids"]["wu"] and q["point_key"] == "P2" and q["capability"] == "ADJUDICATE"
    )
    subjects = client.get("/api/dispatcher/subjects", headers=world["dispatcher"]).json()
    subject_id = next(x["id"] for x in subjects if x["name"] == target["subject"])
    # Revoking the ADJUDICATE capability releases the dispute back to OPEN so
    # it can be reassigned to another qualified expert.
    r = client.post(
        "/api/dispatcher/qualifications/revoke",
        params={
            "subject_id": subject_id,
            "point_key": "P2",
            "user_id": world["expert_ids"]["wu"],
            "capability": "ADJUDICATE",
        },
        json={"reason": "裁定专家回避：与该卷存在利益关系，撤销该点裁定资格"},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    d_after = next(x for x in disputes if x["dispute_id"] == d["dispute_id"])
    assert d_after["status"] == "OPEN"
    assert d_after["adjudicator_user_id"] is None
    # The now-unqualified expert can no longer be assigned.
    r = client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
        json={"adjudicator_user_id": world["expert_ids"]["wu"]},
        headers=world["dispatcher"],
    )
    assert r.status_code == 412 and r.json()["code"] == "ADJUDICATOR_NOT_QUALIFIED"
    # The other qualified expert can take it.
    r = client.post(
        f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
        json={"adjudicator_user_id": world["expert_ids"]["qian"]},
        headers=world["dispatcher"],
    )
    assert r.status_code == 200, r.text
    ok = client.post(
        f"/api/adjudicator/disputes/{d['dispute_id']}/adjudicate",
        json={"final_score": "3", "reason": "两份意见差异大，结合作答取偏严分数"},
        headers=world["experts"]["qian"],
    )
    assert ok.status_code == 200, ok.text

