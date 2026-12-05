# Universal Agent Arena V1.5→V3.0 全周期执行进度

- 起始日期：2026-12-03
- 开发基线（origin/main）：`2a441d38d054b4cfac9c5445514cae7ab7e48e9b`
- 工作区：`/Volumes/ORICO/Projects/universal-agent-arena-v3-program`（独立 worktree）
- 分支：`feat/arena-v3-program`（单集成分支；本地 HEAD `54a2839` = Gate A PASS（复审修复完成））
- 主工作区 `universal-agent-arena`（main, `fa0005d`）与旧 worktree `phase0-preflight` 未改动

## 阶段状态

| 阶段 | 状态 | 备注 |
|---|---|---|
| 前置阅读（全周期文档/Phase A 文档/架构/评审 R01–R16/源码/测试/Schema/配置/Skill/历史报告） | DONE | 2026-12-03 全部完整阅读 |
| T00 基线复跑（V3 worktree） | DONE | **126 tests OK, 36.2s**（`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`） |
| A01.2 B01–B09 RED 核查 + 细化计划 | DONE | 8/8 RED 复现；traceability.md / preflight.md / plan-task-details.md |
| A01.3 G0 独立预审 | DONE（CLOSED） | APPROVE_WITH_FIXES，10×P1+1×P2 逐条关闭（g0-closure.md/state-machines.md/api-contract.md）；审核模型 magpie/group/reviewer ≠ 主开发 free-first |
| P01–P04 最小 PoC + G1 | DONE | PoC 提交 `91ee0b1`；G1 独立复核先 PASS_WITH_FIXES（CR-001–012 全部整改，`d25b10c`，172 OK），复审 V01–V04 残留再整改（`1f5d8e6`，179 OK），最终 G1 PASS |
| A02–A06 Phase A 实施 | DONE | A02 `1ebb2df`、A03 `cb0b863`、A04 `5136a33`+`ac957ee`、A05 `5e880e4`、A06 `32ec7a6`；复审修复前历史：238 tests OK, 117.1s（当前 Gate A 全量 262 OK, 124.9s） |
| Gate A 验收 | **PASS**（2026-12-03） | 独立复审 PASS（commit `54a2839`，无未关闭 P0/P1）：GA-001..GA-009 全关闭；全量 262 OK/124.9s；T31 Windows BLOCKED、T33 deferred；3 项 P2 文档一致性已修正 |
| Phase B-a | PLAN rev3（待确认） | rev2 修复 P0-1/P1-1..P1-8；rev3 修复复核 B1（文件级任务表恢复）/B2（Build 证据 copy-only）/C1–C4（R11a、Delivery、端点、预算）；契约冻结于 api-contract.md/state-machines.md；确认后 RED→GREEN 实施 |
| Phase B-a / B-b | PENDING | Gate A 通过后按用户全周期 Goal 自动推进（D10 裁定） |
| Phase C / D / F | PENDING | |

## 当前约束（贯穿全程）

- 保留现有 Python Runner，不推倒重来；不修改 Magpie；不写死模型 ID；不擅自购买订阅。
- 不上传真实企业资料/私有运行数据/API Key/用户配置；不伪造模型与验收结果。
- 不自动合并 main、不 force push、不自动部署、不进入商业化。
- Windows 真机项（T31）在无 Windows 环境时标 BLOCKED，不降低标准；Mac 项可独立推进。
- 每阶段先产出文件级任务/方案/依赖/RED-GREEN/验收矩阵，再独立审阅，之后才实施。
- 持久化：progress.md（本文件）、task-ledger.json、gate-matrix.md、decisions.md、backlog.md、evidence-index.md。

## Phase B-a 实施完成（2026-12-03）

