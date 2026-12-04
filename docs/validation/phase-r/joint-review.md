# Phase R 联合审核复现台账

审核锚点：`5232758a19406cf03d2e00fe14523053d7b464b0`；交接包 `a13d195`。
复现方式：在当前开发 HEAD 上以 RED→GREEN 业务断言证明原错误不能再发生；每项列明任务、提交与可复现测试。真实模型/真机项如实标 BLOCKED_EXTERNAL，不以合成冒充。

| ID | 审核声称（旧 SHA 证据） | 复现与处置 | 状态 |
|---|---|---|---|
| J01 | Deep 固定评分 `accuracy=10*len(judges)`，Runner 记录完成 | R04（5a50720）：评分只来自真实 evaluator；无 evaluator → INCOMPLETE，事件诚实。测试：test_deep_without_real_judge_adapter_is_incomplete、test_judge_scores_come_from_injected_source_with_provenance、test_scores_are_not_order_derived | FIXED（真实模型 probe BLOCKED_EXTERNAL） |
| J02 | 挑战只有编号；集中修正 new_refs 恒空；默认仲裁 adjudicated | R08（00e83d8 裁定语义 + 本轮真实阶段与生产接线）：两挑战者各一次批量真实请求（refs 对冻结锚点核验，未知 refs 丢弃并标记）；集中修正区分撤回（免新证据）与新主张（须新有效证据），修订绑定旧/新 hash；Chief 按证据仲裁（非投票、保留证据支持的少数意见、无证据→unresolved）；runner 从冻结 config 解析 http_api evaluator 接入 Deep 链。测试：tests/unit/review/test_phase_r_r08_real_review.py（15 项，含 runner 级接线）+ R08ArbitrationTests。审计前现状：评审第 1/4/5/6/7 阶段为确定性脚手架且 judge_evaluator 从未接线（生产 Deep 永远 INCOMPLETE）——本台账此前把 J02 记为"逐项复现中"，属未回写 | FIXED（真实端点 probe BLOCKED_EXTERNAL；接线与协议级验证完成） |
| J03 | 基线为 candidate_hash，候选后才冻结 | R05（00e83d8）：基线内容仅 task/input/rubric/extractor；不同候选同基线；私有 oracle 无法进入（TypeError + 冻结记录无 oracle 键）。测试：test_phase_r_r05（4 项） | FIXED |
| J04 | Review 调 default_config；只遍历顶层 evidence_refs；未见 HTTP 接线 | R06（00e83d8/266fd48）：预算来自冻结 run config，嵌套 findings[].evidence_refs 核验；HTTP 接线本轮完成（runner→evaluators.resolve_judge_evaluator→Deep）。测试：R06ReviewTests、test_nested_findings_evidence_refs_are_checked、RunnerProductionChainTests | FIXED（真实 HTTP 端点 probe BLOCKED_EXTERNAL） |
| J05 | 请求后才写 audit；header-only usage；configured 当 model | R07/R09（00e83d8/65e5945/5c2cb0e）：adapter 意图先于请求、无自动重发、usage 分类 real/estimated/unknown、错误分类不静默 fallback；共享账本 + 并发额度恰一赢家。测试：tests/security/test_http_adapter.py、tests/unit/test_adapters.py、R09BudgetTests | FIXED（工程面；真实端点 BLOCKED_EXTERNAL） |
| J06 | Web 指标无 mappings/track_events；全局 confirmed 点不按版本/tombstone | R10/R11（5584455/266fd48/2b77668/5c2cb0e）：映射追加事件 + active projection；oracle 由 confirmed 且未 tombstone 的 golden cases 解析（CorruptStream fail-closed）；Web/CLI 同一聚合（逐键相等）。测试：R10MappingTests、R11WebCliParityTests、N4OracleFailClosedTests | FIXED |
| J07 | TP 未与 Oracle 交集；无映射提前 no_truth；趋势错误合并 | R11（5584455/266fd48/5c2cb0e）：TP=confirmed∩冻结 oracle；无 oracle 不产生 FP；status 区分 no_verdicts/no_oracle；趋势六维齐全才分桶。测试：test_tp_never_exceeds_frozen_oracle、test_trend_requires_all_dimensions、test_confirmed_mapping_without_oracle_is_not_a_false_positive | FIXED |
| J08 | V1 测试无条件 skip；三臂只比 AWAITING_JUDGE | R12（5584455/266fd48/65e5945/5c2cb0e）：结构化 BLOCKED_EXTERNAL 替代 skip；V1 身份=观测 git HEAD==冻结 2a441d3（路径相等不算身份）；同仓库其他检出被拒。测试：R12ThreeArmTests、N1V1IdentityTests | FIXED（框架；真 V1 worktree 对照 BLOCKED_EXTERNAL） |
| J09 | exchange 未授目标 run；create_run 才 grant；history 全索引 | R13/R02（5584455/266fd48 + 本轮只读授权）：scoped grant 默认只读（写 403 RUN_READONLY）、one-shot（第二会话 403）、重放 409、过期 401、实例绑定、伪造落地不自授；严格 expected_version。测试：R13ScopedGrantNegativeTests（7 项）、R02AtomicVersionTests。审计前现状：scoped grant 等同全权（可 cancel/decide）——R-T42 证据缺口，本轮修复 | FIXED |
| J10 | Pack 导入只要求非空 source_ref；黑名单；失败遗留目录 | R14（5584455）：未验证 Pack 硬禁用开关（默认关）；loader 路径逃逸/exec 引用拒绝、hash 冻结。测试：R14PackSwitchTests、tests/unit/taskpacks/test_loader.py | FIXED |
| J11 | 前端写 CLI-only，后端 approve/apply 可达；Web plan 空 | R03/R16（00e83d8/5584455）：后端 403 CLI_ONLY；plan 无冻结绑定即拒；Web deliver plan/preview 只读可用（ADR-R03）。测试：R03CliOnlyTests、test_document_delivery_preview_via_web | FIXED |
| J12 | expected_version 缺失可跳过；create_key 重放无授权检查 | R02（00e83d8）：422/409 严格；per-run 临界区；create_key 会话作用域。测试：test_mutation_requires_strict_expected_version、test_version_drift_is_409_without_side_effects、test_concurrent_same_version_mutation_applies_once、test_create_key_scope_isolation_between_sessions | FIXED |
| J13 | 证据中心只显示 SSE；预览按全局 file_id 搜索 | R15（5584455/266fd48）：claims→anchors→checks 三栏 payload；artifact 预览 run 作用域（第二会话拒绝）。测试：test_claims_pane_binds_claims_to_anchors_to_checks、test_second_session_cannot_preview_foreign_artifact | FIXED |
| J14 | Agent/Pack 基本目录，历史 JSON；未证明真实交互 | R17（5584455/266fd48）：history 统一聚合（CLI/Web/export 同源）；七页模板与路由契约。测试：test_history_web_hits_unified_aggregation、R18DomContractTests | FIXED（工作台数据面；真实画像产品交互留后续工单） |
| J15 | load_run 直接读 manifest，恢复直接写；事件权威须复核 | R01（00e83d8/266fd48/65e5945/5c2cb0e）：canonical_state 事件派生；伪造 manifest 不通行；读取路径对状态视图零写入（修复生产级竞态）；权威终态即返回 wait_run；恢复以派生状态门控。测试：R01AuthorityTests（10 项）、N2N3ReaderLivenessTests | FIXED |
| J16 | 历史 DOM 脚本临时；Mac Office/真实 Deep/HTTP 披露遗漏 | R18–R20（5584455 + 三轮终审）：DOM 契约测试 + 实机 runbook；final-report 如实披露。Mac Office/Windows/真实模型 BLOCKED_EXTERNAL | FIXED（工程面；实测项 BLOCKED_EXTERNAL） |
| J17 | 最终评审 @084fa83，后续提交未补审 | R20：三轮独立终审覆盖最新代码（轮 3 PASS + 残留 N1–N5 关闭）+ 本轮完成度审计补齐 R-T02/R-T18/R-T27/28/42 | FIXED |
| J18 | 正面成果：events 链/torn-tail/幂等；projection 重建；delivery/export/Apply 保护 | 保留并回归：test_poc_events（22 项）、test_poc_projection、test_export、test_build_apply（15 项）全部 green；未凭转述宣告新实现 PASS | REGRESSION_GREEN |

## 对交付矩阵的统一裁定（复现后）

1 跨模块集成：内部缺口已按 R01–R18 关闭，真实模型/真机 arm BLOCKED_EXTERNAL；2 全量自动化：726 OK / 0 fail / 2 结构化 skip；3–4 Web/CLI/Skill 授权与 CAS 已闭合；5–6 性能/安全负例保留并补新增接口负例；7 数据恢复 fail-closed；8 端到端合成链通过，真实链 probe 待授权；9 Windows/Office 不冒充；10 三臂框架与质量映射已实现；11 最新代码经三轮独立终审；12 文档与本台账一致。

Grok 总体 PARTIAL 建议不能覆盖 J01–J08 已证实的内部缺口；不以推断代替行为与声明差异。P0 固定评分路径已 fail-closed；历史结果保留并标 legacy/unverified，不批量重写事实。
