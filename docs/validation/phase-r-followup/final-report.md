# Phase R follow-up 最终报告

- 日期：2026-12-05
- 仓库：`hg199074jin/universal-agent-arena`
- 分支：`feat/arena-v3-program`（未合并 main）
- 工作区：`/Volumes/ORICO/Projects/universal-agent-arena-v3-program`
- 外部复审基准：`b70b215eab66e50140424a7c3b83b774cfface12`（代码 `5b570b7`）
- 交接包：`b78a032`（09–12 自审/契约/竖切片）
- 最终代码 SHA：本报告所在提交的父提交（见 `git log` 与 `review.md` 顶部；报告提交只改文档）
- 报告提交：本文件所在提交

## 结论（三字段，不混写）

| 字段 | 结论 | 依据 |
| --- | --- | --- |
| code | **PENDING_REVIEW（候选）** | 最终代码 SHA 全量 987 tests / 0 fail / 1 skip（289.857s）；compileall、node --check、git diff --check 通过；S26/S27 实际业务输出；独立终审结论见 `review.md` |
| automated | **PENDING_REVIEW（候选）** | S01–S26、S28 自动化证据已就绪；S27 Office 自动化通过；待独立 reviewer 逐项抽查 |
| real_env | **PARTIAL / BLOCKED_EXTERNAL** | 真实模型 probe、Windows 真机、人工核对未执行；见 `unresolved.md` |

**Gate R：** 内部要求通过且最终独立终审 0 P0/P1 时才记 `CODE PASS`；真实项未执行，
因此整体只能是 **PARTIAL**，不是 FULL PASS。本报告在 reviewer 结论写入前不预先
宣布 PASS。

## 每个 WP 的实际可演示功能

| WP | 实际功能 | 证据 |
| --- | --- | --- |
| WP1 真实 Standard/Deep | 内容基线 v2（5000/165/真实 refs）；Standard evidence_domain；两 challenger、correction、4 judges、chief；V2 被后续请求消费 | V3/V4 测试；S26 生产 runner + 9 个 loopback HTTP 请求；`review/claims/v2.json`、`review/judges/*` |
| WP2 预算/事务/授权/Build | 跨进程 ledger/OS lock；CAS/幂等；external intent 先于调用；scoped 只读；真实 Build winner binding/plan/apply | V1/V2/V5 测试；S26 10 intents；`test_winner_binding`、_apply_* 负例 |
| WP3 指标/三臂 | 每 trial 完成度、互斥 cohort、画像/趋势/排名；真实 V1 三臂可复算 | V6/V7 测试；S26 A/B/C（B 真实 V1 CLI）；History 浏览器 |
| WP4 Web | Pack 预览/确认/原子注册；ClaimSnapshot 证据/改判；READY 交付/导出/下载；Agent/History | V8/V9/V10 测试；S25/V11 浏览器 exit 0；真实下载解析 |
| WP5 终验 | 合成审计全链；Office/长文实际渲染；全量回归/台账/独立终审 | S26/S27 测试；`office-v11/`；本报告/`review.md` |

## F-R01–F-R16 闭环

| 发现 | 状态 | 关键证据 |
| --- | --- | --- |
| F-R01 | PASS_AUTOMATED | `run_review` claim 级支持/充分性/反证；`test_followup_v3_baseline_standard` |
| F-R02 | PASS_AUTOMATED | baseline v2 从冻结输入派生；候选不读；S26 baseline 5000/165 |
| F-R03 | PASS_AUTOMATED（协议）+ 真实 probe BLOCKED_EXTERNAL | 真实 loopback OpenAI/Anthropic/tool/usage/intent；`test_followup_s04_s06_http_protocol`；S26 9 请求 |
| F-R04 | PASS_AUTOMATED | ClaimSnapshot v1/v2、撤回 X、新增 O2/O3；`test_followup_v4_deep_delivery`；S26 |
| F-R05 / F-R05a | PASS_AUTOMATED | 合法全维度评分/Chief 证据仲裁；S08/S09；跨进程 budget/intent S10/S11；S26 Deep intents |
| F-R06 | PASS_AUTOMATED | production/track 互斥分母/真实 cohort；V6/S16 |
| F-R07 | PASS_AUTOMATED | 落盘事实→画像/趋势/排名；CLI/Web/export 同口径；V6/S17/S24 |
| F-R08 | PASS_AUTOMATED | 显式 evaluation completion/pending/recall 0；V6/S15 |
| F-R09 | PASS_AUTOMATED | 真实 V1 CLI 独立 root/全 SHA；A/B/C 可复算；V7/S18/S19；S26 B 臂 |
| F-R10 | PASS_AUTOMATED | Pack 两阶段/原子/不可变；V8/S20/S21 |
| F-R11 | PASS_AUTOMATED | 证据点击/原件/改判/新版本；V9/S22 |
| F-R12 | PASS_AUTOMATED | READY 交付/真实导出下载/旧版本拒绝；V9/S23；S27 |
| F-R13 | PASS_AUTOMATED | 仓库内 Playwright 七页/下载/SSE/清理；V10/S25；V11 复跑 |
| F-R14 | PASS_AUTOMATED | 事件流 CAS/幂等/跨进程；S12；`test_followup_s12_stream_cas` |
| F-R15 | PASS_AUTOMATED | scoped 授权/跨 run 隔离/Document 写授权；S13；`test_phase_r_r13_r14` |
| F-R16 | PASS_AUTOMATED | 真实 Build winner binding/plan/apply；S14；V5 |

