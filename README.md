# 盲评协作平台

考试中心的盲评协作平台：派发员、评阅人、裁定专家、发布复核员与考生各司其职。
核心约束是**每份答卷的评分点相互独立双评**，**提交前双方互不可见**，**分歧交未参与该点评阅的第三人裁定**，
**发布前必须双评齐备且裁定结案**，**发布分只做一次十进制四舍五入**。

技术栈：React 19 + TypeScript + Vite（前端）、FastAPI + SQLAlchemy 2 + PostgreSQL 18 + PyJWT（后端）。

---

## 一键启动（Docker Compose）

```bash
docker compose up --build
```

> 交付内容包含可一键启动的 `docker-compose.yml` 与前后端 Dockerfile（PostgreSQL + FastAPI + nginx）。
> **本开发环境未安装 Docker，因此 compose 未在此环境实际执行**；下方“本地开发”路径、后端 API、
> 前端构建与全部自动化测试均已实际执行验证。

- 前端：<http://localhost:8080>
- 后端 API：<http://localhost:8000/api/health>
- 接口文档（FastAPI 自动 OpenAPI 3.0.3 + Swagger UI）：<http://localhost:8000/docs>、<http://localhost:8000/openapi.json>
  仓库内另有一份静态导出：`docs/openapi.json`（48 个路径，OpenAPI 3.0.3）。
  本地后端直接提供 Swagger UI；容器模式下 nginx 已把 `/docs`、`/openapi.json` 反代到后端。

首次启动后端会自动建 schema/表并写入演示数据（匿名卷、评分细则、账号、资格与身份映射）。
`docker compose down -v` 可清空数据卷重新开始。

## 本地开发（不使用 Docker）

容器内已预装 Python 3.12、Node 22、PostgreSQL 18。

```bash
# 1. 数据库（容器内已自带，库/用户/密码均为 ccdev）
#    默认连接串：postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/blind_review
psql -h 127.0.0.1 -U ccdev -d ccdev -c 'create database blind_review'   # 如不存在

# 2. 后端
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # 可按需修改 JWT_SECRET / DATABASE_URL
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. 前端（另开一个终端）
cd frontend
npm install
npm run dev                 # http://127.0.0.1:5173，/api 已代理到 8000
```

前端生产构建：`npm run build`（产物在 `frontend/dist`）。

## 演示账号

口令统一为 `Passw0rd!`（仅用于隔离开发/演示环境，**不是**生产配置）。
登录页列出全部账号，点击即可直接登录；也可在 `GET /api/meta/accounts` 查看。

| 角色 | 账号 | 说明 |
| --- | --- | --- |
| 派发员 | `dispatch.li` | 主派发员 |
| 派发员 | `dispatch.zhao` | 第二个派发员，用于“争用最后一位裁定专家”演示 |
| 评阅人 | `reviewer.a` / `reviewer.b` / `reviewer.c` / `reviewer.d` | 四位评阅人，样例两点评分点均有资格 |
| 评阅人 | `reviewer.alias` | **与 `reviewer.a` 属于同一人员**的第二个账号（用于“同一人不能双账号同点评阅”演示） |
| 裁定专家 | `expert.wu` / `expert.qian` | 均有两点评分点裁定资格 |
| 发布复核员 | `publisher.sun` | 未齐清单 / 发布预览 / 批准发布 |
| 评分主管 | `supervisor.zhou` | **细则变更申请、对照试评、批准投用、受影响评分迁移** |
| 考生 | `candidate.demo`（C-2026-0001） | 对应匿名卷 S-2026-001 |
| 考生 | `candidate.half`（C-2026-0002） | 对应匿名卷 S-2026-002（半分步长案例） |
| 考生 | `candidate.edge`（C-2026-0003） | 对应匿名卷 S-2026-003（边缘总分案例） |
| 考生 | `candidate.three`（C-2026-0004） | 对应匿名卷 S-2026-004 |

演示数据：

