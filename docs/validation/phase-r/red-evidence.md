# Phase R RED 证据（先失败后修复）

## R04（J01 P0，固定评分）

- 修复前 HEAD：`a13d195`（审核基准 5232758 的源码）。
- RED 命令：`PYTHONPATH=scripts python3 -m unittest tests.unit.review.test_phase_r_r04 -v`
- RED 结果（修复前）：`Ran 3 tests ... FAILED (failures=1, errors=2)`
  - `test_deep_without_real_judge_adapter_is_incomplete`：AssertionError:
    `Deep completed without any real judge source`（旧代码 fabricated `accuracy = 10*index` 后置 completed=True）。
  - `test_judge_scores_come_from_injected_source_with_provenance` / `test_scores_are_not_order_derived`：
    TypeError（`judge_evaluator` 参数不存在）。
- GREEN：修复后同命令 3 OK；受影响既有套件（bb_deep_review / bb_remediation / integration deep /
  web deep）42 OK。

## Gate R 整改轮 1（独立终审 FAIL → 修复，2026-12-04）

独立终审（magpie-reviewer）发现 3 Critical + 9 Important——绿测试掩盖的真实缺口。全部修复：

- **R10 Critical**：list_mappings/list_pending_review 曾扫描全部原始事件——已确认映射
  永远留在 pending 表。修复：`_active_projection` 按 mapping_id 折叠到最新状态后过滤。
  RED 回归：`test_confirmed_mapping_leaves_pending_table`、`test_superseded_leaves_confirmed_view`。
- **R11 Critical**：Web /history/metrics 仍走旧 metrics.snapshot；CLI --out 被忽略；
  pending-only 时 recall=0.0；trend 只查一维。修复：Web 接入 aggregation.evaluate（CLI/Web 同源）；
  --out 写报告；pending-only recall=None；trend 六维全要求。RED：test_cli_history_out_writes_report、
  test_trend_requires_all_dimensions。
- **R15 Critical**：app.js claims catch 里 append 在声明前（TDZ ReferenceError）。修复：
  append 声明前移。JS 语法检查通过。
- **R06 Important**：run_review budgets=None 读错 manifest 键。修复：review_budgets →
  config.review，缺键合并默认。
- **R08 Important**：arbitrate hash 不含裁定内容、版本文件可覆盖。修复：hash 绑定
  resolution+reason；版本工件不可覆盖（fail-closed）。RED：test_invalid_verdict_and_missing_reason_refused、
  test_version_artifact_is_immutable、test_hash_binds_verdict_and_reason。
- **R09 Important**：账本错误中途留下部分计费；wall 时钟重置；生产绕过 ledger_path。
  修复：全验证后变更；wall_started_at 持久化保留；runner 传 ledger_path。
  RED：test_partial_mutation_on_error_leaves_ledger_clean、test_wall_clock_is_shared_and_not_reset。
- **R01 Important**：run_existing/cancel 读 manifest 状态（伪造可绕过）。修复：canonical_state。
- **R12 Important**：comparison 缺 env 默认、/bin/true 硬编码。修复：ARENA_V1_BASELINE 默认 +
  agent_command 可注入。
- R13/R16/R17/R18 的 Minor 同步处理（preview stub 保留为设计、R13 测试补第二会话 403 待轮 2）。

## Gate R 整改轮 2（第二轮独立终审 FAIL → 修复）

- **C1 R12**：`Path(os.environ.get("ARENA_V1_BASELINE","") or "") or None` → `Path("")` 是 `.`，
  在 repo 根会把 V3 CLI 当 V1 执行并标 v1_sha（伪造基线）。修复：strip 后为空即 None；
  且解析路径等于本 repo 时也视为 BLOCKED。RED：`test_v1_arm_never_runs_v3_cli_from_repo_root`
  （CWD=repo 根）+ `test_v1_root_pointing_at_this_repo_is_refused`。
- **C2 R09 测试**：重复 `class R09BudgetTests` 静默覆盖前一个类（并发/重启两项从不执行），
  且 `unittest.main()` 位于文件中部。修复：单类 5 项 + main 移至文件尾；-v 确认全部执行。
