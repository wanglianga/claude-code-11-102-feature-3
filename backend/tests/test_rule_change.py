"""Scoring-rule change governance: trial, approval boundary and migration.

Covers the A/B six-point fixture end to end:

* weight-only change maps only-A 3->2 and only-B 3->4;
* a total-only opinion without A/B detail cannot be reverse-mapped;
* condition changes invalidate the mapping;
* trial opinions are independent and never formal double grading;
* withdrawn origins block mapping until switched to retrial;
* post-approval scope amendment freezes a late old-rule submission;
* old adjudicated 3/0 -> mapped 2/0 -> platform mean 1, old award archived;
* release notes / score deltas / supervisor todo board are exposed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.db import SessionLocal
from app.models import Dispute, MigrationItem, SubmissionItem, Task

PASSWORD = "Passw0rd!"

NEW_CRITERIA = "判断条件不变，仅权重改为 A 2 分、B 4 分，上限仍 6。"
PROOF = "新规则不新增判断，旧意见已分别记录 A/B 成立与否，旧细目足以表达新分数。"


@pytest.fixture
def ctx(world):
    client = world["client"]
    login = world["login"]
    sup = login("supervisor.zhou")
    opts = client.get("/api/supervisor/options", headers=sup).json()
    subj = next(s for s in opts["subjects"] if s["code"] == "SUB-AB6")
    rub = next(r for r in subj["rubrics"] if r["code"] == "RB-AB6")
    changes = client.get("/api/supervisor/changes", headers=sup).json()
    change = next(c for c in changes if c["code"] == "RC-AB-W2")
    return {
        **world,
        "sup": sup,
        "subject_id": subj["id"],
        "rubric_id": rub["id"],
        "change_id": change["id"],
        "ab": world["scripts"],
        "reviewer_ids": world["reviewer_user_ids"],
    }


def _change_detail(ctx):
    r = ctx["client"].get(f"/api/supervisor/changes/{ctx['change_id']}", headers=ctx["sup"])
    assert r.status_code == 200, r.text
    return r.json()


def _script_preview(detail, code):
    return next(s for s in detail["plan_preview"]["scripts"] if s["script_ref"].endswith(code))


def _approve(ctx, *, mapping=True, default_route="AUTO", routes=None, note="试评影响已核对，批准投用。"):
    payload = {
        "approval_note": note,
        "mapping_approved": mapping,
        "default_route": default_route,
    }
    if routes is not None:
        payload["routes"] = routes
    r = ctx["client"].post(
        f"/api/supervisor/changes/{ctx['change_id']}/approve", headers=ctx["sup"], json=payload
    )
    return r


def _start_case(ctx, script_id):
    return ctx["client"].post(
        f"/api/supervisor/changes/{ctx['change_id']}/scripts/{script_id}/start",
        headers=ctx["sup"],
    )


def _case_for(detail, script_id):
    return next(c for c in detail["cases"] if c["script_id"] == script_id)


# ---------------------------------------------------------------------------
# preview numbers
# ---------------------------------------------------------------------------
def test_ab_mapping_preview_produces_2_and_4_and_flags_missing_detail(ctx):
    detail = _change_detail(ctx)
    pv = detail["plan_preview"]
    assert pv["mapping_global_valid"] is True

    expectations = {
        "RC-AB-11": ("6.00", "6.00"),
        "RC-AB-10": ("3.00", "2.00"),
        "RC-AB-01": ("3.00", "4.00"),
        "RC-AB-00": ("0.00", "0.00"),
    }
    for code, (old, new) in expectations.items():
        sc = _script_preview(detail, code)
        assert len(sc["opinions"]) == 2
        for op in sc["opinions"]:
            assert op["old_score"] == old
            assert op["mapping"]["eligible"] is True
            assert op["mapping"]["new_score"] == new
        # Full retrial route always costs one new task per independent opinion.
        assert sc["retrial_route"]["new_review_tasks"] == 2

    t3 = _script_preview(detail, "RC-AB-T3")
    mapped = next(o for o in t3["opinions"] if o["mapping"]["eligible"])
    unmappable = next(o for o in t3["opinions"] if not o["mapping"]["eligible"])
    assert mapped["mapping"]["new_score"] == "2.00"
    assert unmappable["has_detail"] is False
    assert unmappable["old_score"] == "3.00"
    assert "缺少" in unmappable["mapping"]["reason"] and "总分" in unmappable["mapping"]["reason"]
    assert pv["unmappable_count"] >= 1

    dsp = _script_preview(detail, "RC-AB-DSP")
    new_scores = sorted(o["mapping"]["new_score"] for o in dsp["opinions"])
    assert new_scores == ["0.00", "2.00"]


def test_trial_opinions_are_independent_and_grant_no_adjudication_power(ctx):
    client = ctx["client"]
    c_id = ctx["reviewer_ids"]["c"]
    sid = ctx["ab"]["RC-AB-10"]

    payload = {
        "title": "测试申请-试评退回流程",
        "subject_id": ctx["subject_id"],
        "rubric_id": ctx["rubric_id"],
        "point_key": "ABX",
        "change_summary": "仅把 A/B 权重从 3/3 调整为 2/4，用于验证试评退回。",
        "changed_conditions": [],
        "weight_change": {"old": {"A": "3", "B": "3"}, "new": {"A": "2", "B": "4"}},
        "effective_scope": "仅 RC-AB-10",
        "scope_session_ids": [sid],
        "new_rule": {"criteria": NEW_CRITERIA, "max_score": "6", "step": "1",
                     "weights": {"A": "2", "B": "4"}},
        "mapping_spec": {
            "detail_keys": ["A", "B"], "formula": "weighted_flags",
            "weights": {"A": "2", "B": "4"}, "cap": "6", "step": "1",
            "no_new_judgment": True, "proof": PROOF,
        },
    }
    r = client.post("/api/supervisor/changes", headers=ctx["sup"], json=payload)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]

    r = client.post(f"/api/supervisor/changes/{cid}/trial/start", headers=ctx["sup"],
                    json={"reviewer_user_ids": [c_id]})
    assert r.status_code == 200, r.text

    trials = client.get("/api/reviewer/trials", headers=ctx["reviewers"]["c"]).json()["trial_tasks"]
    tt = next(t for t in trials if t["change_id"] == cid)
    r = client.post(f"/api/reviewer/trials/{tt['trial_task_id']}/submit",
                    headers=ctx["reviewers"]["c"],
                    json={"score": "2", "findings": {"A": True, "B": False},
                          "comment": "试评：仅 A 成立，按新权重 2 分。"})
    assert r.status_code == 200, r.text

    # Trial can be returned; the submitted independent opinion is preserved.
    r = client.post(f"/api/supervisor/changes/{cid}/trial/return", headers=ctx["sup"],
                    json={"reason": "请补充 B 不成立的原文依据"})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "TRIAL_RETURNED"
    round0 = detail["rounds"][-1]
    assert round0["status"] == "RETURNED"
    assert round0["tasks"][0]["opinion"]["score"] == "2.00"

    # Trial never altered formal grading: RC-AB-10 stays old-rule 3/3 -> 3.
    sd = client.get(f"/api/dispatcher/scripts/{sid}", headers=ctx["dispatcher"]).json()
    ps = next(p for p in sd["state"]["points"] if p["point_key"] == "ABX")
    assert Decimal(ps["effective_score"]) == Decimal("3.0000")

    # Participating in trial grants no adjudicator qualification/listing power.
    adjs = client.get("/api/dispatcher/adjudicators", headers=ctx["dispatcher"]).json()
    c_entry = next(a for a in adjs if a["user_id"] == c_id)
    assert "ABX" not in c_entry["qualified_points"]
    # And reviewer.c cannot adjudicate even if they guess the endpoint.
    queue = client.get("/api/adjudicator/queue", headers=ctx["reviewers"]["c"])
    assert queue.status_code == 200
    assert queue.json()["assigned"] == []


def test_candidate_cannot_access_supervisor_console(ctx):
    r = ctx["client"].get("/api/supervisor/changes", headers=ctx["candidates"]["demo"])
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# approval + full mapping migration + adjudication rule
# ---------------------------------------------------------------------------
def test_approve_and_map_all_combos_and_dsp_mean_one(ctx):
    client = ctx["client"]
    assert _approve(ctx).status_code == 200
    detail = _change_detail(ctx)

    expected = {
        "RC-AB-11": Decimal("6"),
        "RC-AB-10": Decimal("2"),
        "RC-AB-01": Decimal("4"),
        "RC-AB-00": Decimal("0"),
        "RC-AB-DSP": Decimal("1"),
    }
    for code, score in expected.items():
        sid = ctx["ab"][code]
        r = _start_case(ctx, sid)
        assert r.status_code == 200, (code, r.text)
        board = r.json()
        assert board["status"] == "DONE", board
        assert Decimal(board["point_state"]["effective_score"]) == score
        if code == "RC-AB-DSP":
            assert Decimal(board["old_exact_total"]) == 3
            assert Decimal(board["new_exact_total"]) == 1
            assert Decimal(board["score_delta"]) == -2

    # Old adjudication fact is preserved but archived, not the new result.
    db = SessionLocal()
    try:
        dsp_id = ctx["ab"]["RC-AB-DSP"]
        disputes = db.query(Dispute).filter_by(script_id=dsp_id, point_key="ABX").all()
        assert len(disputes) == 1
        assert disputes[0].status == "SUPERSEDED"
        assert Decimal(disputes[0].final_score) == 3
        # Provenance + source preservation on migrated items.
        mapped = db.query(SubmissionItem).filter(
            SubmissionItem.point_key == "ABX",
            SubmissionItem.provenance["type"].astext == "MAPPED_DETAIL",
        ).count()
        assert mapped >= 10  # two opinions x five fully-mapped scripts
        superseded = db.query(SubmissionItem).filter_by(item_status="SUPERSEDED").count()
        assert superseded >= 10
    finally:
        db.close()

    # Formal task list exposes the system mapping tasks.
    sd = client.get(f"/api/dispatcher/scripts/{ctx['ab']['RC-AB-10']}",
                    headers=ctx["dispatcher"]).json()
    assert any(t["mode"] == "MIGRATION" and t["status"] == "SUBMITTED" for t in sd["tasks"])


def test_t3_mixed_mapping_and_retrial_completes_double_review(ctx):
    client = ctx["client"]
    assert _approve(ctx).status_code == 200
    t3 = ctx["ab"]["RC-AB-T3"]
    r = _start_case(ctx, t3)
    assert r.status_code == 200, r.text
    board = r.json()
    assert board["status"] == "STARTED"
    assert board["point_state"]["status"] == "ONE_SUBMISSION"

    retrial_item = next(i for i in board["items"] if i["route"] == "RETRIAL")
    assert retrial_item["unmappable_reason"]
    task_id = retrial_item["retrial_task_id"]
    assert task_id is not None

    # Independent reviewer c claims and completes the new-rule retrial.
    assert client.post(f"/api/reviewer/tasks/{task_id}/claim",
                       headers=ctx["reviewers"]["c"]).status_code == 200
    r = client.post(f"/api/reviewer/tasks/{task_id}/submit", headers=ctx["reviewers"]["c"],
                    json={"items": [{"point_key": "ABX", "score": "2",
                                     "comment": "重新评阅：仅 A 成立，按新细则给 2 分。"}]})
    assert r.status_code == 200, r.text

    detail = _change_detail(ctx)
    case = _case_for(detail, t3)
    assert case["status"] == "DONE"
    # mapped 2 + retrial 2 -> mean 2
    assert Decimal(case["point_state"]["effective_score"]) == Decimal("2.0000")


def test_dsp_release_preview_and_publish_carries_change_note(ctx):
    client = ctx["client"]
    publisher = ctx["publisher"]
    assert _approve(ctx).status_code == 200
    dsp = ctx["ab"]["RC-AB-DSP"]
    assert _start_case(ctx, dsp).status_code == 200

    prev = client.get(f"/api/publisher/scripts/{dsp}/preview", headers=publisher)
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["ready"] is True
    assert p["published_score"] == 1
    assert p["rule_change_notes"] and p["rule_change_notes"][0]["change_code"] == "RC-AB-W2"
    assert "RC-AB-W2" in p["release_note_suggestion"]

    r = client.post(f"/api/publisher/scripts/{dsp}/publish", headers=publisher,
                    json={"explanation": p["release_note_suggestion"] + " 复核确认后发布。",
                          "expected_snapshot_hash": p["snapshot_hash"]})
    assert r.status_code == 200, r.text
    assert r.json()["published_score"] == 1


# ---------------------------------------------------------------------------
# withdrawn origin blocks mapping until rerouted to retrial
# ---------------------------------------------------------------------------
def test_withdrawn_origin_blocks_mapping_then_reroute_and_retrial(ctx):
    client = ctx["client"]
    assert _approve(ctx).status_code == 200
    sid = ctx["ab"]["RC-AB-01"]

    # Revoke reviewer a's ABX review qualification after approval: this cancels
    # their old tasks and voids the original independent opinion.
    a_id = ctx["reviewer_ids"]["a"]
    r = client.post(
        f"/api/dispatcher/qualifications/revoke?subject_id={ctx['subject_id']}"
        f"&point_key=ABX&user_id={a_id}&capability=REVIEW",
        headers=ctx["dispatcher"], json={"reason": "资格材料复核未通过"},
    )
    assert r.status_code == 200, r.text

    r = _start_case(ctx, sid)
    assert r.status_code == 409
    assert r.json()["code"] == "MIGRATION_ITEM_BLOCKED"
    assert r.json()["detail"]["blocked"]

    board = client.get("/api/supervisor/board", headers=ctx["sup"]).json()
    assert any(t["kind"] == "BLOCKED_WITHDRAWN" for t in board["todos"])

    detail = _change_detail(ctx)
    case = _case_for(detail, sid)
    blocked_item = next(i for i in case["items"] if i["state"] == "BLOCKED_WITHDRAWN")
    r = client.post(f"/api/supervisor/migration-items/{blocked_item['migration_item_id']}/route",
                    headers=ctx["sup"], json={"route": "RETRIAL"})
    assert r.status_code == 200, r.text

    r = _start_case(ctx, sid)
    assert r.status_code == 200, r.text
    board = r.json()
    assert board["status"] == "STARTED"
    reroute = next(i for i in board["items"] if i["migration_item_id"]
                   == blocked_item["migration_item_id"])
    assert reroute["route"] == "RETRIAL" and reroute["retrial_task_id"]

    task_id = reroute["retrial_task_id"]
    assert client.post(f"/api/reviewer/tasks/{task_id}/claim",
                       headers=ctx["reviewers"]["c"]).status_code == 200
    r = client.post(f"/api/reviewer/tasks/{task_id}/submit", headers=ctx["reviewers"]["c"],
                    json={"items": [{"point_key": "ABX", "score": "4",
                                     "comment": "重新评阅：仅 B 成立，按新权重 4 分。"}]})
    assert r.status_code == 200, r.text
    detail = _change_detail(ctx)
    case = _case_for(detail, sid)
    assert case["status"] == "DONE"
    assert Decimal(case["point_state"]["effective_score"]) == Decimal("4.0000")


# ---------------------------------------------------------------------------
# post-approval scope amendment + late old-rule submission
# ---------------------------------------------------------------------------
def test_scope_amendment_freezes_late_old_task_submission(ctx):
    client = ctx["client"]
    assert _approve(ctx).status_code == 200
    late = ctx["ab"]["RC-AB-LATE"]
    zero = ctx["ab"]["RC-AB-00"]

    r = client.post(f"/api/supervisor/changes/{ctx['change_id']}/scope", headers=ctx["sup"],
                    json={"add_script_ids": [late], "remove_script_ids": [zero]})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert late in detail["scope_session_ids"]
    assert zero not in detail["scope_session_ids"]
    late_case = _case_for(detail, late)
    assert late_case["status"] == "PENDING"

    sd = client.get(f"/api/dispatcher/scripts/{late}", headers=ctx["dispatcher"]).json()
    task = next(t for t in sd["tasks"] if t["status"] == "CLAIMED")
    assert task["reviewer_user_id"] == ctx["reviewer_ids"]["b"]

    r = client.post(f"/api/reviewer/tasks/{task['task_id']}/submit",
                    headers=ctx["reviewers"]["b"],
                    json={"items": [{"point_key": "ABX", "score": "3",
                                     "comment": "批准后才完成的旧规则迟到提交。"}]})
    assert r.status_code == 409
    assert r.json()["code"] == "RULE_OLD_VERSION_FROZEN"

    # Task remains unsubmitted and no formal submission was created.
    sd = client.get(f"/api/dispatcher/scripts/{late}", headers=ctx["dispatcher"]).json()
    assert next(t for t in sd["tasks"] if t["task_id"] == task["task_id"])["status"] == "CLAIMED"
    db = SessionLocal()
    try:
        assert db.query(Task).filter_by(id=task["task_id"]).one().status == "CLAIMED"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# unchanged points are never reopened
# ---------------------------------------------------------------------------
def test_unchanged_rubric_point_stays_valid_when_another_point_migrates(ctx):
    client = ctx["client"]
    sid = ctx["scripts"]["S-2026-001"]
    disp = ctx["dispatcher"]

    r = client.post(f"/api/dispatcher/scripts/{sid}/dispatch", headers=disp,
                    json={"mode": "SPLIT_POINTS"})
    assert r.status_code == 200, r.text
    tasks = client.get(f"/api/dispatcher/scripts/{sid}", headers=disp).json()["tasks"]

    def task(point, slot):
        return next(t for t in tasks if t["point_key"] == point and t["slot"] == slot)

    # Assign P1 to a/b and P2 to c/d (distinct persons per point).
    pairs = [
        (task("P1", "A"), "a", "4"), (task("P1", "B"), "b", "6"),
        (task("P2", "A"), "c", "5"), (task("P2", "B"), "d", "5"),
    ]
    for t, who, score in pairs:
        uid = ctx["reviewer_ids"][who]
        assert client.post(f"/api/dispatcher/tasks/{t['task_id']}/assign",
                           headers=disp, json={"reviewer_user_id": uid}).status_code == 200
        r = client.post(f"/api/reviewer/tasks/{t['task_id']}/submit",
                        headers=ctx["reviewers"][who],
                        json={"items": [{"point_key": t["point_key"], "score": score,
                                         "comment": f"{who} 对 {t['point_key']} 的独立意见 {score} 分，原文意见保留。"}]})
        assert r.status_code == 200, r.text

    before = client.get(f"/api/dispatcher/scripts/{sid}", headers=disp).json()["state"]["points"]
    assert Decimal(next(p for p in before if p["point_key"] == "P1")["effective_score"]) == 5
    assert Decimal(next(p for p in before if p["point_key"] == "P2")["effective_score"]) == 5

    essay = next(s for s in client.get("/api/supervisor/options", headers=ctx["sup"]).json()["subjects"]
                 if s["code"] == "SUB-ESSAY")
    rb = next(r for r in essay["rubrics"] if r["code"] == "RB-ESSAY-2P")
    payload = {
        "title": "仅调整 P1 的变更（验证 P2 不重开）",
        "subject_id": essay["id"], "rubric_id": rb["id"], "point_key": "P1",
        "change_summary": "P1 权重描述澄清，旧 P1 细目不足，全部重新评阅；P2 不改变。",
        "changed_conditions": [], "effective_scope": "仅 S-2026-001",
        "scope_session_ids": [sid],
        "new_rule": {"criteria": "P1 澄清后的细则，上限 10，步长 1。", "max_score": "10", "step": "1"},
    }
    cid = client.post("/api/supervisor/changes", headers=ctx["sup"], json=payload).json()["id"]
    c_id = ctx["reviewer_ids"]["c"]
    client.post(f"/api/supervisor/changes/{cid}/trial/start", headers=ctx["sup"],
                json={"reviewer_user_ids": [c_id]})
    tt = next(t for t in client.get("/api/reviewer/trials", headers=ctx["reviewers"]["c"]).json()["trial_tasks"]
              if t["change_id"] == cid)
    client.post(f"/api/reviewer/trials/{tt['trial_task_id']}/submit", headers=ctx["reviewers"]["c"],
                json={"score": "5", "findings": {}, "comment": "P1 新细则试评意见内容。"})
    client.post(f"/api/supervisor/changes/{cid}/trial/close", headers=ctx["sup"], json={})
    r = client.post(f"/api/supervisor/changes/{cid}/approve", headers=ctx["sup"],
                    json={"approval_note": "P1 全部重评，P2 保持不变。", "mapping_approved": False,
                          "default_route": "RETRIAL"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/supervisor/changes/{cid}/scripts/{sid}/start", headers=ctx["sup"])
    assert r.status_code == 200, r.text

    db = SessionLocal()
    try:
        p2_items = db.query(SubmissionItem).filter_by(point_key="P2").all()
        assert p2_items and all(i.item_status == "VALID" for i in p2_items)
        p1_old = db.query(SubmissionItem).filter_by(point_key="P1", item_status="SUPERSEDED").count()
        assert p1_old == 2
    finally:
        db.close()

    # P2 resolution is untouched; P1 waits for two new reviews.
    mid = client.get(f"/api/dispatcher/scripts/{sid}", headers=disp).json()["state"]["points"]
    assert Decimal(next(p for p in mid if p["point_key"] == "P2")["effective_score"]) == 5
    assert next(p for p in mid if p["point_key"] == "P1")["status"] in ("INCOMPLETE", "ONE_SUBMISSION")

    # Complete the two P1 retrial tasks with c/d (not prior P1 reviewers a/b).
    detail = client.get(f"/api/supervisor/changes/{cid}", headers=ctx["sup"]).json()
    case = _case_for(detail, sid)
    retrial_ids = [i["retrial_task_id"] for i in case["items"] if i["route"] == "RETRIAL"]
    assert len(retrial_ids) == 2
    for who, tid, score in (("c", retrial_ids[0], "5"), ("d", retrial_ids[1], "5")):
        assert client.post(f"/api/reviewer/tasks/{tid}/claim",
                           headers=ctx["reviewers"][who]).status_code == 200
        rr = client.post(f"/api/reviewer/tasks/{tid}/submit", headers=ctx["reviewers"][who],
                         json={"items": [{"point_key": "P1", "score": score,
                                          "comment": "新细则下重新独立评阅 P1。"}]})
        assert rr.status_code == 200, rr.text

    final = client.get(f"/api/dispatcher/scripts/{sid}", headers=disp).json()["state"]
    assert final["ready"] is True
    assert Decimal(next(p for p in final["points"] if p["point_key"] == "P1")["effective_score"]) == 5
    assert Decimal(next(p for p in final["points"] if p["point_key"] == "P2")["effective_score"]) == 5


# ---------------------------------------------------------------------------
# condition change invalidates mapping
# ---------------------------------------------------------------------------
def test_condition_change_invalidates_mapping_and_forces_retrial(ctx):
    client = ctx["client"]
    sid = ctx["ab"]["RC-AB-10"]
    payload = {
        "title": "测试申请-改变 A 成立条件",
        "subject_id": ctx["subject_id"], "rubric_id": ctx["rubric_id"], "point_key": "ABX",
        "change_summary": "新细则提高证据链 A 的认定门槛，A 的成立条件发生变化。",
        "changed_conditions": ["A"],
        "weight_change": {"old": {"A": "3", "B": "3"}, "new": {"A": "2", "B": "4"}},
        "effective_scope": "仅 RC-AB-10",
        "scope_session_ids": [sid],
        "new_rule": {"criteria": "A 需额外印证方可成立；权重 A2 B4。", "max_score": "6",
                     "step": "1", "weights": {"A": "2", "B": "4"}},
        "mapping_spec": {
            "detail_keys": ["A", "B"], "formula": "weighted_flags",
            "weights": {"A": "2", "B": "4"}, "cap": "6", "step": "1",
            "no_new_judgment": True, "proof": PROOF,
        },
    }
    cid = client.post("/api/supervisor/changes", headers=ctx["sup"], json=payload).json()["id"]
    c_id = ctx["reviewer_ids"]["c"]
    assert client.post(f"/api/supervisor/changes/{cid}/trial/start", headers=ctx["sup"],
                       json={"reviewer_user_ids": [c_id]}).status_code == 200
    trials = client.get("/api/reviewer/trials", headers=ctx["reviewers"]["c"]).json()["trial_tasks"]
    tt = next(t for t in trials if t["change_id"] == cid)
    client.post(f"/api/reviewer/trials/{tt['trial_task_id']}/submit",
                headers=ctx["reviewers"]["c"],
                json={"score": "2", "findings": {"A": True, "B": False}, "comment": "试评意见内容。"})
    assert client.post(f"/api/supervisor/changes/{cid}/trial/close", headers=ctx["sup"],
                       json={"trial_summary": "试评完成"}).status_code == 200

    r = client.post(f"/api/supervisor/changes/{cid}/approve", headers=ctx["sup"],
                    json={"approval_note": "尝试批准映射", "mapping_approved": True})
    assert r.status_code == 400
    assert r.json()["code"] == "MAPPING_NOT_APPROVABLE"

    r = client.post(f"/api/supervisor/changes/{cid}/approve", headers=ctx["sup"],
                    json={"approval_note": "条件已变，全部改走重新评阅。",
                          "mapping_approved": False, "default_route": "RETRIAL"})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["plan_preview"]["mapping_global_valid"] is False
    assert "条件" in detail["plan_preview"]["mapping_global_reason"]
    for case in detail["cases"]:
        assert all(i["route"] == "RETRIAL" for i in case["items"])
