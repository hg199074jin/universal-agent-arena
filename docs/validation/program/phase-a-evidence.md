# Phase A 验收证据（T00–T33）

日期：2026-12-03 · 分支 `feat/arena-v3-program` · 工作区 `/Volumes/ORICO/Projects/universal-agent-arena-v3-program`
平台：macOS 26.6.2 arm64 · Python 3.15.2 · Git 2.56.1 · Node/npm 缺失（A05 无构建前端，npm 质量门不适用/未声明通过）

## 自动化套件

| 项 | 结果 | 命令 |
|---|---|---|
| T00 基线（A01 时点） | **126 tests OK, 36.2s** | `PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` |
| Gate A 全量（复审修复后，当前） | **262 tests OK, 124.9s** | 同上（126 基线 + 136 新增/修复；复审修复前 238 为历史记录） |
| B01–B08 探针 | 8/8 PASS（A02 后） | `PYTHONPATH=scripts python3 docs/validation/program/red-probes/b-red-probes.py` |

## T00–T32 映射

| T | 证据 | 结果 |
|---|---|---|
| T00 | 基线 126 OK；Gate A 复审修复后全量 **262 OK（124.9s）**（修复前 238 为历史） | PASS |
| T01 | `tests/unit/test_eligibility.py`、`test_regression_edges.py`、集成 quorum；B01a/B01b 探针 PASS | PASS |
| T02 | `tests/unit/test_config_resolution.py`（显式>ARENA_CONFIG>repo_local>默认；无效显式不回退；default_config 纯函数） | PASS |
| T03 | `tests/unit/test_preflight.py`（check-only 默认阻断且不写；`--repair` 锁+备份+原子写+回读；B03 探针） | PASS |
| T04 | `runner.start_run` 三层 `model_evidence`（requested/configured/observed）；未知=null+reason；Document E2E 实测 claude 信封 `stepfun/step-5[1m]`，其余 `cli_envelope_not_exposed` | PASS（按实际观测记录，不伪造） |
| T05 | `tests/unit/test_process.py`、`test_regression_edges.test_cancel_rejects_pid_identity_mismatch`、`test_slot_ops`；清理不确定→INTERRUPTED/cleanup_uncertain，不可验收 | PASS |
| T06 | `test_runner.test_wait_timeout_does_not_cancel`；A04 会话/重连 | PASS |
| T07 | `test_judge_packet.test_public_slots_stay_stable_from_creation_to_packet`；`quick_rotation_allocation`（catalog 世代）；mapping 仅私有（blind-map 0600） | PASS |
| T08 | `test_schema.test_oversize_summary_rejected_by_max_bytes`/`changed_files_path_escape_rejected`、`test_results.ResultLimitTests`、`test_scheduler.test_oversize_log_is_truncated_with_marker` | PASS |
| T09-Mac | `test_poc_events.TwoProcessTests`（两真实进程 50 事件，seq 无缺口、链完整）；`test_reader_boundary_blocks...`、SIGKILL 释放锁 | PASS |
| T09-Win | 无 Windows 环境 | **BLOCKED** |
| T10 | `test_poc_catalog`（注册幂等/冲突/未注册不调度）、`test_lifecycle_events`（RUN_REGISTERED→QUEUED 顺序） | PASS |
| T11 | `test_poc_events` torn-tail（备份 fsync+截断+RECOVERY_RECORDED）、`test_doctor_recovery`（完整行损坏 fail-closed） | PASS |
| T12 | `test_poc_catalog.IntentTests`（intent 无 result=INTERRUPTED_UNKNOWN/不重发）；run_existing 记录 EXTERNAL_INTENT/RESULT | PASS |
| T13 | `test_poc_catalog` tombstone 终态/重注册拒绝/路径越界/symlink 逃逸；`scan_runs` 未注册残留告警 | PASS |
| T14-Mac | `test_poc_projection`（删库重建等价、STALE、INDEX_REBUILDING、并发重建串行）、`doctor --rebuild-index` 实测 | PASS |
| T14-Win | 无 Windows 环境 | **BLOCKED** |
| T15 | `test_poc_telemetry`（1 万条无 fsync/无 seq；丢失不影响发现；8MiB 截断 marker）；runner 写 TELEMETRY_SUMMARY | PASS |
| T16 | `tests/unit/runtime/test_state.py`；生命周期非法边/终态不可重开/Blind 不可逆 | PASS |
| T17 | `test_slot_ops.test_replay_one_slot_creates_new_attempt_and_preserves_old`（旧 attempt previous-view 保留、新 attempt、quorum 2）；冻结后拒绝 | PASS |
| T18 | `test_slot_ops.test_cancel_one_slot_leaves_other_running`（幂等、其他槽继续、cleanup 身份校验） | PASS |
| T19 | `test_web_api.test_sse_replays_public_events_only`（Last-Event-ID、公共事件、无身份/路径、遥测无 id） | PASS |
| T20 | `test_web_api`（候选投影无身份/路径）、`test_web_pages`（无 innerHTML/eval、CSP、静态白名单、handles 不露路径） | PASS |
| T21 | `test_web_api.test_pending_candidates_verdict_and_blind_gate`（未冻结 reveal 409）；`test_judge_packet` 哈希门禁 | PASS |
| T22 | `test_web_api` exchange（128-bit/60s/单次/回放 409/Origin 403/Cookie 属性/fragment 拒绝）、`test_poc_auth` 并发恰一成功 | PASS |
| T23 | `test_web_api.test_mutation_requires_csrf_origin_and_authorized_run` + `test_run_scoped_get_authorization_matrix`（跨会话 run 读取与 mutation 均 403 RUN_UNAUTHORIZED；未认证 401；实例绑定见 `test_poc_auth`） | PASS |
| T24 | `test_web_api.test_host_origin_and_unknown_paths`（Host 403、CSRF 403、路径 404、artifact 404）、`test_web_pages` CSP | PASS |
| T25 | 任务页静态结构 + `POST /api/v1/runs`（同一 Runner/422 缺输入/Deep 拒绝/handle 授权）实测；浏览器级 smoke 见下 | PASS |
| T26 | 评审页结构 + `candidates`/`verdict` API（匿名、pending、真实评分 null、缺席槽不显示） | PASS |
| T27 | 历史页结构 + `GET /runs`（index MISSING→提示；rebuild 后 OK，旧 V1 未注册残留显式告警） | PASS |
| T28 | 中文/窄屏/键盘/长文本 + 三页可操作：真实浏览器（Chrome+Playwright，launchd 服务）完成会话 boot（fragment 清除、`/api/v1/session` 200+CSRF）；中文可读、`中文 输入 样例` handle、600 字长文本、错误 `MISSING_TASK`（role=alert）可见、Tab 聚焦导航+Enter 激活、375px 无横向溢出、状态 badge 带文字；任务页创建 run `20261203-110904-cf40238f`、历史页索引正常 2 行、评审页匿名槽 A 无身份+冻结后裁决可见；证据/截图见 `browser-smoke/README.md` 与 4 张 PNG | PASS |
| T29 | `tests/e2e/test_cli_compat.py`（start/status/wait/verify/freeze/reveal/doctor 全 CLI；无 Web 依赖） | PASS |
| T30 | 真实 Mac 四 CLI：Document `20261203-095746-e830cd6d`（3/4 valid，PASS_WITH_NOTES，赢家 C=opencode）；Build `20261203-100329-2cf29caf`（2/4 valid，PASS，赢家 D=opencode；claude 因 `tests.commands[0]` 非字符串 schema 排除）；两 run 事件链 38 条 valid、catalog 注册、blind_compromised=false；Web HTTP smoke 通过（index/static/session 401/exchange cookie/run status/candidates/history OK） | PASS（记录真实降级） |
| T31 | 本机无 Windows 环境 | **BLOCKED**（不用 mock/Linux 冒充） |
| T32 | `tests/e2e/test_install_rollback.py`：只读 doctor 零写入、legacy 只读、重建不改事件 hash、HOME 不被写；**GA-002 版本化 fixture**：安装 v1.5.0（code-a）→真实 start/wait→升级 v1.5.1（code-b）后追加权威事件→回滚 v1.5.0，断言旧字节前缀 hash 不变、升级后追加保留、status/rebuild 不回写、HOME 无全局写入 | PASS |
| T33 | Review/Deep/融合/严格隔离/多格式未实现 | DEFERRED（不声称通过） |