- `S-2026-001`：两点细则（P1 论点与结构 / P2 证据与表达，均满分 10、步长 1、预计 6/2 分钟）
- `S-2026-002`、`S-2026-003`：两点细则（H1/H2，满分 10、**步长 0.5**）
- `S-2026-004`：两点细则（P1/P2，步长 1）
- 同一科目下 `RB-ESSAY-2P`（步长 1）与 `RB-ESSAY-HALF`（步长 0.5）两份细则，分数上限与步长均来自细则，不写死。
- **细则变更演练科目 `SUB-AB6` / 细则 `RB-AB6` / 评分点 `ABX`（满分 6）**：
  - 旧规则：证据链 **A 成立得 3**、结论 **B 成立得 3**；新规则仅改权重为 **A=2、B=4**，上限仍 6，判断条件不变。
  - `RC-AB-11 / RC-AB-10 / RC-AB-01 / RC-AB-00`：A/B 四种组合匿名作答，各带两份保留 A/B 判定的旧独立意见（旧分 6/3/3/0 → 新分 6/**2**/**4**/0）。
  - `RC-AB-T3`：一份 A-only 3 分且有 A/B 细目（可映射为 2），另一份**只存旧总分 3、缺 A/B 细目（不能反推，必须重评/补证）**。
  - `RC-AB-DSP`：旧意见 3（仅 A）与 0（均不成立），旧差值 3 已按旧细则裁定为 3；映射后 2 与 0、差值 2 ≤ 阈值 → 按平台规则取**均值 1**，旧裁定保留为 `SUPERSEDED` 存档但不再是新细则结果。
  - `RC-AB-LATE`：一份已交旧意见 + 一个评阅人乙已领取未提交的旧任务，用于“批准后旧任务迟到提交被冻结”。
  - 已播种一份 `RC-AB-W2` 变更申请，状态 `TRIAL_CLOSED`，含一轮独立试评意见（评阅人丙/丁），主管登录即可看到对照与两路迁移计划。

---

## 验证方式

### 自动化测试（44 项，已实际执行：44 passed）

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/blind_review_test \
  .venv/bin/python -m pytest tests/ -q
