# S01–S28 验收证据索引

本表把 28 项追加验收映射到**实际可执行入口**、业务产物和本轮台账。原
`R-T01–R-T50` 回归仍由全量 suite 覆盖；历史 Phase R 报告不重写。状态含义：

- `PASS_AUTOMATED`：真实入口/真实调用/业务结果/负例/测试均在本机实际执行；
- `PARTIAL_EXTERNAL`：内部工程完成，真实模型/Windows/人工子项外部阻断；
- `PENDING_REVIEW`：最终独立终审尚未完成。

| ID | 验收要点 | 实际证据 | 状态 |
| --- | --- | --- | --- |
| S01 | Standard runner→HTTP server 的 claim 级支持/充分性/反证，错误证据不通过 | `tests/unit/review/test_followup_v3_baseline_standard.py::StandardReviewTests`；`review/report.json::evidence_domain`；V3 `d8431d8` | PASS_AUTOMATED |
| S02 | adapter 不可用/非法输出/小预算：无完整评审不 freeze、不排名 | 同上 `test_no_evidence_snapshot...`/`test_evaluator_receives...`；`tests/integration/test_review_flow.py` | PASS_AUTOMATED |
| S03 | 独立 baseline 含业务事实/165/真实 refs；同输入候选相同；请求不含候选/oracle | `tests/unit/review/test_followup_v3_baseline_standard.py`；S26 `review/baseline/baseline.json` 5000/165/C04 | PASS_AUTOMATED |
| S04 | 真实 OpenAI/Anthropic body/usage/observed；请求前 intent | `tests/security/test_followup_s04_s06_http_protocol.py`（真实 loopback server 捕获字节）；S26 10 intents | PASS_AUTOMATED |
| S05 | 真实 tool round 读取 anchor；非法 Shell/跨 run/越界拒绝 | `tests/unit/review/test_followup_s05_tools.py`（真实 ingest→anchor/range/check；生产 evaluator loopback 工具轮）；`tests/security/test_followup_s04_s06_http_protocol.py` | PASS_AUTOMATED |
| S06 | 断线/超长/非法 JSON/401/429/重定向/无权；durable unknown 不重发 | `tests/security/test_followup_s04_s06_http_protocol.py`（含 302 目标 0 请求）；`tests/unit/runtime/test_followup_s11_external_tickets.py` | PASS_AUTOMATED |
| S07 | V1 撤回 X + 合法新增 Y→V2 snapshot→judge 请求→报告无 X 有 Y；无关 anchor 拒绝 | `tests/unit/review/test_followup_v4_deep_delivery.py::test_v2_withdraws_x...` / `test_judge_and_correction_receive_the_snapshot...`；S26 V2 请求 | PASS_AUTOMATED |
| S08 | 实际 rubric/合法全维度；缺/越界/NaN/bool/通配/无关 refs 拒绝；少数正确保留 | `tests/unit/review/test_followup_v4_deep_delivery.py::test_single_accuracy_number...` / `test_full_valid_scores...` | PASS_AUTOMATED |
| S09 | 两独立挑战者、真实 Chief 具体争议、未决限制、Rule veto 不可覆盖 | `tests/unit/review/test_phase_r_r08_real_review.py::test_chief_arbitration...` / `test_chief_resolution_without...`；S26 两 challenger/chief | PASS_AUTOMATED |
| S10 | 两独立 OS 进程最后额度，仅一 reserve 且 server 只接一次；重启读取 | `tests/unit/runtime/test_followup_s11_external_tickets.py`；S12 两进程测试；V1 `1776a61` `3aa015f` | PASS_AUTOMATED |
| S11 | 请求/worker/tool 预留、未知/崩溃恢复、实际 usage/超限/剩余 wall | `tests/unit/runtime/test_followup_s11_external_tickets.py`；`tests/integration/test_followup_s11_worker_budget.py`（2 worker/cap1：仅 1 启动）；S26 worker/Deep intents | PASS_AUTOMATED |
| S12 | 独立 Web/CLI 同版本 mutation 至多一次；幂等重放、无越权、旧 read 不写 | `tests/unit/runtime/test_followup_s12_stream_cas.py::test_two_os_processes...`；`tests/security/test_web_v9_evidence.py::test_a_decision_is_versioned_idempotent...` | PASS_AUTOMATED |
| S13 | scoped A/B/C 内容/指标/Oracle/预览/下载隔离；同 ID 正确；Document 写授权 | `tests/unit/web/test_phase_r_r13_r14.py`（scoped 只读/跨 run/伪造 landing/实例绑定）；`tests/security/test_web_v9_delivery.py` 403/409 | PASS_AUTOMATED |
| S14 | 实际 Build winner→非空 binding/plan→Web 写拒绝→CLI 独立 repo apply/验收 | `tests/integration/test_winner_binding.py`；`tests/security/test_web_deep_review.py::test_build_apply_*`；V5 `b2a6cf4` | PASS_AUTOMATED |
| S15 | 10 真值 2 部分确认→pending；全漏→recall0；跨 case/trial 去重 | `tests/unit/benchmark/test_followup_v6_*`；V6 `fb1ea6b` | PASS_AUTOMATED |
| S16 | production/track 不同实际数据、互斥分母、失败保留、不同 cohort | `tests/unit/benchmark/test_followup_v6_cohorts.py`；History 浏览器 `browser-v10` | PASS_AUTOMATED |
| S17 | 权威落盘事实→画像/趋势/排名；CLI/Web/export 同口径；低样本/unknown | `tests/unit/benchmark/test_followup_v6_*`；`tests/security/test_web_v10_agents.py`；V6 `28f217d` | PASS_AUTOMATED |
| S18 | 固定 full SHA、clean V1 独立 root、原生 CLI start/wait、标准化输出 | `tests/integration/test_v7_comparison.py`（真实 V1 worktree）；S26 B 臂 TP3 | PASS_AUTOMATED |
| S19 | 三臂实际冻结/交付、独立 oracle 评分/报告 TP/FP/FN 可复算；V3 退化如实 | `tests/integration/test_v7_comparison.py`；S26 A/B/C 复算 | PASS_AUTOMATED |
| S20 | Web Pack preview→hash 确认→原子注册→任务使用；版本不可变 | `tests/integration/test_v8_pack_flow.py`；`tests/browser/run_workbench.mjs`；V8 `f996873` | PASS_AUTOMATED |
| S21 | 默认未就绪硬禁、非法路径/权限/hash/中断/重放，无可用半成品 | `tests/unit/taskpacks/test_loader.py`；`tests/integration/test_v8_pack_flow.py` | PASS_AUTOMATED |
| S22 | 点击问题→真实原件/定位/检查/反证→授权改判→新版本；跨格式/同名 | `tests/security/test_web_v9_evidence.py`；`tests/browser/run_workbench.mjs` 证据页；V9 `d120d81` | PASS_AUTOMATED |
| S23 | Web Document execute→真实文件导出下载/解析、版本/改判/权限；Build 写拒绝 | `tests/security/test_web_v9_delivery.py`；`tests/e2e/test_s27_office_bundle.py`；S26 浏览器 PDF | PASS_AUTOMATED |
| S24 | Agent 生效配置、Pack 建任务、历史画像/溯源、空/低样本诚实 | `tests/security/test_web_v10_agents.py`；`tests/browser/run_workbench.mjs`；V10 `63fd8d9` | PASS_AUTOMATED |
| S25 | 仓库内可复现浏览器脚本七页/SSE/权限/下载/清理 | `tests/browser/`；`browser-v11/run.log` exit 0（最终 run `20261205-102713-07c26c9f`）；`v10-pages-browser.md` | PASS_AUTOMATED |
| S26 | 统一合成审计：执行→基线→Standard/Deep 真实 local server→证据/修正/裁决→Document 交付→独立 oracle→三臂→浏览器 | `tests/e2e/test_s26_full_chain.py`（9 HTTP 请求/10 intents/V2 judge payload/READY/PDF 浏览器/真实 V1 B 臂）；`v11-full-chain-and-final-review.md` | PASS_AUTOMATED |
| S27 | 真实 HTTP/模型/Office/Windows/人工逐项执行或具体外部阻断；合成不冒充 | Office：`tests/e2e/test_s27_office_bundle.py` + `office-v11/`；真实 HTTP/Windows/人工：`unresolved.md` BLOCKED_EXTERNAL | PARTIAL_EXTERNAL |
| S28 | 最终 SHA 全量回归 + 独立产品验收 + 原 50 矩阵证据 + 一致台账/报告 | `final-report.md`；`review.md`（Round 3 PASS，0 P0/P1）；`proof-ledger.json`（无 PENDING/null）；全量 1002 tests/1 skip + compileall/node --check/git diff --check | PASS_AUTOMATED |

## 原 R-T01–50

原 Phase R 的 50 项矩阵与历史报告保留在 `docs/validation/phase-r/`。本轮不重写
其历史事实；最终全量 suite 覆盖其回归，S28 的最终报告同步更新状态。旧
`5b570b7` 自报 CODE PASS 已被外部复审重新打开，本表不以旧结论代替新证据。

## 取证方式

- 全量：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`
- S26：`PYTHONPATH=scripts python3 -m unittest tests.e2e.test_s26_full_chain -v`
- S27：`PYTHONPATH=scripts python3 -m unittest tests.e2e.test_s27_office_bundle -v`
- 浏览器：`cd tests/browser && npm ci --offline && node run_workbench.mjs`
- 静态：`python3 -m compileall -q scripts tests`；`node --check ...`；`git diff --check`
- 最终计数、skip 原因和 SHA 以 `final-report.md` 为准，不在此预先写死。