- BA01 证据导入+锚点+placement（55a3873）：从 prepared 副本导入，写 runs/<id>/evidence/{manifest-summary,anchors,view}；锚点 id 由 file+locator 派生；copy-only 放置（Document 刷新 prepared_hashes，Build 零 git 写入）；INGEST_FROZEN public（仅 counts/hashes）；INPUT_FROZEN 携带 evidence_snapshot_hash。
- BA02 格式读取+检查（1f458d3）：text/markdown/csv（行/列解析，64KiB/500 行上限）、xlsx（zip 成员/总量/压缩比上限，raw 与 cached formula 区分）、pdf_text（最小 Flate字面量，加密/扫描/无字面量 → unsupported 不伪造）、git_blob、test_ref；L1 存在/L2 精度/Decimal 合计/重复支付检查（身份键控）；5 份 schema。
- BA03 HTTP Adapter+Review 1+1+R11a（b92b9fc）：judge-only、env 凭据、loopback 默认、外部出口需授权、无重试、usage 三分类；Rule+Evidence/Domain Judge 只读、预算 16/8 → REVIEW_INCOMPLETE；freeze_verdict R11a 前置（REVIEW_INCOMPLETE/DETERMINISTIC_FAILURE）；VERDICT_FROZEN 绑定 rubric/baseline/checks hash。
- BA04 DeliveryVersion/Decision（e845879）：决策追加记录（VERSION_CONFLICT/BASE_SUPERSEDED）、Delivery 版本不可变、仅已裁定主张合成、拒绝不复活、新主张 unresolved、MD/JSON 一致、盲态预览（blind_compromised 只记录事实）。
- BA05 Build 后置验证（71a77c7）：清理谓词（PID+cleanup_verified）门禁、夹具仅注入验证副本、逐候选 BUILD_POSTRUN_VERIFIED（private，isolated_post_run=true、fixture/argv/exit/stdout hash）、禁止自动 Apply。
- BA06 Web/CLI（1f3de97）：GET evidence（legacy→legacy_unverified）、POST verify（UNKNOWN_REF 404）、preview（unsupported 200）、deliver（plan/preview 200、execute 202）、decisions（201/409）；CLI verify --anchor/--claim、deliver、decision。
- 偏差记录（decisions D20）：BA03 RED commit 未单独提交；BA-T12 人工核对待操作员。下一步：Gate B-a 独立审阅 → 记录 PARTIAL（HTTP 真实 API 子项 BLOCKED，Windows 按 D06 BLOCKED）→ 按 D10 进入 B-b。

## Gate B-a 首次审阅 FAIL → 整改（2026-12-03）

- 审阅者 magpie-reviewer（独立模型）判 FAIL：P1-1（Build 多 worker `.git` 文件分歧）、P1-2（review 预算/CSV 重复误判）、P1-3（后置验证 eligibility 覆盖）、P1-4（supersede/validate 未接线）、P1-5（worker-result anchor_id schema）。P1-1 已在审阅中途修复并提交（6eab2dd，343 OK）。
- 整改：Rule Judge 请求=3+checks（锚点数不再耗预算）；duplicate 需 rejected duplicate check；worker_eligible(postrun_verification) 覆盖 finalize；交付版本自增+自动 supersede+不可变 v<N> 文件+DELIVERY_VALIDATED；schema 补 anchor_id/input_snapshot_id；REQUIRES_IDEMPOTENCY 补 3 kind；view 0600/2MiB；PDF 页上限/文档级限制标注/CID 跳过；cached cell_kind；csv row_id 对齐 ingest；fixture hash 内容绑定；plan/preview 不伪造 preview_ref；Build L1 冻结快照根；review 页内嵌锚点/复核/交付/裁定 UI；(a)–(e) 回归测试；tautology 修复；补 docs/validation/phase-b-a 报告。
- 下一步：冻结 SHA → 重新独立审阅 → Gate B-a 记 PARTIAL/D18。

## Gate B-a 终判 PARTIAL（2026-12-03，冻结 SHA 98f136f）

- 复审（magpie-reviewer，独立模型，冻结树）：首轮 5 P1 全部关闭并验证；(a)–(e) 回归测试实质存在；360 OK（协调者运行）。BA01–BA06 判定 PASS，P0/P1 无未关闭。
- 按 §10/§12.3：**Gate B-a = PARTIAL**（BA-T06 HTTP 真实 API BLOCKED/BA-T12 待人工核对/Windows BLOCKED），进入 B-b，残余 P2/P3 入 backlog。


## Gate B-b round-2 re-review FAIL → round-3 remediation (be45215, 433 OK)