- **C3 R11**：Web 自造 oracle 并加额外键 → Web(tp=1)/CLI(tp=0,fp=1) 同 fixture 分叉；
  `oracle_points=None` 时所有 confirmed 被算 FP。修复：oracle 解析下沉到 aggregation
  （`golden.confirmed_oracle_points`，confirmed 且未 tombstone）；无 oracle 集合时不产生
  outside_confirmed FP。RED：`test_web_and_cli_history_payloads_are_identical`（逐键相等 +
  TP=1/FP=0）、`test_confirmed_mapping_without_oracle_is_not_a_false_positive`。
- **I1 R09**：`_record_run_usage` 未传 ledger_path（Worker 计费丢失）。修复：同一 run 级账本。
- **I2 R09**：monotonic → time.time 持久化；`wall_reached` 接受 int；先全验证再改 `_reached`。
  RED：`test_wall_reached_accepts_integer_timestamps`、`test_partial_mutation_on_error_leaves_ledger_clean`。
- **I3 R01**：cancel_run/run_existing 仍信任伪造 manifest["state"]。修复：有事件流时严格用
  派生状态。RED：三个伪造回归（伪造 COMPLETED 仍会 cancel；伪造 RUNNING 不能复活非可恢复 run）。
- **I4**：R06 预算测试改为「2 锚点 + frozen max_tool_rounds=1 → incomplete」并配默认值正控制；
  R10 pending-only 断言 recall/fn 为 None；R11 trend 六维逐一缺失 + 空串 + 完整行正控制，
  已做负控制验证（回退 guard 即红）。
- Minor：docstring 修正、trend 拒绝空白维度、whitespace reason 拒绝、tmp 0600、
  replay_slot 用派生状态、R11 测试归位、台账更新。

## 关键缺陷（本轮实测发现，2026-12-04）

**读路径写 manifest → 覆盖生产者新状态（生产级竞态）**

现象：`tests/e2e/test_cli_compat.test_full_cli_flow_without_web` 在套件/独立运行均 40% 失败，
run 停在 `RESULTS_FROZEN` 达 90s 超时。

现场取证（in-unittest catcher）：
```
state: RESULTS_FROZEN   run_state: VERIFYING
events tail: RUN_STATE_CHANGED VERIFYING->JUDGING  (runner 已写入 JUDGING)
integrity:  [{"detail": "manifest=VERIFYING authoritative=JUDGING", "type": "MANIFEST_STATE_MISMATCH"}]
```
事件流（真值）已达 JUDGING，但 manifest 被**读侧**回写成陈旧的 RESULTS_FROZEN/VERIFYING。

根因：`refresh_run_state` 在发现 manifest 与事件流不一致时调用 `run.save_manifest()`，
把读进程内存里的陈旧整份副本落盘，覆盖 runner 刚写的新状态 → 后续写入全部落在陈旧基线上，
run 无法推进（wait_run 永远等不到终态）。这是 R01 自身的实现缺陷，非测试 flake。

修复：**读取路径对状态视图零写入**——分歧只写 APPEND-ONLY 事件流（幂等 key），
并暴露 `status_run.authoritative_state`；状态视图的写入权归生产者；例外是确证的
可观察事实（runner 已死、陈旧 lease），恢复路径仍保留其写权（final-report.md 同口径）。
RED 回归：`test_read_path_never_writes_manifest`（断言 manifest 字节与 mtime 均不变），
已做负控制验证（恢复旧写法即红）。

修复后同一测试 6/6 通过（此前 4/10 失败）。

## Gate R 整改轮 3（第三轮终审 PASS on 轮-2 范围 → 关闭其 Important 残留项）

第三轮终审结论：轮-2 范围 PASS，无新 Critical；其 Important 残留 N1–N4 与
证据缺口 N5 在启用真 V1 worktree 前必须关闭 —— 本轮全部关闭：

