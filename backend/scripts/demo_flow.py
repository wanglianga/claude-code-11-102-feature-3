"""Drive the seeded demo end-to-end against a running API.

Usage:
    python scripts/demo_flow.py [--base http://127.0.0.1:8000]

Reproduces the brief's example:
  * point P1: 4 + 6  -> mean 5
  * point P2: 1 + 5  -> difference 4 -> third-party adjudication
  * half-step case: 4.5 + 6 -> exact mean 5.25; two such points -> 10.50 -> 11
It prints each step and is safe to re-run only against a fresh database.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

PASSWORD = "Passw0rd!"


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.tokens: dict[str, str] = {}
        self._current: str | None = None

    def login(self, username: str) -> None:
        body = self._call("POST", "/api/auth/login", {"username": username, "password": PASSWORD}, token=None)
        self.tokens[username] = body["access_token"]

    def _call(self, method: str, path: str, payload=None, token: str | None = "auto"):
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token == "auto":
            token = self._current
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            raise RuntimeError(f"{exc.code} {raw}") from exc

    def call(self, username: str, method: str, path: str, payload=None):
        self._current = self.tokens[username]
        try:
            return self._call(method, path, payload)
        finally:
            self._current = None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--keep-going", action="store_true")
    args = parser.parse_args()

    c = Client(args.base)
    for user in (
        "dispatch.li", "dispatch.zhao", "publisher.sun",
        "reviewer.a", "reviewer.b", "reviewer.c", "reviewer.d",
        "expert.wu", "expert.qian", "candidate.demo", "candidate.half",
    ):
        c.login(user)

    def say(step: str, data=None):
        print(f"\n== {step}")
        if data is not None:
            print(json.dumps(data, ensure_ascii=False, indent=2))

    scripts = c.call("dispatch.li", "GET", "/api/dispatcher/scripts")
    say("匿名答卷目录", [{"ref": s["script_ref"], "mode": s["mode"], "ready": s["ready"]} for s in scripts])

    # --- two-point demo ---------------------------------------------------
    script = next(s for s in scripts if s["script_ref"].endswith("S-2026-001"))
    sid = script["script_id"]
    if script["mode"] is not None:
        print("S-2026-001 已派发过，请在全新数据库上运行本脚本。")
        return 1
    detail = c.call("dispatch.li", "GET", f"/api/dispatcher/scripts/{sid}")
    say("两种派发方式的预计", detail["estimates"])

    c.call("dispatch.li", "POST", f"/api/dispatcher/scripts/{sid}/dispatch", {"mode": "SPLIT_POINTS"})
    detail = c.call("dispatch.li", "GET", f"/api/dispatcher/scripts/{sid}")
    tasks = detail["tasks"]
    say("拆点评阅任务", [{"id": t["task_id"], "point": t["point_key"], "slot": t["slot"]} for t in tasks])

    def task(point: str, slot: str) -> int:
        return next(t["task_id"] for t in tasks if t["point_key"] == point and t["slot"] == slot)

    for user, point, slot in (
        ("reviewer.a", "P1", "A"), ("reviewer.b", "P1", "B"),
        ("reviewer.c", "P2", "A"), ("reviewer.d", "P2", "B"),
    ):
        c.call(user, "POST", f"/api/reviewer/tasks/{task(point, slot)}/claim")

    c.call("reviewer.a", "POST", f"/api/reviewer/tasks/{task('P1','A')}/submit",
           {"items": [{"point_key": "P1", "score": 4, "comment": "论点一般"}]})
    c.call("reviewer.b", "POST", f"/api/reviewer/tasks/{task('P1','B')}/submit",
           {"items": [{"point_key": "P1", "score": 6, "comment": "结构清晰"}]})
    c.call("reviewer.c", "POST", f"/api/reviewer/tasks/{task('P2','A')}/submit",
           {"items": [{"point_key": "P2", "score": 1, "comment": "论据薄弱"}]})
    c.call("reviewer.d", "POST", f"/api/reviewer/tasks/{task('P2','B')}/submit",
           {"items": [{"point_key": "P2", "score": 5, "comment": "证据尚可"}]})

    detail = c.call("dispatch.li", "GET", f"/api/dispatcher/scripts/{sid}")
    say("评分点状态（P1 差值 2 → 均值；P2 差值 4 → 裁定）",
        [{"point": p["point_key"], "status": p["status"], "mean": p["mean_exact"]} for p in detail["state"]["points"]])

    disputes = c.call("dispatch.li", "GET", "/api/dispatcher/disputes")
    dispute = next(d for d in disputes if d["script_id"] == sid and d["point_key"] == "P2")
    adjudicators = c.call("dispatch.li", "GET", "/api/dispatcher/adjudicators")
    wu = next(a for a in adjudicators if a["display_name"].endswith("吴"))["user_id"]
    c.call("dispatch.li", "POST", f"/api/dispatcher/disputes/{dispute['dispute_id']}/assign",
           {"adjudicator_user_id": wu})
    say("裁定事项", c.call("expert.wu", "GET", f"/api/adjudicator/disputes/{dispute['dispute_id']}"))
    c.call("expert.wu", "POST", f"/api/adjudicator/disputes/{dispute['dispute_id']}/adjudicate",
           {"final_score": "3", "reason": "两份意见均未充分评价论证链条，结合原作答取较严分数"})

    preview = c.call("publisher.sun", "GET", f"/api/publisher/scripts/{sid}/preview")
    say("发布预览", preview)
    result = c.call("publisher.sun", "POST", f"/api/publisher/scripts/{sid}/publish",
                    {"explanation": "双评与裁定齐备，按发布精度取整发布。",
                     "expected_snapshot_hash": preview["snapshot_hash"]})
    say("发布结果", result)
    say("考生成绩", c.call("candidate.demo", "GET", "/api/candidate/results"))

    # --- half-step precision case ----------------------------------------
    script = next(s for s in scripts if s["script_ref"].endswith("S-2026-002"))
    sid2 = script["script_id"]
    if script["mode"] is not None:
        print("S-2026-002 已派发过，跳过半分案例。")
        return 0 if args.keep_going else 1
    c.call("dispatch.li", "POST", f"/api/dispatcher/scripts/{sid2}/dispatch", {"mode": "SPLIT_POINTS"})
    detail = c.call("dispatch.li", "GET", f"/api/dispatcher/scripts/{sid2}")
    tasks2 = detail["tasks"]

    def task2(point: str, slot: str) -> int:
        return next(t["task_id"] for t in tasks2 if t["point_key"] == point and t["slot"] == slot)

    pairs = [
        ("reviewer.a", "H1", "A", "4.5"), ("reviewer.b", "H1", "B", "6"),
        ("reviewer.c", "H2", "A", "4.5"), ("reviewer.d", "H2", "B", "6"),
    ]
    for user, point, slot, score in pairs:
        tid = task2(point, slot)
        c.call(user, "POST", f"/api/reviewer/tasks/{tid}/claim")
        c.call(user, "POST", f"/api/reviewer/tasks/{tid}/submit",
               {"items": [{"point_key": point, "score": score, "comment": f"{point} 评阅意见"}]})

    detail2 = c.call("dispatch.li", "GET", f"/api/dispatcher/scripts/{sid2}")
    say("半分案例：4.5 与 6 的精确均值",
        [{"point": p["point_key"], "mean": p["mean_exact"], "effective": p["effective_score"]} for p in detail2["state"]["points"]])
    preview2 = c.call("publisher.sun", "GET", f"/api/publisher/scripts/{sid2}/preview")
    say("精确总分 10.50 → 发布 11", preview2)
    c.call("publisher.sun", "POST", f"/api/publisher/scripts/{sid2}/publish",
           {"explanation": "两点精确均值均为 5.25，先累加为 10.50，再一次性四舍五入为 11。",
            "expected_snapshot_hash": preview2["snapshot_hash"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
