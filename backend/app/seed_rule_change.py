"""Idempotent demo fixture for the scoring-rule change feature.

Seeds one fictional six-point point ``ABX``:

* old rule: evidence-chain A成立 -> 3, conclusion B成立 -> 3 (cap 6);
* new rule: weights A=2, B=4 (cap still 6), judgment conditions unchanged.

It provides anonymous answers for all four A/B combinations plus:

* one opinion that only stored old total 3 (no A/B detail) -> not mappable;
* an old 3-vs-0 pair (A-only vs neither) that was adjudicated under the old
  rule (diff 3); after mapping it becomes 2-vs-0 (diff 2 -> mean 1);
* one late old-rule task (one opinion + one claimed-but-unsubmitted task).

A TRIAL_CLOSED change request with independent seeded trial opinions is also
provided so the supervisor console has a complete comparison on first open.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .constants import (
    DISPUTE_ADJUDICATED,
    MODE_SPLIT,
    SUBMISSION_VALID,
    TASK_CLAIMED,
    TASK_SUBMITTED,
    TRIAL_ROUND_CLOSED,
    TRIAL_TASK_SUBMITTED,
)
from .models import (
    DispatchPlan,
    Dispute,
    Person,
    ReviewerQualification,
    Rubric,
    RubricPoint,
    RuleChangeRequest,
    Script,
    Subject,
    Submission,
    SubmissionItem,
    Task,
    TaskCoverage,
    TrialOpinion,
    TrialRound,
    TrialTask,
    User,
)
from .security import hash_password
from .services.resolution import recompute_point

PASSWORD = "Passw0rd!"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)

OLD_CRITERIA = (
    "虚构综合评分点 ABX（满分 6，1 分步长）。按两个彼此独立的细目判定给分："
    "证据链 A 成立得 3 分；结论 B 成立得 3 分。两项可叠加，总分上限 6 分。"
    "评阅时必须分别记录 A、B 是否成立及理由。"
)
NEW_CRITERIA = (
    "虚构综合评分点 ABX（满分仍为 6，1 分步长）。判断条件不变，仅调整权重："
    "证据链 A 成立得 2 分；结论 B 成立得 4 分。两项可叠加，总分上限仍为 6 分。"
    "仍须分别记录 A、B 是否成立。"
)
MAPPING_PROOF = (
    "新细则只把 A/B 权重由 3/3 改为 2/4，未改变 A（证据链成立）与 B（结论成立）"
    "的判断条件，也没有引入第三个判断；旧意见已分别保存 A、B 判定，旧细目足以"
    "表达新分数，因此可用 2*A + 4*B（上限 6）直接换算，无需重新判断材料。"
)

# code -> (A, B, answer/excerpt narrative)
COMBOS = [
    ("RC-AB-11", 1, 1, "证据链完整且结论成立：三处物证相互印证，结论由证据必然推出。"),
    ("RC-AB-10", 1, 0, "证据链 A 成立：来源与链条完整；但结论 B 过度推断，不能成立。"),
    ("RC-AB-01", 0, 1, "证据链 A 有缺口不能认定；但答卷给出的独立结论 B 本身成立。"),
    ("RC-AB-00", 0, 0, "证据链断裂、关键环节无佐证；结论 B 也与材料不符，均不成立。"),
]


def _user(db: Session, username: str) -> User | None:
    return db.execute(select(User).where(User.username == username)).scalar_one_or_none()


def _ensure_supervisor(db: Session) -> User:
    user = _user(db, "supervisor.zhou")
    if user is not None:
        return user
    person = Person(full_name="周衡（评分主管）")
    db.add(person)
    db.flush()
    user = User(
        username="supervisor.zhou",
        display_name="评分主管 周衡",
        role="SUPERVISOR",
        person_id=person.id,
        password_hash=hash_password(PASSWORD),
        is_active=True,
        capabilities=["RULE_CHANGE_CREATE", "RULE_CHANGE_APPROVE"],
    )
    db.add(user)
    db.flush()
    return user


def _ensure_subject_rubric(db: Session):
    subject = db.execute(select(Subject).where(Subject.code == "SUB-AB6")).scalar_one_or_none()
    if subject is None:
        subject = Subject(code="SUB-AB6", name="综合评定·细则变更演练",
                          description="虚构 A/B 细目六分点，用于细则变更、对照试评与迁移验证")
        db.add(subject)
        db.flush()
    rubric = db.execute(select(Rubric).where(Rubric.code == "RB-AB6")).scalar_one_or_none()
    if rubric is None:
        rubric = Rubric(
            subject_id=subject.id, code="RB-AB6", name="A/B 细目六分点（旧权重 3+3）",
            diff_threshold=Decimal("2"), description="细则变更演练专用，上限 6、步长 1。",
        )
        db.add(rubric)
        db.flush()
        db.add(RubricPoint(
            rubric_id=rubric.id, point_key="ABX", title="证据链 A 与结论 B",
            criteria=OLD_CRITERIA, max_score=Decimal("6"), step=Decimal("1"),
            estimated_minutes=3, ordinal=1,
        ))
        db.flush()
    return subject, rubric


def _ensure_qualifications(db: Session, subject: Subject, sup: User) -> None:
    review_names = ["reviewer.a", "reviewer.b", "reviewer.c", "reviewer.d"]
    for name in review_names:
        u = _user(db, name)
        if u is None:
            continue
        exists = db.execute(select(ReviewerQualification).where(
            ReviewerQualification.user_id == u.id,
            ReviewerQualification.subject_id == subject.id,
            ReviewerQualification.point_key == "ABX",
            ReviewerQualification.capability == "REVIEW",
        )).scalar_one_or_none()
        if exists is None:
            db.add(ReviewerQualification(
                user_id=u.id, subject_id=subject.id, point_key="ABX",
                capability="REVIEW", created_by=sup.id,
            ))
    for name in ["expert.wu", "expert.qian"]:
        u = _user(db, name)
        if u is None:
            continue
        exists = db.execute(select(ReviewerQualification).where(
            ReviewerQualification.user_id == u.id,
            ReviewerQualification.subject_id == subject.id,
            ReviewerQualification.point_key == "ABX",
            ReviewerQualification.capability == "ADJUDICATE",
        )).scalar_one_or_none()
        if exists is None:
            db.add(ReviewerQualification(
                user_id=u.id, subject_id=subject.id, point_key="ABX",
                capability="ADJUDICATE", created_by=sup.id,
            ))


def _make_script(db: Session, *, code: str, subject: Subject, rubric: Rubric, narrative: str) -> Script:
    script = db.execute(select(Script).where(Script.script_code == code)).scalar_one_or_none()
    if script is not None:
        return script
    script = Script(
        script_code=code, subject_id=subject.id, rubric_id=rubric.id,
        answer_text=(
            f"【{code} 匿名作答】\n{narrative}\n"
            "（本卷为细则变更演练专用虚构作答，不含任何考生身份信息。）"
        ),
        answer_excerpts={"ABX": narrative},
        status="REVIEWING", score_revision=0,
    )
    db.add(script)
    db.flush()
    return script


def _plan_for(db: Session, script: Script, creator_id: int) -> DispatchPlan:
    plan = db.execute(select(DispatchPlan).where(DispatchPlan.script_id == script.id)).scalar_one_or_none()
    if plan is not None:
        return plan
    plan = DispatchPlan(
        script_id=script.id, mode=MODE_SPLIT, generation=1, status="ACTIVE",
        created_by=creator_id, estimate_snapshot={"mode": MODE_SPLIT, "task_count": 2},
    )
    db.add(plan)
    db.flush()
    return plan


def _submitted_opinion(
    db: Session, *, plan: DispatchPlan, script: Script, slot: str, task_no: int,
    reviewer: User, other_person_block: bool = True, score: int, findings, comment: str,
    minutes_offset: int = 0,
) -> tuple[Task, Submission]:
    now = utcnow() + timedelta(minutes=minutes_offset)
    task = Task(
        plan_id=plan.id, script_id=script.id, task_no=task_no, mode=MODE_SPLIT, slot=slot,
        point_key="ABX", covered_point_keys=["ABX"], status=TASK_SUBMITTED,
        reviewer_user_id=reviewer.id, assigned_by=reviewer.id, assigned_at=now,
        claimed_at=now, draft_saved_at=now, submitted_at=now, estimated_minutes=3,
    )
    db.add(task)
    db.flush()
    db.add(TaskCoverage(plan_id=plan.id, task_id=task.id, point_key="ABX",
                        person_id=reviewer.person_id))
    sub = Submission(
        task_id=task.id, script_id=script.id, reviewer_user_id=reviewer.id,
        reviewer_person_id=reviewer.person_id, status=SUBMISSION_VALID, submitted_at=now,
    )
    db.add(sub)
    db.flush()
    db.add(SubmissionItem(
        submission_id=sub.id, point_key="ABX", score=Decimal(str(score)),
        comment=comment, item_status="VALID", findings=findings,
    ))
    db.flush()
    return task, sub


def _claimed_open_task(db: Session, *, plan: DispatchPlan, script: Script, reviewer: User) -> Task:
    now = utcnow()
    task = Task(
        plan_id=plan.id, script_id=script.id, task_no=2, mode=MODE_SPLIT, slot="B",
        point_key="ABX", covered_point_keys=["ABX"], status=TASK_CLAIMED,
        reviewer_user_id=reviewer.id, assigned_by=reviewer.id, assigned_at=now, claimed_at=now,
        estimated_minutes=3,
    )
    db.add(task)
    db.flush()
    db.add(TaskCoverage(plan_id=plan.id, task_id=task.id, point_key="ABX",
                        person_id=reviewer.person_id))
    db.flush()
    return task


def seed_rule_change_demo(db: Session) -> dict:
    existing_change = db.execute(
        select(RuleChangeRequest).where(RuleChangeRequest.code == "RC-AB-W2")
    ).scalar_one_or_none()
    if existing_change is not None:
        return {"seeded": False, "reason": "already-present"}

    sup = _ensure_supervisor(db)
    subject, rubric = _ensure_subject_rubric(db)
    _ensure_qualifications(db, subject, sup)
    a = _user(db, "reviewer.a")
    b = _user(db, "reviewer.b")
    c = _user(db, "reviewer.c")
    d = _user(db, "reviewer.d")
    wu = _user(db, "expert.wu")
    creator = _user(db, "dispatch.li") or sup
    if None in (a, b, c, d):
        # Base staff seed must have run first; nothing we can wire otherwise.
        db.commit()
        return {"seeded": False, "reason": "staff-missing"}

    combo_scripts: dict[str, Script] = {}
    for idx, (code, av, bv, narrative) in enumerate(COMBOS, start=1):
        script = _make_script(db, code=code, subject=subject, rubric=rubric, narrative=narrative)
        combo_scripts[code] = script
        if db.execute(select(Task).where(Task.script_id == script.id)).first() is not None:
            continue
        plan = _plan_for(db, script, creator.id)
        old_score = 3 * av + 3 * bv
        findings = {"A": bool(av), "B": bool(bv)}
        _submitted_opinion(
            db, plan=plan, script=script, slot="A", task_no=1, reviewer=a, score=old_score,
            findings=findings, minutes_offset=idx,
            comment=f"旧细则独立意见（甲）：A={'成立' if av else '不成立'}，"
                    f"B={'成立' if bv else '不成立'}，按 3/3 权重给 {old_score} 分。{narrative}",
        )
        _submitted_opinion(
            db, plan=plan, script=script, slot="B", task_no=2, reviewer=b, score=old_score,
            findings=dict(findings), minutes_offset=idx + 20,
            comment=f"旧细则独立意见（乙）：A={'成立' if av else '不成立'}，"
                    f"B={'成立' if bv else '不成立'}，判定一致，给 {old_score} 分。",
        )
        recompute_point(db, script, "ABX")

    # --- total-only opinion (no A/B detail) --------------------------------
    t3 = _make_script(
        db, code="RC-AB-T3", subject=subject, rubric=rubric,
        narrative="证据链 A 成立但结论 B 不成立的作答；其中一份旧意见只誊了总分，未留 A/B 细目。",
    )
    if db.execute(select(Task).where(Task.script_id == t3.id)).first() is None:
        plan = _plan_for(db, t3, creator.id)
        _submitted_opinion(
            db, plan=plan, script=t3, slot="A", task_no=1, reviewer=a, score=3,
            findings={"A": True, "B": False}, minutes_offset=40,
            comment="旧细则意见（甲）：证据链 A 成立给 3，结论 B 不成立给 0，合计 3。",
        )
        _submitted_opinion(
            db, plan=plan, script=t3, slot="B", task_no=2, reviewer=b, score=3,
            findings=None, minutes_offset=60,
            comment="旧细则意见（乙）：综合给 3 分。（原始记录只保存了总分，未分别记录 A/B 判定）",
        )
        recompute_point(db, t3, "ABX")

    # --- old-rule adjudicated 3 vs 0 pair ----------------------------------
    dsp = _make_script(
        db, code="RC-AB-DSP", subject=subject, rubric=rubric,
        narrative="仅证据链 A 勉强成立、结论 B 不成立；另一位评阅人认为 A、B 均不成立，差值触发裁定。",
    )
    if db.execute(select(Task).where(Task.script_id == dsp.id)).first() is None:
        plan = _plan_for(db, dsp, creator.id)
        _ta, sub_a = _submitted_opinion(
            db, plan=plan, script=dsp, slot="A", task_no=1, reviewer=a, score=3,
            findings={"A": True, "B": False}, minutes_offset=5,
            comment="旧细则意见（甲）：仅 A 成立，给 3 分。",
        )
        _tb, sub_b = _submitted_opinion(
            db, plan=plan, script=dsp, slot="B", task_no=2, reviewer=b, score=0,
            findings={"A": False, "B": False}, minutes_offset=25,
            comment="旧细则意见（乙）：A、B 均不成立，给 0 分。",
        )
        now = utcnow()
        db.add(Dispute(
            script_id=dsp.id, point_key="ABX",
            submission_a_id=sub_a.id, submission_b_id=sub_b.id,
            score_a=Decimal("3"), score_b=Decimal("0"), diff=Decimal("3"),
            status=DISPUTE_ADJUDICATED,
            adjudicator_user_id=wu.id if wu else None,
            adjudicator_person_id=wu.person_id if wu else None,
            assigned_by=creator.id, assigned_at=now,
            final_score=Decimal("3"),
            reason="旧细则裁定：证据链 A 成立，按旧权重 3 分；维持 3 分。（该裁定仅属旧细则）",
            adjudicated_at=now, created_at=now,
        ))
        db.flush()
        recompute_point(db, dsp, "ABX")

    # --- late old-rule task scenario ---------------------------------------
    late = _make_script(
        db, code="RC-AB-LATE", subject=subject, rubric=rubric,
        narrative="批准细则变更后来自旧任务的迟到提交演练场：一份意见已交，另一份旧任务尚在评阅人乙手中。",
    )
    if db.execute(select(Task).where(Task.script_id == late.id)).first() is None:
        plan = _plan_for(db, late, creator.id)
        _submitted_opinion(
            db, plan=plan, script=late, slot="A", task_no=1, reviewer=a, score=3,
            findings={"A": True, "B": False}, minutes_offset=10,
            comment="旧细则意见（甲）：仅 A 成立，3 分。",
        )
        _claimed_open_task(db, plan=plan, script=late, reviewer=b)
        recompute_point(db, late, "ABX")

    # --- change request + independent trial -------------------------------
    scope_codes = ["RC-AB-11", "RC-AB-10", "RC-AB-01", "RC-AB-00", "RC-AB-T3", "RC-AB-DSP"]
    scope_ids = [combo_scripts.get(code) or db.execute(
        select(Script).where(Script.script_code == code)
    ).scalar_one() for code in scope_codes]
    scope_ids = [s.id for s in scope_ids]

    change = RuleChangeRequest(
        code="RC-AB-W2",
        title="ABX 权重调整：A 3→2、B 3→4（上限仍 6，判断条件不变）",
        subject_id=subject.id, rubric_id=rubric.id, point_key="ABX",
        status="TRIAL_CLOSED",
        change_summary=(
            "评分主管在复核中发现 ABX 的区分度更多来自结论 B，申请仅调整权重："
            "证据链 A 由 3 分改为 2 分，结论 B 由 3 分改为 4 分；总上限仍为 6 分，"
            "不改变 A/B 的成立条件，也不新增判断。先做 A/B 四组合对照试评确认影响，"
            "再把明确适用的场次迁移到新细则，禁止直接改规则导致总分自行跳变。"
        ),
        changed_conditions=[],
        weight_change={"old": {"A": "3", "B": "3"}, "new": {"A": "2", "B": "4"}},
        effective_scope=(
            "首批适用场次：RC-AB-11、RC-AB-10、RC-AB-01、RC-AB-00、RC-AB-T3、RC-AB-DSP "
            "六份材料完整的匿名卷。RC-AB-LATE 作为批准后追加场次/迟到提交核对场。"
        ),
        scope_session_ids=scope_ids,
        old_rule={"criteria": OLD_CRITERIA, "max_score": "6", "step": "1",
                  "weights": {"A": "3", "B": "3"}},
        new_rule={"criteria": NEW_CRITERIA, "max_score": "6", "step": "1",
                  "weights": {"A": "2", "B": "4"}},
        mapping_spec={
            "detail_keys": ["A", "B"], "formula": "weighted_flags",
            "weights": {"A": "2", "B": "4"}, "cap": "6", "step": "1",
            "no_new_judgment": True, "proof": MAPPING_PROOF,
        },
        mapping_approved=False,
        trial_summary=(
            "已用新细则对同一批六份作答完成独立对照试评：四组合新分分别为 6/2/4/0；"
            "T3 可映射侧为 2，缺细目侧无法映射；DSP 试评出现 2 与 0（差 2，未过阈值）。"
            "试评意见独立保存，未计入正式双评，试评人也未因此获得裁定资格。"
        ),
        created_by=sup.id,
    )
    db.add(change)
    db.flush()

    now = utcnow()
    rnd = TrialRound(
        change_id=change.id, round_no=1, status=TRIAL_ROUND_CLOSED,
        opened_by=sup.id, created_at=now - timedelta(days=1), closed_at=now,
    )
    db.add(rnd)
    db.flush()

    trial_reviewers = [u for u in (c, d) if u is not None]
    # Trial findings per script.
    trial_findings: dict[str, tuple[dict, dict]] = {
        "RC-AB-11": ({"A": True, "B": True}, {"A": True, "B": True}),
        "RC-AB-10": ({"A": True, "B": False}, {"A": True, "B": False}),
        "RC-AB-01": ({"A": False, "B": True}, {"A": False, "B": True}),
        "RC-AB-00": ({"A": False, "B": False}, {"A": False, "B": False}),
        "RC-AB-T3": ({"A": True, "B": False}, {"A": True, "B": False}),
        # Independent trial disagreement reproduces the check under new weights.
        "RC-AB-DSP": ({"A": True, "B": False}, {"A": False, "B": False}),
    }
    for code in scope_codes:
        script = db.execute(select(Script).where(Script.script_code == code)).scalar_one()
        pair = trial_findings[code]
        for idx, reviewer in enumerate(trial_reviewers):
            f = pair[idx]
            score = 2 * (1 if f["A"] else 0) + 4 * (1 if f["B"] else 0)
            tt = TrialTask(
                change_id=change.id, round_id=rnd.id, script_id=script.id, point_key="ABX",
                reviewer_user_id=reviewer.id, status=TRIAL_TASK_SUBMITTED,
                created_at=now - timedelta(days=1), submitted_at=now - timedelta(hours=2),
            )
            db.add(tt)
            db.flush()
            db.add(TrialOpinion(
                trial_task_id=tt.id, change_id=change.id, round_id=rnd.id,
                script_id=script.id, reviewer_user_id=reviewer.id,
                score=Decimal(str(score)), findings=f,
                comment=f"新细则试评独立意见：A={'成立' if f['A'] else '不成立'}、"
                        f"B={'成立' if f['B'] else '不成立'}，按 2/4 权重给 {score} 分。"
                        "（仅为对照试评，不计入正式双评）",
                created_at=now - timedelta(hours=2),
            ))

    db.commit()
    return {"seeded": True, "change_code": change.code, "scope": scope_ids}