- **N1 R12 身份验证**：路径相等不是身份。`comparison.py` 新增 `_git_head`
  （观测 `git -C v1_root rev-parse HEAD`），v1_root 必须解析到本仓库 **且**
  HEAD 以冻结基线 `2a441d3` 开头，否则 `BLOCKED_EXTERNAL`（reason 含观测 SHA）；
  `_run_v1_arm` 执行前二次核验，回报的 `v1_sha` 是**观测**值而非硬编码；
  env 派生 resolve() 补 OSError 防护。RED：test_sibling_checkout_of_this_repo_is_refused
  （同仓库另一检出，HEAD=V3 程序头）、test_real_git_repo_with_wrong_head_is_refused
  （真 git 仓库 HEAD 不符）——两者均回退 HEAD 检查变红（负控制验证）。
- **N2 读侧存活**：`wait_run` 在 `authoritative_state` 终态时立即返回，即使
  兼容视图陈旧（生产者 append 终态事件后、保存 manifest 前崩溃的窗口不再
  永久挂起读者）。RED：test_wait_run_ends_on_authoritative_terminal。
- **N3 恢复门控**：`refresh_run_state` 恢复分支以**派生状态**门控——权威终态
  的 run 绝不被读侧翻成 INTERRUPTED（该翻转还会改写 business_complete）。
  RED：test_refresh_never_flips_terminal_run_to_interrupted（负控制验证）。
- **N4 oracle fail-closed**：`resolve_oracle_points` 不再吞掉所有异常——
  CorruptStream 传播（与 events.py 口径一致），缺失流仍诚实返回 []；
  evaluate 的 status 增加 `no_oracle`（有裁定但无 oracle 集合），不再误报
  no_verdicts。RED：test_corrupt_golden_stream_propagates。
- **N5 I1 回归齿**：`test_over_cap_usage_keeps_event_and_record` 断言
  budget-ledger.json 存在且 reached 落盘；同时 `_record_locked` 在抛
  BudgetError **前**持久化 reached 标记（reached 是持久观察事实；被拒收费
  不改计数——测试断言 count=0 + reached 含该指标）。负控制验证：删除落盘即红。
- Minor：arena.py history 帮助文本修正（oracle 缺省从 golden 解析）。

复跑：全量 702 OK（3 连绿；轮-3 期间两次 1-failure 偶发，11 次复跑
[全量 3 + integration 4 + e2e 4 + cli_compat 4] 均无法复现，与本仓库已记载
的 e2e 负载型 flake 特征一致，如实登记）。

## 完成度审计（对照 08-acceptance-matrix 50 项逐项取证，2026-12-05）

终审 PASS 后按验收矩阵逐项核对测试证据，发现**测试绿但验收项未满足**的真实缺口，
全部 RED→GREEN 关闭（不以形式化测试冒充）：

- **R-T27/R-T28/R-T26 真实智能评审（J02 未闭合的核心）**：Deep 的挑战/修正/仲裁阶段
  是确定性脚手架——挑战只有两个编号占位，集中修正永远 `new_refs=[]`，仲裁永远
  unresolved，且 **runner 从未传入 judge_evaluator（生产 Deep 永远 INCOMPLETE）**。
  三轮评审均未抓到。RED：`tests/unit/review/test_phase_r_r08_real_review.py`
  （首跑 11 项失败/错误，含 `No module named arena.review.evaluators`）。
  GREEN 实现：`review/evaluators.py`（HttpJudgeEvaluator：judge/challenger/correction/
  chief 同一协议，严格 JSON/schema fail-closed；`resolve_judge_evaluator` 从
  `config.http_api` 构造，未配置/egress 未授权 → (None, reason)）；deep.py 两挑战者
  各一次批量真实请求（refs 对冻结锚点核验、互不可见、每次调用记账）、集中修正
  （撤回免新证据；新主张须新有效证据，`REF_NOT_NEW`/`REF_UNKNOWN` 拒绝；修订绑定
  旧/新 hash，CORRECTION_RECORDED）、Chief 批量证据仲裁（匿名裁判输入、非投票、
  证据支持的少数意见保留、无证据→unresolved，evidence_refs 绑定进 verdict hash）；
  runner 接线并在 manifest 记录 `evaluator_source`。负控制：移除 Chief 证据守卫→
  `test_chief_resolution_without_verifiable_evidence_is_unresolved` 红；移除新证据守卫→
  `test_new_claim_requires_a_new_valid_ref` 红。runner 级：未配置→`evaluator_source=none:…`；
  配置 loopback 不可达端点→真实接入、适配器失败如实 INCOMPLETE、无裁判携带分数。