- Re-review on frozen 9312f82 returned FAIL (4 P0 + 6 P1) — all verified against the tree before fixing.
- P0-1 web `_apply_impl`: bare staticmethod calls (NameError/HTTP 500) → `self.`; unknown plan_hash now refused 409; web runs pass review_depth/strategy through; pending refs now read persisted `evidence_refs`.
- P0-2 CLI/build_apply: `patches` kwarg restored; plan+approval persist on disk (no auto-approve); BUILD_APPLY_APPLIED/VERIFIED kinds; approval binds repo+git-common-dir+target_head and apply validates it; schema fixed.
- P0-3 freeze_verdict: Deep hash-binding guard moved BEFORE any write; truncated test restored (positive + no-write negative).
- P0-4: Phase A EnvelopeSchemaTests/ConfigSchemaTests restored.
- P1-1 budget: tokens/turns uncapped facts; budget_reached logical-only; wall-clock + REVIEW_BUDGET_REACHED.
- P1-2 export: render_status unmeasured_poc; full claim columns shared across formats; dead loop removed.
- P1-4 groups: anchor_overlap now Jaccard; check.schema null enum; exact sufficiency tests; distinct ids/amount-conflict/inference tests.
- P1-3/P1-5: web Build apply happy path + 409s, web Deep run, BB-T10 verify→deliver, CLI five-way, bindings/expiry, BB-T13, OOXML round-trips, traversal/ratio refusal.
- Full suite 433 OK; Gate B-b round-3 re-review requested.


## Gate B-b round-3 review FAIL → remediation loop STOPPED (handoff) — 2026-12-04

- Round-3 独立审阅（冻结 be45215）= FAIL：0 P0 + 5 P1。四项为 round-2 同问题跨轮未关闭，一项为 web verify_apply 崩溃（repo:str 未转 Path）。
- 按两次失败停修规则停止自动整改；代码冻结在 be45215（433 OK），状态已推送。
- 剩余 5 项 P1（全部小改动，缺用户授权 round-4）：
  1. web/_export_impl requested_version 未用（app.py:612-628）+ 字典序排序 v10<v2 + delivery_id 未校验。
  2. claims.py check_sufficiency 缺 check["evidence_refs"]（L4 pending refs 恒空）。
  3. test_web_deep_review 零 auth/CSRF/Origin 负测试（需 401/403 × /review /exports /apply /verify /deliver）。
  4. build_apply.verify_apply repo 未转 Path(repo)（web 传 str，files 非空即 TypeError 500）。
  5. README 引 ba06879（amend 前 SHA）且红 commit 记录与 task-ledger 不一致。
- P2 观察（可随后处理）：approval 绑定字段 fail-open、apply-plan schema 缺 patches、deep.py 未用 wall_reached、review_depth Deep+bconfig-ref 拒绝、source_bytes 目录计入。


## Round-4 (user-authorized, D30) — all round-3 P1s closed RED->GREEN — 580dfbf, 450 OK — 2026-12-04

- RED: 9 new tests failed before the fix (exports version ×4, L4 refs ×2 incl. web projection, verify_apply str ×2, Deep+config_ref); 5 auth/CSRF/Origin negative tests passed immediately (behaviour correct, coverage was the gap).
- GREEN: `_export_impl` validates delivery_id / loads explicit version or 404 / picks highest integer / emits EXPORT_REFUSED; `check_sufficiency` persists evidence_refs; `verify_apply` converts repo; web Deep gated on effective strategy; ledger RED commits synced; plus P2 fail-closed binding + absolute git-common-dir, apply-plan schema patches, budget/wall stop-before-record.
- Full suite 450 OK. README cites 580dfbf (no amend). Next: independent diff/test verification, then Gate B-b round-4 review.


## Round-5 (user-authorized, D31) — D1 closed at root cause — 5ee6ac7, 455 OK

- Round-4 门禁 FAIL 唯一 P1 = D1（/deliver 遍历）；Round-5：共享 validate_delivery_id 置于 version.py，强制于 build_delivery/create/supersede/_deliver_impl(422)/CLI；RED 9 项（遍历、.versions、绝对、非字符串、corrupt json、artifact 跨会话、/decisions 矩阵）。
- D2 artifact preview run-scoped；D3 墙钟 payload 口径；D4 expires_at fail-closed；D6 键名对齐冻结计划；D7 /decisions 入矩阵；D8 corrupt→409。
- Full suite 455 OK。README 措辞修正（D5）。Next: Gate B-b round-5 review → PARTIAL → Phase C。


## Gate B-b FINAL: PARTIAL (round-5 review PASS-closure) — 2026-12-04

- Round-5 评审：0 P0/0 P1；BB01–BB05 PASS；BB06/BB-T15/渲染/Windows BLOCKED（D18/D06）。
- reviewer 小项已落地（共享校验器入 exports、deliver 校验前移、expires_at 守护、契约两行、ledger ROUND4）；455 OK。
- **Phase B-b 完成，进入 Phase C（自动，D30）**。