# => 44 passed
```

> 最近一次完整执行：基线 34 项 + 细则变更新增 10 项，结果 `44 passed`（约 4–5 分钟，每个用例重建并播种库）。
> 前端 `cd frontend && npm install && npm run build`（`tsc -b` 严格模式 + vite）也已实际执行通过。

覆盖内容：

| 文件 | 验证点 |
| --- | --- |
| `tests/test_scoring.py` | 4.5+6 精确均值 5.25（不先取整）；10.50→11、10.25→10、10.75→11；显式验证非银行家舍入（10.5→11）；步长/上限校验；裁定必须在范围内 |
| `tests/test_workflow.py` | 两点样例全过程（P1 4/6→5；P2 1/5→裁定→3→发布 8）；双评提交前互相不可见；同人双账号同点被拒；重复提交被拒；步长与越界评分点被拒；暂存→提交；资格撤销阻断提交；**任务取消后旧提交作废**；资格撤销使已提交评分作废；两位派发员争用最后一位专家（一人 409、专家释放后可再分配）；裁定资格撤销释放进行中的裁定；**发布后新分歧使已发布结果失效**；整卷任务必须覆盖全部评分点 |
| `tests/test_allocation.py` | 整卷 2 任务/8 分钟 vs 拆点 4 任务/6 分钟的预计；重复账号不放大合格人数（按人员计数）；跨卷“最后一位专家”被两位派发员争用（其一 409，专家释放后可再分配）；整卷与拆点在同一组分数下得到相同评分结果（P1 均值、P2 分歧） |
| `tests/test_privacy.py` | 派发/评阅接口不含考生身份；考生访问员工接口 403；拆点任务只见本点作答与细则；发布快照被篡改/过期时拒绝发布；缺评不按 0 补足；裁定人不得为该点评阅人；发布后原始评阅意见仍保留 |
| `tests/test_rule_change.py`（10 项） | A/B 四组合映射 6/2/4/0；缺 A/B 细目的旧总分 3 不可反推；试评提交/退回且独立于正式双评、不授予裁定资格；批准映射并切换后 DSP 旧裁定 3/0 → 2/0 → **均值 1**、旧裁定存档为 `SUPERSEDED`；T3 一侧映射+一侧重评在补齐前仅 `ONE_SUBMISSION`，补齐后成双评；发布预览/发布携带变更说明与分差；批准后撤销原意见阻断映射、改重评后完成；批准后追加场次并**冻结旧任务迟到提交（409 `RULE_OLD_VERSION_FROZEN`）**、未开始场次可移出范围；改变 A 成立条件使映射批准被拒（`MAPPING_NOT_APPROVABLE`）只能重评；多点细则只迁移 P1 时 **P2 旧意见与结论不重开**，P1 重评补齐后整卷重新齐备 |

### 端到端演示脚本（已实际跑通）

需一个干净库上运行（脚本会派发 S-2026-001 与 S-2026-002）：

```bash
# 重置演示库（按需）
psql -h 127.0.0.1 -U ccdev -d ccdev -c 'drop database if exists blind_review' -c 'create database blind_review'
cd backend && .venv/bin/uvicorn app.main:app --port 8000 &
.venv/bin/python scripts/demo_flow.py --base http://127.0.0.1:8000
```

实际输出要点：

- `S-2026-001`：P1 = (4+6)/2 = **5.0000**（差值 2 ≤ 阈值 2，取均值）；P2 = 1 与 5（差值 4 > 2）→ 分歧 → 指派专家 → 裁定 3；精确总分 **8.0000** → 发布 **8**。
- `S-2026-002`：H1、H2 均为 (4.5+6)/2 = **5.2500**；精确总分 **10.5000** → 发布 **11**。

### 手工验证清单（界面，需在浏览器中操作）

1. **派发（整卷 vs 拆点）**：`dispatch.li` → 派发工作台 → 选中 S-2026-001。整卷双评显示 2 个任务 / 8 分钟；拆点评阅显示 4 个任务 / 6 分钟。选择其一后保存方案。
2. **评阅与盲评边界**：以 `reviewer.a`、`reviewer.b` 领取同一评分点的两个槽位，分别提交后再各自刷新——双评齐备前看不到对方分数/意见，齐备后方可看到一条匿名意见；拆点任务只显示本点作答片段。
3. **同一人双账号**：以 `reviewer.a` 领一个 P1 槽后，用 `reviewer.alias` 领另一个 P1 槽 → 页面报“同一人”冲突。
4. **暂存/提交/取消**：评阅页可暂存草稿（状态“暂存中”），提交后状态“已提交”且不能重复提交；派发页可对任务“取消 / 取消并重建”，取消已提交任务会提示旧提交作废。
5. **裁定**：`dispatch.li` → 分歧裁定分配 → 指派 `expert.wu`；以 `expert.wu` 打开裁定事项，看到作答原文 + 两份匿名意见 + 该点范围 0–10，提交超范围分会被拒，须填写理由。
6. **发布**：`publisher.sun` → 未齐清单显示缺双评/未结裁定的匿名卷；已齐备的卷可“发布预览”，界面列出每点来源（均值/裁定）、精确得分、精确总分与一次性四舍五入说明；批准后填入解释。
7. **发布后新分歧**：发布后对已发布卷的某点做“取消并重建”并重新提交不同分数 → 该点回到“分歧待分配”，原发布记录变为“已失效”，再次发布被拒直到重新裁定。
8. **争用最后专家**：两个派发员同时把同一专家指派给两个不同分歧，后提交者收到 409（专家正忙），前一项裁定后可再分配。
9. **资格撤销**：资格管理页选择“评阅资格”撤销 `reviewer.a` 的 P1 资格 → 其相关任务被取消、未提交草稿无法提交；若该点已提交则退回“仅一份有效评分”。选择“裁定资格”撤销 `expert.wu` 的 P2 资格 → 其进行中的该点裁定事项回到“待分配”，可由 `expert.qian` 接手；被撤销者再被指派将被拒。
10. **考生查询**：`candidate.demo` → 我的成绩只显示本人已批准分数与解释；`candidate.half` 看不到他人成绩。
11. **细则变更 / 试评 / 迁移（本题主流程）**：用 `supervisor.zhou` 登录进入“细则变更与迁移”，打开 `RC-AB-W2`：
    - 在“迁移计划”对照查看 A/B 四组合的旧分与映射新分（仅 A：3→2；仅 B：3→4），以及 `RC-AB-T3` 中“缺 A/B 细目、只有旧总分 3”的意见被标红“不可映射”及原因；每张表同时给出“全部重评需要多少个新评任务/等待新双评与分歧”。
    - 在“对照试评记录”查看独立试评意见；可新建申请 → 开放试评（选 `reviewer.c/d`）→ 用评阅人账号在“细则对照试评”页提交 → 主管**退回试评**（意见仍保留）或完成试评。试评不出现在正式任务/双评中，试评人也不会进入裁定资格名单。
    - “完成试评”后勾选映射证明、选择总策略（推荐 AUTO）→ **批准投用**。批准后旧规则未提交任务即被冻结。
    - 对每个场次点“执行本点切换”：四组合直接 DONE；`RC-AB-DSP` 显示新均值 **1**、分差 −2，旧裁定在库中保留为已取代；`RC-AB-T3` 变为“仅一份有效评分”，按提示用 `reviewer.c` 在“我的评阅任务”领取并提交重评任务后才回到双评均值 2。
    - 在“批准后的适用场次”把 `RC-AB-LATE` **追加**进范围：用 `reviewer.b` 对其旧的已领取任务提交会收到 409 `RULE_OLD_VERSION_FROZEN`（迟到提交被拒）；未开始切换的 `RC-AB-00` 可被移出范围。
    - 迁移中若原意见被撤销（资格管理撤销 `reviewer.a` 的 `ABX` 资格），对应映射项标 `BLOCKED_WITHDRAWN`，主管看板出现红色待办，把该意见改为“重评”后才能切换。
    - 切到 `publisher.sun` 打开发布预览，可见“细则变更与成绩差异说明”，可一键填入发布解释后发布（DSP 新发布分为 1）。

> 说明：本环境无可用浏览器（缺少 Chromium 依赖的系统库），界面清单为待人工执行的步骤；
> 上述后端行为已由 44 项自动化测试与 `scripts/demo_flow.py` 实际跑通覆盖，前端已通过 `tsc -b` 严格类型检查与生产构建。

---

## 设计说明（派发与提交边界）

### 两种派发方式的边界

- **整卷双评（WHOLE_SCRIPT）**：一份卷只建 2 个任务（甲/乙槽），各覆盖全部评分点；同一份卷同一时间只有两名评阅人。预计耗时 = 各点预计时间之和（样例 6+2=8 分钟）。任务数量少、上下文连续；提交时必须覆盖全部评分点，任一缺失即 `MISSING_POINTS`。
- **拆点评阅（SPLIT_POINTS）**：每点建 2 个任务（甲/乙槽），可指派更多合格人员并行；样例两点 → 4 个任务，预计 6 分钟出齐。每个任务**材料范围严格限定在本点**：只返回本点作答片段与该点评分细则，提交其他评分点直接 `POINT_OUT_OF_SCOPE`；单点任务缺分即 `MISSING_POINTS`。任务组合变多，但每点的“两个独立评分”规则与整卷模式完全一致，裁定规则也不变。

不完整结果处理：任务带 `status`（待领取 `OPEN` / 已领取 `CLAIMED` / 暂存 `DRAFT` / 已提交 `SUBMITTED` / 已取消 `CANCELLED`），取消任务会作废其已存提交（`SUBMISSION_VOIDED`）；点状态、未齐清单、发布校验都基于**当前有效任务的有效提交**，而不是历史上是否存在过提交。

### 评分与裁定

- 每个评分点独立校验：分值 ≥ 0、≤ 细则 `max_score`、必须是 `step` 的整数倍、最多两位小数。
- 两个有效独立评分：`|a-b| ≤ diff_threshold` → 取精确均值 `(a+b)/2`；`> diff_threshold` → 生成分歧，指派一位**未参与该点评阅**、具该点 `ADJUDICATE` 资格的专家裁定。裁定分必须在 `0..max_score` 内并填写理由（≥5 字符）。
- 同一时刻每位专家只承担一项进行中的裁定（不同卷的争用同样拒绝）。
- 有效评分数 < 2 时点状态为“仅一份有效评分/等待双评”，绝不按 0 补足。

### 发布精度

- 各点有效分以 `Decimal` 精确保存，双评均值保存精确值（4 位小数，如 `5.2500`）。
- 发布时先**累加各点精确得分**得到 `exact_total`，再对**非负总分**做**一次**十进制四舍五入：小数部分 `<0.5` 舍、`≥0.5` 进 1（非银行家舍入，非逐点取整）。
- 发布记录同时保存精确总分与发布整数分，供复核；考生的原始评阅意见与各点分数不被总分覆盖。
- 发布接口要求先读取预览，并携带 `expected_snapshot_hash`；若复核期间评分快照发生变化或预览未确认，则拒绝并提示刷新。发布后若该卷评分材料发生变化（如新分歧），已发布记录标记“已失效”，须重新裁定后重新发布。

### 身份隔离

- 考生身份存于 `identity` schema（`persons/users/candidates/candidate_identity_map`），答题与评分材料存于 `review` schema。
- 派发员与评阅人接口从不联查身份映射表，输出只含“匿名卷 + 卷号”。
- 考生查询只返回本人已批准成绩与已批准解释，不返回评分点、评阅意见、他人信息。
- 判重按**人员**（`person_id`）而非账号执行，`reviewer.alias` 与 `reviewer.a` 共享人员，无法完成同点评阅。

### 细则变更治理：申请 → 对照试评 → 批准 → 迁移

为避免“直接改一条规则、所有总分自行跳变”，细则变更被建模为独立的受治理流程（`services/rule_change.py`、`routers/supervisor.py`，角色 `SUPERVISOR`）：

1. **变更申请 `rule_change_requests`**：注明科目、细则、评分点、适用场次（匿名卷 id 列表）、改变的判断条件 `changed_conditions` 或权重 `weight_change`、生效范围，以及可执行的新旧规则定义与细目映射说明。
2. **对照试评 `trial_rounds/trial_tasks/trial_opinions`**：试评任务与意见保存在独立表，**不写 `tasks/submissions`**，因此永不进入 `valid_submissions`、不计双评、不产生裁定；可多轮“开放 → 退回（意见保留）→ 重开 / 完成”。试评也不写入 `ADJUDICATE` 资格，不授予正式裁定权。
3. **批准边界**：只有 `TRIAL_CLOSED` 的申请可批准；批准时落 `migration_cases/migration_items` 计划与旧规则快照。映射只有在 ① 显式批准、② 声明并证明“新规则不新增判断、旧细目充分”、③ 新规则**未改变**所依赖细目的成立条件时才可用；改变条件（如提高 A 的认定门槛）会使原映射全局失效，只能重评。任何“选择映射但实际不可映射”的意见都会在批准时被 400 拒绝。
4. **两路迁移（逐份旧独立意见选择，绝不先平均再换算）**：
   - **细目映射 `MAPPING`**：仅用旧 `SubmissionItem.findings`（如 `{A:true,B:false}`）按获准公式 `2*A+4*B` 计算新分；**缺细目时不能用旧总分反推**。映射生成带来源 `provenance` 的 `MIGRATION` 正式任务/提交，旧细目置 `SUPERSEDED` 留存。
   - **重新评阅 `RETRIAL`**：为该侧新建 `SPLIT_POINTS` 正式任务（带 `rule_change_id`，评阅页展示新细则），由未覆盖过该点的独立评阅人领取，重新走双评与分歧。
5. **原子切换，杜绝半侧双评**：执行某卷某点切换时，在同一事务内把该点**全部旧细目置 `SUPERSEDED`**，并为映射侧生成正式新意见、为重评侧开新任务。切换后该点的有效意见只可能全部来自“新细则组合”：两侧映射→立即重算；含重评→有效数 <2，显示 `ONE_SUBMISSION/INCOMPLETE`，**不会**出现一条旧分 + 一条新分的伪双评。未变更评分点的细目完全不动，故不重开。
6. **冻结与迟到提交**：批准后，范围内旧规则的未提交任务在提交时被 `assert_task_not_frozen` 以 `RULE_OLD_VERSION_FROZEN` 拒绝；带 `rule_change_id` 的重评任务按新细则正常提交。
7. **撤销并发**：批准后、切换前若原意见被撤销（资格撤销/任务取消导致 `Submission` 失效），映射项置 `BLOCKED_WITHDRAWN` 并阻断切换，主管须将其改走重评。
8. **分歧与裁定不沿用**：每点迁移后调用同一个 `recompute_point` 重新判断差值；新意见 id/分数对与旧分歧不同，旧 `ADJUDICATED` 分歧被置 `SUPERSEDED` 但保留 `final_score/reason` 作为旧细则事实。例：旧 3/0 差 3 已裁定 3 → 映射 2/0 差 2（≤ 阈值 2）→ 精确均值 **1**，旧裁定不再是新细则正式结果。
9. **整卷组合与发布说明**：`publication_payload` 附带 `rule_change_notes`、旧整卷总分→当前精确总分的分差与建议发布说明，并纳入快照哈希；迁移引起的分数变化会使旧发布快照按既有机制失效，发布复核员须用同一批准组合的新快照重新发布。主管看板 `/api/supervisor/board` 汇总阻断项、等待重评/新分歧、待重新发布等待办。

## 目录结构

```
backend/
  app/
    main.py            FastAPI 应用、异常处理、健康检查
    config.py db.py security.py schemas.py errors.py constants.py
    models.py          identity / review 两个 schema 的 ORM 模型（含 rule_change/trial/migration 表）
    scoring.py         Decimal 精确算分、步长/上限校验、一次性四舍五入
    seed.py            演示数据（匿名卷、细则、账号、资格、身份映射）
    seed_rule_change.py A/B 六分点、四组合、缺细目/旧裁定/迟到任务与试评演示数据
    services/          dispatch 派发 · review 评阅 · resolution 点状态推导
                       adjudication 裁定 · publication 发布 · qualification 资格
                       rule_change 细则变更/试评/映射/迁移切换/冻结/主管看板
    routers/           auth · dispatcher · reviewer · adjudicator · publisher · candidate
                       supervisor（细则变更与迁移，SUPERVISOR 角色）
  tests/               test_scoring · test_workflow · test_allocation · test_privacy
                       test_rule_change（10 项细则变更/迁移用例）
  scripts/demo_flow.py 端到端演示脚本
frontend/
  src/                 角色页面：派发/资格/分歧分配、评阅/评分、细则对照试评、裁定、
                       发布、考生成绩、评分主管“细则变更与迁移”控制台（RuleChanges.tsx）
docker-compose.yml     一键启动（PostgreSQL + 后端 + 前端 nginx）
```

## 重置演示数据

- Docker：`docker compose down -v && docker compose up --build`
- 本地：删除 `blind_review` 数据库后重启后端即可重新建表并种子化：

```bash
psql -h 127.0.0.1 -U ccdev -d ccdev -c 'drop database if exists blind_review' -c 'create database blind_review'
```

> 发布复核页展示的“精确总分 → 发布分”说明由后端 `rounding_note` 给出，例如
> `精确总分 10.50：小数部分 0.50 ≥ 0.5，进 1 → 11`，避免界面自行做第二次舍入。