- **R-T42 scoped 授权只读**：scoped grant 原等同于全权（可 cancel/decide/reveal），违反
  ADR-R01"默认最小读权限，明确批准写"。RED：`R13ScopedGrantNegativeTests`（7 项：
  第二会话 403、写 403 RUN_READONLY、不扩权、伪造落地、重放 409、过期 401、实例绑定）。
  GREEN：`Session.readonly_runs` + `_require_authorized` 按方法统一强制。负控制：
  `readonly=True→False` 即红。
- **R-T18 私有 oracle 不进 baseline**：补 `test_private_oracle_cannot_enter_baseline`。
- **R-T04 manifest 删除 fail-closed**：补 `test_missing_manifest_fails_closed_never_fabricates`。
- **R-T02 J01–J18 逐项证据**：`joint-review.md` 此前为存根（J02–J18 标 PENDING_REPRO
  从未回写）——本轮逐项回填真实处置与测试。

回归：**726 OK / 0 fail / 2 structured skip**。真实端到端模型 probe 仍 BLOCKED_EXTERNAL。

## Gate R 整改轮 4（最终独立终审 FAIL → I1–I5 全部关闭）

轮 4 终审（无 Critical）判 FAIL，5 项 Important 全部为真实模型故障模式或授权缺口，全部关闭：

- **I1 非 JSON 裁判文本整 run 崩溃**：judge_review 的 ValueError 在 try 外，ValueError 逃逸使 run FAILED 且真实原因丢失。修复：evaluators 对任何角色的、非 JSON / 缺角色的**答案**抛 `EvaluatorOutputError`（fail-closed），Deep 各阶段 except → INCOMPLETE + 真实原因；judge 侧另做 `scores or None` 归一化防御。RED：`test_non_json_judge_output_is_incomplete_not_a_crash`（修复前 ValueError）。
- **I2 不可用回答被记成合法空结果并 COMPLETED**：challenger `{}`→"无质疑"+generated，correction `{}`→"无新证据"，chief `{}`→"无首席"。修复：空对象/缺角色键同样抛 `EvaluatorOutputError`；`{"challenges": []}` 这类**合法、结构完好的空答案**仍是显式缺失（测试锁死两种语义）。RED：`test_unparseable_challenger_is_incomplete_not_no_challenge`、`test_unparseable_chief_is_incomplete_with_honest_reason`（M5 原因不谎称"无首席"）。
- **I3 真实输出未落盘**：challenges/修正/少数意见只在内存，Web `_review_payload`（读盘）永远显示空。修复：`review/challenges/{dispute_id}.json`（challenges + status + 少数意见 + chief minority + record_hash）与 `review/correction/correction.json` 原子落盘；冻结 dispute 记录永不改写；Web 载荷合并展示。RED：`test_challenges_correction_and_minority_are_persisted`、`test_web_review_payload_shows_persisted_challenges`（HTTP 端到端读盘）。
- **I4 只读会话仍可实例级写/自授全权**：create_run 自授、plans/packs/golden 系列只要求任意会话。修复：`Session.scoped_readonly`，六个实例级写路由统一 `_require_instance_write`（403 RUN_READONLY）；logout 仍可用。RED：`test_scoped_session_cannot_create_runs_or_write_instance_state`（六条路由逐条 403）。
- **I5 生产载荷无证据内容**：裁判/挑战者/首席只拿到 hash，引用无法核验、首席永远 unresolved。修复：`build_evidence_context`（匿名主张+冻结锚点摘录（400 字符有界）+L1/L2 检查+首轮已用 refs+rubric hash）进入每一角色载荷；绝不含候选身份。外部 egress 仍受适配器 `allow_external_egress` 门控；真实模型 grounding 质量待真实 probe（在 unresolved.md 登记）。
- Minor 同步：M2 chief minority 落盘；M3 改写/未匹配挑战不再静默丢弃（`unmatched_challenges`）；M4 部分挑战批次状态 partial；M6 裁判 refs 同样核验落盘 `unverified_refs`；M7 裁判绑 rubric_hash；M8 墙钟事件 epoch 修 bug（time.time−start）；M9 analysis 记账前移且有守卫；M10 manifest 增加 `arbitration_resolved` 计数；M12 修正 rationale 落盘；M15/M16 授权原子化+注册校验。