## Phase C implementation complete (493 OK) — 2026-12-04

- C01 (4541f39): strategy package — planner canonical plan_hash/policy_hash (CLI/Web/Skill same hash), dag + gate six-strategy matrix, config six strategies, manifest clean init, strategy-aware quorum, debate R11a/R11b.
- C02 (b188364): usage ledger (actual/estimated/unknown never 0), strategy budget delegates BudgetLedger, versioned escalation.
- C03 (3ed93a6): taskpack loader (stdlib parse, hash freeze, import safety) + six synthetic packs.
- C04 (459949c): web /plans /packs /agents /escalate + CLI plan/packs/escalate + Skill + api-contract + phase-c evidence.
- C01b (0919b85): DAG wave scheduling + failure propagation.
- Full suite 493 OK (was 455). Gate C review next.


## Gate C round-1 FAIL remediation (all P0/P1 addressed) — 504 OK

- P0-1 loader: fullmatch（无 traversal）、内存全量校验先于写入、版本不可变（重复导入拒绝）、大小写不敏感扩展名、rubric 非空、id/version 一致性。
- P0-2 /escalate：run 授权前置（403）、缺 run NOT_FOUND/STREAM_CORRUPT；C 端点 auth 负例矩阵（session/Origin/CSRF/跨会话）。
- P0-3 内容哈希：workspaces.content_input_hash（Document 树内容、Build git HEAD+tree）；CLI plan + start_run + Web 同源；不同路径同内容 → 同 plan_hash（e2e 实测）。
- P1-1 start_run 冻结 execution_plan；Web plan_hash 复用（404/409）；六策略全链路（config/runner/web）。
- P1-2 quorum 传 strategy（direct 1/1 不降级、team 不排名）；矩阵修正（team/hybrid 接受 Deep、debate 拒 Standard）；judge_packet R11a 覆盖 debate；deep 接受共享 ledger；hybrid 同基准排名边界修正。
- P1-3 manifest['escalations'] 追加；拒绝键含 trigger+哈希；死断言清除。
- P1-4 strategy/taskpacks.py 注入（oracle 隔离负例）；fixtures/checklist 真实化；导入安全测试 11 项。
- P1-5 UI 策略选择器+计划预览+用量面板；/usage 端点；CLI --strategy。
- P1-6 六策略真实 e2e（race/direct/review/team/hybrid 实跑 + debate 矩阵）；业务类四选手对比（claude/codex/agy/opencode）；内容哈希跨路径一致。
- schemas: task-pack + usage-record；Suite 504 OK。

## Gate C round-2 FAIL remediation (444c8c4, 519 OK) — 待 R3 复审

- R2 评审 FAIL（5 P1 + P2s）：P1-A CLI --plan-hash 读取+校验缺失、CLI integrate 命令缺失；P1-B R11b 使 team/hybrid Deep 冻结死锁；P1-C runner 未接 run_node_waves/共享账本/用量/集成状态；P1-D pack 未端到端；P1-E UI 控件在路由模板外。
- 整改（真实模型 e2e 用 fake CLI，Windows/渲染保留 BLOCKED → Phase F）：
  - CLI --plan-hash 重算校验（PLAN_MISMATCH 拒绝、CLI plan/Web 同哈希）、CLI integrate（team 决策 + TEAM_INTEGRATION_DECIDED/REJECTED）。
  - R11b 收窄 review/debate；runner 波次执行（WorkerResult 属性）、manifest 冻结完整 plan、共享 strategy_ledger、终局 USAGE_RECORDED、team AWAITING_INTEGRATION 双 finalize 门禁、hybrid 同 (task_ref,baseline_group) ≥2 才排名。
  - resolve_pack（runtime+builtin）/pack_worker_files/RUBRIC.md/工作区 pack/ 注入（oracle、golden-cases 排除断言）；CLI --pack、Web pack_ref（404）。
  - UI：策略/评审深度/包选择器 + 计划预览 + 用量面板移入路由模板，api() 助手带 CSRF，run 创建携带 strategy/review_depth/pack_ref。
  - 附带修真实 bug：CLI plan resolved 未定义与 race_type 不同源；fake agent 双信封形状（argv 判别）。
  - P2s：loader permissions 类型守卫、escalation manifest 原子写、ESCALATION_REJECTED key 绑请求归一化原因、README 措辞。
