"""Dispatch-mode arithmetic and cross-script adjudicator contention."""

from __future__ import annotations


def _task_map(client, headers, script_id):
    detail = client.get(f"/api/dispatcher/scripts/{script_id}", headers=headers).json()
    return {(t["point_key"], t["slot"]): t["task_id"] for t in detail["tasks"]}, detail


def test_estimate_reports_whole_vs_split_for_two_point_sample(world):
    """The sample brief: whole = 2 tasks / 8 min; split = 4 tasks / 6 min."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    whole = client.get(
        f"/api/dispatcher/scripts/{script_id}/estimate?mode=WHOLE_SCRIPT", headers=world["dispatcher"]
    ).json()
    split = client.get(
        f"/api/dispatcher/scripts/{script_id}/estimate?mode=SPLIT_POINTS", headers=world["dispatcher"]
    ).json()
    assert whole["task_count"] == 2
    assert whole["completion_minutes"] == 8  # 6 + 2, sequential for one reviewer
    assert whole["point_estimates"] == {"P1": 6, "P2": 2}
    assert split["task_count"] == 4
    assert split["completion_minutes"] == 6  # longest single point, parallel reviewers
    assert split["reviewer_slots"] == 4


def test_duplicate_accounts_do_not_inflate_eligible_pool(world):
    """reviewer.a and reviewer.alias are one person; the pool counts persons."""
    client = world["client"]
    script_id = world["scripts"]["S-2026-001"]
    est = client.get(
        f"/api/dispatcher/scripts/{script_id}/estimate?mode=SPLIT_POINTS", headers=world["dispatcher"]
    ).json()
    assert est["eligible_shortfalls"] == []  # 4 distinct persons remain
    users = client.get("/api/dispatcher/reviewers", headers=world["dispatcher"]).json()
    persons = {u["person_id"] for u in users}
    assert len(persons) == 4
    assert len(users) == 5


def test_cross_script_last_expert_contention(world):
    """Two dispatchers, two scripts, one remaining expert person -> second assign 409."""
    client = world["client"]
    a = world["scripts"]["S-2026-001"]
    b = world["scripts"]["S-2026-002"]
    client.post(
        f"/api/dispatcher/scripts/{a}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    client.post(
        f"/api/dispatcher/scripts/{b}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher2"]
    )
    tasks_a, _ = _task_map(client, world["dispatcher"], a)
    tasks_b, _ = _task_map(client, world["dispatcher"], b)
    # Disputes: P2 on script A (1 vs 5), H1 on script B (1 vs 6).
    for point, slot, reviewer, score, tasks in (
        ("P2", "A", world["reviewers"]["a"], 1, tasks_a),
        ("P2", "B", world["reviewers"]["b"], 5, tasks_a),
        ("H1", "A", world["reviewers"]["c"], 1, tasks_b),
        ("H1", "B", world["reviewers"]["d"], 6, tasks_b),
    ):
        tid = tasks[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": "意见"}]},
            headers=reviewer,
        )
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    da = next(d for d in disputes if d["script_id"] == a)
    db_ = next(d for d in disputes if d["script_id"] == b)
    wu = world["expert_ids"]["wu"]

    r1 = client.post(
        f"/api/dispatcher/disputes/{da['dispute_id']}/assign",
        json={"adjudicator_user_id": wu},
        headers=world["dispatcher"],
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        f"/api/dispatcher/disputes/{db_['dispute_id']}/assign",
        json={"adjudicator_user_id": wu},
        headers=world["dispatcher2"],
    )
    assert r2.status_code == 409
    assert r2.json()["code"] == "ADJUDICATOR_BUSY"

    # Completing the first releases the person for the second.
    ok = client.post(
        f"/api/adjudicator/disputes/{da['dispute_id']}/adjudicate",
        json={"final_score": "2", "reason": "两份意见差异大，结合作答取偏严中间分"},
        headers=world["experts"]["wu"],
    )
    assert ok.status_code == 200, ok.text
    r3 = client.post(
        f"/api/dispatcher/disputes/{db_['dispute_id']}/assign",
        json={"adjudicator_user_id": wu},
        headers=world["dispatcher2"],
    )
    assert r3.status_code == 200, r3.text


def test_whole_and_split_produce_same_grading_rule(world):
    """Whichever dispatch mode is used, the result (mean 5 + adjudicated 3) is identical."""
    client = world["client"]
    a = world["scripts"]["S-2026-001"]
    b = world["scripts"]["S-2026-004"]
    # A: split mode; B: whole mode with the same scores.
    client.post(
        f"/api/dispatcher/scripts/{a}/dispatch", json={"mode": "SPLIT_POINTS"}, headers=world["dispatcher"]
    )
    client.post(
        f"/api/dispatcher/scripts/{b}/dispatch", json={"mode": "WHOLE_SCRIPT"}, headers=world["dispatcher"]
    )

    tasks_a, _ = _task_map(client, world["dispatcher"], a)
    for point, slot, reviewer, score in (
        ("P1", "A", world["reviewers"]["a"], 4),
        ("P1", "B", world["reviewers"]["b"], 6),
        ("P2", "A", world["reviewers"]["c"], 1),
        ("P2", "B", world["reviewers"]["d"], 5),
    ):
        tid = tasks_a[(point, slot)]
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={"items": [{"point_key": point, "score": score, "comment": f"{point}-{slot}"}]},
            headers=reviewer,
        )

    tasks_b, _ = _task_map(client, world["dispatcher"], b)
    whole_a = tasks_b[(None, "A")]
    whole_b = tasks_b[(None, "B")]
    for tid, reviewer, p1, p2 in (
        (whole_a, world["reviewers"]["a"], 4, 1),
        (whole_b, world["reviewers"]["b"], 6, 5),
    ):
        client.post(f"/api/reviewer/tasks/{tid}/claim", headers=reviewer)
        r = client.post(
            f"/api/reviewer/tasks/{tid}/submit",
            json={
                "items": [
                    {"point_key": "P1", "score": p1, "comment": "P1 意见"},
                    {"point_key": "P2", "score": p2, "comment": "P2 意见"},
                ]
            },
            headers=reviewer,
        )
        assert r.status_code == 200, r.text

    for sid in (a, b):
        state = client.get(f"/api/dispatcher/scripts/{sid}", headers=world["dispatcher"]).json()["state"]
        statuses = {p["point_key"]: p["status"] for p in state["points"]}
        assert statuses == {"P1": "MEAN_RESOLVED", "P2": "DISPUTE_OPEN"}

    # Resolve both disputes with the same adjudicated score.
    disputes = client.get("/api/dispatcher/disputes", headers=world["dispatcher"]).json()
    for d in sorted(disputes, key=lambda x: x["script_id"]):
        client.post(
            f"/api/dispatcher/disputes/{d['dispute_id']}/assign",
            json={"adjudicator_user_id": world["expert_ids"]["wu"]},
            headers=world["dispatcher"],
        )
        ok = client.post(
            f"/api/adjudicator/disputes/{d['dispute_id']}/adjudicate",
            json={"final_score": "3", "reason": "两份意见差异大，结合作答取较严分数"},
            headers=world["experts"]["wu"],
        )
        assert ok.status_code == 200, ok.text

    for sid in (a, b):
        preview = client.get(f"/api/publisher/scripts/{sid}/preview", headers=world["publisher"]).json()
        assert preview["ready"] is True
        assert preview["exact_total"] == "8.0000"
        assert preview["published_score"] == 8