详细 ledger 见 `proof-ledger.json`；历史 50 项见 `docs/validation/phase-r/`。

## 最终验证（实际结果）

命令与结果：

```text
PYTHONPATH=scripts python3 -m unittest discover -s tests -t .
Ran 987 tests in 289.857s
OK (skipped=1)

python3 -m compileall -q scripts tests                 -> 0
node --check scripts/arena/web/static/app.js           -> 0
node --check tests/browser/run_workbench.mjs           -> 0
node --check tests/browser/s26_view.mjs                -> 0
git diff --check                                       -> 0
```

原始日志：`v11-full-suite.log`；S26 运行日志：`v11-s26.log`；浏览器：`browser-v11/run.log`。

唯一 skip：`tests/unit/test_workspaces.py` 的 Windows ACL 用例（`os.name == "nt"`），
本机 Darwin 不适用；不是内部功能跳过。

浏览器：

```text
cd tests/browser && node run_workbench.mjs
{"step":"PASS", ... "wordSha":"6d1dd219...", "pdfSha":"c47abcdf..."}
exit 0
```

S26：

```text
PYTHONPATH=scripts python3 -m unittest tests.e2e.test_s26_full_chain -v
Ran 1 test in 6.565s
OK
```

实际业务输出：S26 交付正文 5000/165、无 C02 错误；V2 被 4 个 judge 请求消费；
三臂 A/B/C 独立复算（B 为真实 V1 CLI）；浏览器 PDF sha
`cdc9495c...`（最终全量 run）；S27 `office-v11/` 7 个文件 + render-status。

## 真实环境矩阵

| 项 | 状态 | 原因/入口 |
| --- | --- | --- |
| 真实 HTTP/模型 probe | BLOCKED_EXTERNAL | `ARENA_CONFIG` 未设置、无 `config/agents.local.json`、无授权 endpoint/model；`http_api` env 名/命令已就绪 |
| Windows V3 真机 | BLOCKED_EXTERNAL | 本机 Darwin；无 Windows 主机 |
| 人工核对 | BLOCKED_EXTERNAL | 无人工操作员；golden 第二步 TTY 门禁保留 |
| 真实企业资料 | 未使用 | 红线；全部合成 |
| Office 真实应用渲染 | PARTIAL | Quick Look/pdftoppm 实际渲染；未运行 Microsoft Office 应用 |
| 真实 V1 三臂 | PASS（合成 worker） | 本机 clone 冻结 commit `2a441d38…` detached worktree，clean，原生 CLI |
| 浏览器真实执行 | PASS | Chromium + Playwright 1.65.1；合成数据 |

## 用户只需执行的最小补验

1. 真实模型：提供明确授权的 `http_api` endpoint/model/额度与脱敏材料，设置
   `ARENA_CONFIG`/`config/agents.local.json`，运行 `review_depth=Deep`；不要写入仓库。
2. Windows：在 Windows 真机同一最终 SHA 运行全量 suite、七页浏览器、锁/ACL/进程树/
   恢复/安装回滚，回报 exit code。
3. 人工真值：按 `arena golden propose` → `golden approve` 两步门禁由人工确认。

## 红线与停止

- 未修改 Magpie 路由、未硬编码模型、未新增付费/外传、未全局安装。
- 未自动合并 main、未开 PR、未部署、未 force push。
- 未把内部缺失/O2/O3/无生产调用者归为外部；真实缺项单独 BLOCKED_EXTERNAL。
- 最终代码 SHA 之后只允许报告提交；如再改运行代码，必须补审差异并复跑。