- 新测试 tests/integration/test_phase_c_round2.py（14 项）+ six-strategy e2e team/hybrid 断言更新；Suite 519 OK。

## Gate C round-3 FAIL remediation (b94ed01, 532 OK) — 待 R5 复审

- R3 复审 FAIL（2 P0 + 3 P1，含我 round-2 补丁引入的 UnboundLocalError 回归）。按 D30 换方法（逐项根因核验）与评审 agent 进入第四轮。
- 整改 b94ed01（532 OK）：Web plan_hash 回归修复（pack_ref 前置、404 先于重算）；_plans_impl root + config 同源（CLI==Web 哈希端到端）；UI 去 hidden 去重 + 字段映射 + plan_hash 透传；runner 波次键、节点富集、用量先结算、TERMINAL_STATES 集成态、integrate 守卫；resolve_pack 路径校验；escalation 0600+fsync；dead ternary 清理。
- 新测试：web plan-hash 流（201/404/409）、CLI==Web 哈希、路径穿越负例、integrate 守卫、positive debate Deep e2e、hybrid ranking_allowed 断言。
- 全量 532 OK。第五轮复审派新评审 agent（后台）；PASS → Gate C 终局 → Phase D。

## Gate C round-4 FAIL remediation (ec1ed4e, 535 OK) — 待 R6 复审

- R5 复审（新评审 agent）：R3 缺陷全 CLOSED；新发现 2 P1（review_depth 真实入口、over-cap 用量）+ Minors。
- 整改 ec1ed4e（535 OK）：review_depth 归一 pre-validate（CLI/Web Deep 入口通，plan_hash 一致）；超 cap 保 STRATEGY_BUDGET_REACHED+USAGE_RECORDED；content_input_hash str 归一（CLI 根因）；web review_depth 参数恢复；plans config_ref；plan_hash 格式校验；previewPlanHash 重置；escalation 终态；死代码清理。
- R6 复审回派中；PASS → Gate C 终局（PARTIAL）→ 按 D30 进入 Phase D。

## Gate C round-7 FAIL remediation (a5f929b, 539 OK) — 待 R8 终核

- R6 复审（范围极窄 FAIL）：R5 缺陷全 CLOSED；唯一 P1 = UI plan_hash 提交顺序回归（R5 补丁自身引入）。
- 整改 bbcfb5f（544 OK）：JS 一次性消费顺序修正 + 变更监听 + 预览 config_ref；escalate 终态同步；测试 env 保 PATH；no-config debate+Deep 判别变体；结构测试 RED→GREEN 验证。
- R7 diff-only 快速复核回派中；PASS → Gate C 终局（PARTIAL）→ Phase D。

## Gate C round-7 复审（范围极窄）→ round-7 整改（测试安全 P1，已推送 a5f929b）

- R7 diff-only：产品代码 0 P0/P1（P1-REG-1 CLOSED）；唯一阻断 = 测试安全 P1-TEST-1：no-config debate 变体在此类机器上会真实拉起 Claude Code/Codex 进程（非幂等、遗留后台 runner，违反 D18/D30 受控授权）。pgrep 取证本机无遗留进程。
- 整改：no-config 变体改为「配置文件声明 race/Standard + fake agents，CLI 覆盖 debate+Deep」（判别性保留：R4 树 execution_plan=None 必败）；两处 CLI e2e env 去除 ARENA_CONFIG 并保 PATH；test_web_pages 重构 mixin（去 5 项重复执行）+ __main__ 移文件尾。
- 定向 4 项 OK；pgrep 运行前后均无真实 CLI 派生；全量回归后终局记录。

## Gate C 终局 PARTIAL + Phase D 计划 rev2（2026-12-04）

- R8 diff-only 终核 PASS-closure：当前树 0 P0/0 P1；Gate C 终局 PARTIAL（代码级闭环；Windows/真实模型 Deep 双模式/Mac Office 渲染实测 BLOCKED → Phase F）。评审路由：reviewer(magpie/group/reviewer)≠主开发(free-first)。
- Phase D 计划 rev1 评审 APPROVE_WITH_FIXES（1 Critical C-1 + 11 Important）。rev2 已落实：C-1 权威存储唯一方案（catalog 事件流 + 版本化 artifacts，git 只存脱敏）；I-1 文件清单+验收矩阵；I-2 指标公式逐条（cohort 分列、metric_definition_version）；I-3 PointMapping 实体；I-4 版本/哈希冻结；I-5 config_fingerprint 定义；I-6 防泄漏字段+规则+负例；I-7 两步 confirm 门禁+错误码；I-8 trial 状态枚举+分母+TRIAL_LINKED；I-9 七页显式移交 Phase F；I-10 测试矩阵逐 D-T；I-11 tombstone 语义。
- rev2 复审回派中；通过 → D01 RED→GREEN（先黄金集）。