负控制验证：移除 EvaluatorOutputError 守卫→I1/I2 测试红；移除 create_run 实例写守卫→I4 测试红；移除落盘调用→I3 测试红。

复跑：**736 OK / 0 fail / 2 structured skip**。

## Gate R 整改轮 4b（轮 4 闭环评审 FAIL → CR-001–005 关闭）

轮 4 闭环评审（无 Critical）判 FAIL，3 Important + 2 Minor，全部为**我在轮 4 自检中漏掉**的真实缺陷：

- **CR-001 生产锚点 schema 不匹配**：`build_anchor_dictionary` 存 `locator_payload`/`excerpt_or_value`，
  我读 `locator`/`excerpt` → 生产锚点全部空白，I5 实际未闭合。修复：`_excerpt` 优先
  `excerpt_or_value`（字符串或数值→字符串，400 字符上界）；`_locator` 优先 `locator_payload`
  并输出 `locator_type`。RED：用真实 `build_anchor_dictionary` 输出的
  `test_production_anchor_schema_yields_locator_and_bounded_excerpt`；负控制回退旧键即红。
- **CR-002 持久化失败被吞**：`_persist_challenge_records`/`_persist_correction` 捕获 OSError
  后继续，`completed=True` 而磁盘无记录（复现：completed True / challenges 目录不存在 /
  correction 文件不存在 / CORRECTION_RECORDED 已发）。修复：两处都置 `report.incomplete=True`
  + 真实原因（`_persist_correction` 新增 report 参数）。RED：
  `test_persistence_failure_marks_deep_incomplete`（mock `_write_record` 抛 OSError）；
  负控制需同时回退两处守卫才变红（只退一处另一处仍守）。
- **CR-003 仅检查键存在**：`{"challenges": null}`→[]、`{"action":"bogus"}`→none、
  `{"resolutions": null}`→[] 且 `completed=True`（已复现）。修复：`REQUIRED_TYPES` +
  `CORRECTION_ACTIONS` + `_schema_error`，类型/枚举错误抛 `EvaluatorOutputError`；
  结构完好的 `{"challenges": []}` / `{"action":"none"}` 仍是合法空答案。RED：
  `test_wrong_typed_required_keys_fail_closed_not_coerced`（6 子例）；负控制即 6 红。
- **CR-004/005**：unmatched 挑战改为按 dispute 计算（不再全局复制）；runner 新增
  `_count_resolved_arbitrations`（吞 OSError/JSONDecodeError，不可读计为未解决，
  不再让畸形仲裁文件把 finalization 打成 JUDGE_PACKET_FAILED）。
- 测试补强：新增 `test_unparseable_chief_failure_is_exercised`（此前那个"chief"用例
  实际只破坏了 challenger 阶段）。

复跑：**740 OK / 0 fail / 2 structured skip**。负控制：CR-001/CR-002(双守卫)/CR-003 全部验证有判别力。

## Gate R 终局：五轮独立评审全部 PASS（绑定 5b570b7）

- 轮 1 FAIL（3C+9I）→ 修复
- 轮 2 FAIL（3C+4I+关键竞态）→ 修复（含读路径写 manifest 竞态）
- 轮 3 PASS（轮-2 范围）；残留 N1–N5 关闭
- 完成度审计：R-T02/R-T18/R-T04/R-T26–29/R-T42 证据缺口全部补齐
- 轮 4（I1–I5）+ CR-001–005 闭环评审（两轮 FAIL → 逐项修复）
- CR-005 不变量全类闭合：OSError / ValueError（含 int-string 上限、无效 UTF-8）
  / RecursionError（5 万层嵌套）/ TypeError（unhashable resolution 值）全部
  有测试覆盖；arbitration_resolved 仅计 {accepted, rejected, amended}。
- 最终 SHA `5b570b7`：全量 745 OK / 0 fail / 2 structured skip；
  独立终审 PASS（无 Critical / Important / Minor 残留）。