## T30 真实运行细节

| Run | 类型 | 有效 | 状态 | 揭盲映射 | 赢家 | 备注 |
|---|---|---|---|---|---|---|
| `20261203-095746-e830cd6d` | Document | 3/4 | PASS_WITH_NOTES | B=codex, C=opencode, D=claude | opencode (95) | agy FAILED：本机认证等待超时（`Waiting for authentication (timeout 60s)`），按规则不自动重试；证据保留 |
| `20261203-100329-2cf29caf` | Build | 2/4 | PASS | B=codex, D=opencode | opencode (92) | agy FAILED（独立验收 FAILED）；claude SUCCESS 但 `tests.commands[0]` 非字符串 → schema 排除；两者均非正式候选 |

模型观测（三层证据的实际观测层）：Document/Build 两场仅 claude 运行时信封暴露 `stepfun/step-5[1m]` / `firstParty`；codex/agy/opencode 为 `cli_envelope_not_exposed`，未观测即不声称。配置层未写死模型 ID；未修改 Magpie/CLI 全局配置（E2E 配置仅添加绝对命令路径，用于本 harness PATH 解析）。

## 浏览器级 Web smoke（T28/T30，Chrome + Playwright，真实会话 boot）

已完成（GA-001 关闭）：`launchctl submit` 启动真实服务进程（worktree root，真实 runs 数据），Playwright 在 60s 码窗口内导航，交换码→会话成功，fragment 清除进入 `#/task`。浏览器内实测：中文标题/导航、`中文 输入 样例` handle、600 字长文本保留、`MISSING_TASK` 错误 role=alert 可见、Tab 首焦导航链接 + Enter 激活评审链接、375px 无横向溢出、状态 badge 含文字；任务页表单创建 run `20261203-110904-cf40238f`（fake CLI，AWAITING_JUDGE、JUDGING、SEALED、单候选 DEGRADED），历史页索引正常显示 2 行，评审页匿名槽 A 无身份泄漏、CLI 冻结后裁决可见。另：未授权会话打开他 run 评审被 403 RUN_UNAUTHORIZED（GA-004 授权门生效，页面显式报错而非静默）。截图与 JSON 证据见 `browser-smoke/README.md`、`task.png`、`task-narrow.png`、`history.png`、`review.png`。

环境说明：沙箱会暂停 Bash 工具派生的后台进程，故服务改用 launchd 真实进程；产品代码未为验收做特殊改动。

## 平台/范围声明

- Linux：未验证，不声称通过。
- Windows：T09-Win/T14-Win/T31 BLOCKED（无环境）。
- npm 质量门：Node/npm 缺失，A05 采用无构建前端；不声明 npm lint/typecheck/build 通过。