## Phase D D01–D05 实施完成（2026-12-04）

- D01 golden（6353739，15 测试）：两步门禁/split/tombstone/CLI+Web。
- D02 track（712adca，5 测试）：冻结/指纹/seed 偏离/回归门禁。
- D03 metrics（2c3b3d0，10 测试）：公式/N-A/cohort/推荐边界；另修 test_integrate_non_team_refused teardown 竞态。
- D04/D05（b77bda0，5 测试）：历史指标端点+页面面板；报告脱敏+备份恢复。
- 全量 577 OK。Gate D 独立评审派发中；PASS → 终局 PARTIAL → Phase F。

## Gate D round-5 remediation（2026-12-04, 2f47024，D30 最后一轮授权）

- 修复：metrics cohort 级 point 去重（D1：recall 不再可超 1）；restore 流名
  fullmatch + is_relative_to 容器校验（D3）；tombstone 空版本拒绝（D2）；
  confirm() holdout TOCTOU 守卫（D4）；ORACLE_VIEWED 唯一键（I7）。
- 测试口径（诚实更正）：round-5 代码提交实际新增用例为 I6 trial 成员、
  I7 oracle-viewed 两处；cohort 去重用例为既有用例改写断言；旧树
  9d90f83 上 FAILED（1 failure + 4 errors）证明承重部分成立。
- 全量 601 OK（187s）。

## Gate D round-5 closure（2026-12-04, 2297c39）——评审四项放行条件

- N1：Web tombstone 空/未知版本与未确认案例 → 422 GOLDEN_TOMBSTONE_REFUSED
  （不再 500）；新增 Web 用例在旧树 2f47064 上 RED（逐条 FAIL）。
- N2：补 holdout TOCTOU（confirm 侧）与 tombstone 版本两条用例；两测试在
  2f47024 已绿（守卫代码即在该提交）——属新增回归网而非承重证明，如实区分。
- I6：导出脱敏可证明化——别名==sha256(id)[:12]，原始 id 不出现在报告与落盘文件。
- M1：导出排除 tombstone 后的确认事件（删除案例对指标贡献为零）。
- 顺手项：restore 流名校验前置（不再先 replay 再校验）；tombstone 引用按
  (case_id, version) 精确比对；HistoryMetricsTests 继承重复执行消除（8 个
  重复用例删除）；metrics/golden 文档漂移修正；api-contract 与 CLI help 更正。
- 全量 597 OK（183s；605 − 8 重复执行 + 净增 1 用例 = 597，与预期一致）。
- 工作树干净。证据四组将按同一格式再发（含 N1 RED 逐条输出）。

## Gate D round-5 closure 补充（c8786ca）

- 评审四项放行条件全部完成：N1 Web 422 映射（RED 证明）、N2 两条新测试+
  记录诚实更正、I6 可证明脱敏、M1 导出排除 tombstone + restore 校验前置。
- TOCTOU 守卫按评审 Minor 意见精确化：refs.jsonl 携带 split；仅 dev-track
  引用 holdout 触发拒绝（holdout/cross_project 引用属合法评测）。
- 全量 597 OK（c8786ca，提交后复跑）。工作树干净。
- 等评审对 c8786ca 出判定：PASS → Gate D 终局 PARTIAL → 自动 Gate F；
  FAIL → D30 上限已用尽 → 交接材料。

## Gate F 执行中（2026-12-04，78c113b）

- F01 跨面链路 e2e（CLI start/wait → Web 评审面一行 → CLI history 导出同 run/state）。
- F02–F06：全量回归 603 OK（提交后复跑）；五阶段既有套件全绿。
- F07：索引重建幂等断言（重建 3 次内容一致、无重复行）；catalog 并发锁既有测试绿。
- F08：security 70 项（Tier1/Tier2）绿。
- F09：Mac 实测范围 = 真实 CLI 进程全链路 + Web HTTP 契约 + 跨面链路；Windows/渲染 BLOCKED。
- F10：七页 UI（+evidence/delivery/agents/packs）+ 结构测试（每页内容标记非 loading-only）。
- F11/F12：install/rollback 与 direct vs V3 配对 e2e 既有绿（V1 臂 BLOCKED 如实）。
- F13：独立终审派发中（agent_8e9e5835）；final-report.md / release.md 起草为 draft。

