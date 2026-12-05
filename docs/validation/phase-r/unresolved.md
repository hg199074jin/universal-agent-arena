# Phase R 未决项

## BLOCKED_EXTERNAL（需操作员授权/真机执行，代码整改不可关闭）

- **真实模型 Deep 评审 probe（R-T26–29 真实项）**：生产链已接通（runner →
  `resolve_judge_evaluator(config.http_api)` → 裁判/挑战者/修正/Chief），协议级与
  runner 级测试均绿；但真实端点与凭据未授权（需 `config.http_api` 的 endpoint_env /
  api_key_env 指向已授权端点；外部 egress 需 `allow_external_egress=true` 明确授权）。
  未做真实模型 probe，不以合成 evaluator 冒充。
- R07 真实 HTTP 端点 probe（协议适配已自动化；真实端点未授权）。
- R12 V1 worktree 对照臂（ARENA_V1_BASELINE 未提供；身份检查已就位，
  提供冻结 worktree 即可执行——HEAD 必须以 2a441d3 开头）。
- R18 浏览器实机 DOM run（本地 Playwright 证据已有；真机 run 未执行）。
- R19 真实验收包执行（准备 PASS，执行 BLOCKED）。
- Windows V3 真机验收（平台不可用，未用 Linux/mock 冒充）。

## 后续工单（轮-3 终审 Minor，既有问题、非 Gate R 阻塞）

- M2 budget.py：持久化 tmp 用共享名 `.tmp`（多进程同目录会互相覆盖写）——
  应改 pid+uuid 唯一名；bool 仍被接受为 int（:74/:80）；非 int 持久化值
  静默丢弃。
- M3 web/app.py:1041-1099 死遗留辅助函数；_confirmed_verified_points 保留
  分叉的 oracle 规则——应删除。
- M5 runner.py:63-64/:100-101 _adapter 重复。
- M6 runner.py:619-620 诊断 append 只捕获 IdempotencyConflict——flag 写入
  时 OSError/LockTimeout 会让状态读取失败；应宽捕获。
- M7 MANIFEST_STATE_MISMATCH 也可能是正常 append-then-save 窗口的记录，
  不是篡改证明——文档口径已修正（final-report.md 准确），勿当篡改报警。
- O1 _run 恢复从不声明 runner 身份（manifest["runner"] 仅 start_run 设置）——
  恢复期轮询会看到死 PID 并误标 INTERRUPTED；无用户可见恢复命令、无覆盖测试。
- O2 cohort 是标签不是过滤器（Web production/track 负载除 cohort 外全同）。
- O3 trend_buckets 无脚本内调用者（R11 趋势仅测试可达）。

## 测试 flake 登记（如实）

- 轮-3 整改期间全量套件两次 1-failure 偶发（2026-12-05），11 次复跑
  （全量 3、integration 4、e2e 4、cli_compat 4）均无法复现，与本仓库已记载的
  e2e 负载型 flake 特征一致（参照 c98c682 治疗记录）。未定位到具体测试名，
  不冒充已修复。

## Phase R follow-up 更新（2026-12-05，不改写上文历史）

- **R07/F-R03 真实 HTTP/模型 probe**：仍未执行（`ARENA_CONFIG` 未设置、无本地授权
  config/endpoint/model）；本地协议 server 与安全/预算链已完成。仍 BLOCKED_EXTERNAL。
- **R12 V1 worktree 对照臂**：本机 clone 含冻结 commit `2a441d38…`；V7 与 S26 已用
  detached clean worktree 实际执行真实 V1 CLI（S26 B 臂 TP3/FP0/FN0），不再是未提供。
- **R18 浏览器实机 run**：已由仓库内 `tests/browser/` Playwright 工程实际执行 exit 0；
  V11 复跑 `browser-v11/run.log` PASS。MCP 手工截图不再是唯一证据。
- **O1 `_run` 恢复身份**：`run_existing` 现在只在通过所有拒绝检查后登记自身 pid/安装
  signal handler；拒绝路径不再劫持调用者进程组，测试有回归断言。
- **O2 cohort 标签非过滤**：V6/S16 已实现 production/track 真实过滤与互斥分母。
- **O3 trend_buckets 无调用者**：V6/S17 已由 profiles/trends/leaderboard 生产消费，
  CLI/Web/export 同口径。
- 新未决与外部阻断以 `docs/validation/phase-r-followup/unresolved.md` 为准。