## Gate F round-2 复审 FAIL（6 P1）→ round-3 整改（2026-12-04）

- round-2 整改（a58b181，609 OK）被复审判 FAIL：P1-1 HTML 仍不合法（`</html>` 孤悬模板前、结尾缺失）；
  P1-3 交付页仍仅阅读器；P1-5 F01 未断言 CLI 状态一致；P1-6 F12 cost_status 空读数（manifest 无 usage）；
  P1-7 交付文档未同步；P1-TEST-1（新）protocol smoke 启动真实 CLI（安全边界）。
- round-3：HTML 结构修复（唯一 `</html>` 在 `</body>` 后、结构断言）；F01 补 CLI status 跨面断言；
  F12 改用 load_usage 真实聚合 usage.jsonl；smoke 全部走 fake CLI config（config_ref +
  ARENA_CONFIG 隔离 + 终态断言）；packs 绑定 pack_hash；SSE patch try/finally 恢复。
- 交付文档统一至诚实口径（609/skipped=1、direct-vs-V3 质量映射 BLOCKED、交付 CLI-only 取舍）。

## Gate F round-3 定稿（2026-12-04，302c736 + 084fa83）

- round-2 复审 6 P1 全部关闭：HTML 良构（唯一 </html> 于 </body> 后、结构断言）；F01 CLI status 跨面断言（状态空间一致 + run_id 同）；
  F12 cost_status 改 load_usage 真实聚合 usage.jsonl（unknown→["unknown"]）；smoke 安全边界（fake config config_ref +
  ARENA_CONFIG 隔离 + 终态断言，SSE patch try/finally）；packs pack_hash 绑定；交付文档统一。
- P1-3 交付页：接只读交付预览（POST /deliver mode=preview → claims_preview 决策主张列表，
  冻结端点只读）；execute/export/apply 保持 CLI-only（设计取舍已交操作员 D43，不 unilateral 改设计）。
- 全量 611 OK（189s，skipped=1 = V1 臂 BLOCKED）。复核通过后补 F05 性能检查（614 OK，193s）。

## Phase F 补全：M07 + P2 集中修复（018d9d8，2026-12-04）

- M07 RED→GREEN：agent_profiles / private_leaderboard / track_record_trend + snapshot 携带；
  4 用例先红（ImportError）后绿。
- P2 八项：agents 生效配置、restore 任意分叉拒绝、导出 per-report 盐、backup 重叠拒绝、
  show 最新版本、track schema split enum、EventSource 自动重连、SSE TTL 保存恢复；各配用例。
- 全量 621 OK（192s，skipped=1）。Gate F 交付矩阵第 3 行更新为完成。

## 同步 origin/main 五缺陷修复（3a5e045，2026-12-04）

- 合并 main（Windows 真机工作流）；results.py 冲突按交接原则解决；修复解冲突遗留的 SyntaxError；
  main 回归用例补 v3 `cleanup_verified`。五项修复就位，全量 631 OK（skipped=2）。

## Phase R follow-up V0–V11（2026-12-05）

- 旧 `5b570b7` 自报 CODE PASS 被外部复审重新打开；按 `docs/implementation/phase-r-followup/` 的 09–12 竖切片完成 V0–V11。
- V1–V10 分别交付权威事务/协议/基线/Deep/授权/Build/指标/三臂/Pack/证据交付/Agent/浏览器；每片有实际 RED→GREEN、生产入口和业务产物。
- V11 交付 S26 生产 runner 合成审计全链（Standard+Deep 真实 loopback server、V2→READY→Word+浏览器 PDF、oracle 三臂含真实 V1 CLI）、S27 Office/长文实际渲染、S28 最终回归/台账/独立终审。
- 证据与未决：[phase-r-followup/final-report.md](../phase-r-followup/final-report.md)、[acceptance-evidence.md](../phase-r-followup/acceptance-evidence.md)、[unresolved.md](../phase-r-followup/unresolved.md)。
- 真实模型/Windows/人工项仍 BLOCKED_EXTERNAL；未自动合并 main、未 force push、未部署。
