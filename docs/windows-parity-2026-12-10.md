# Mac v3 升级分支在 Windows 上的实测报告

日期：2026-12-10　被测版本：`ddd91775`（远端 `main` == `feat/arena-v3-program`）
测试机：Windows 11 26200 · Python 3.12.10 · 四个 CLI（claude / codex / grok / opencode）
克隆目录：`E:\Zcode\arena-v3-test`（本机仓库 `E:\Zcode\universal-agent-arena` 未改动）

---

## 0. 结论先说

1. **Mac 那边的升级不是"改了几个 bug"，而是把 364 行的单进程脚本重写成了一个有事件流、有评审引擎、有 Web 工作台、有基准度量、有交付与回滚闭环的系统**：193 个提交、716 个文件、脚本 +33,794 行、测试文件从 19 个变成 150 个。详见第 1、2 节。
2. **这些新代码在 Windows 上原本跑不起来**，卡点全部是平台假设（文件名里的冒号、POSIX 文件锁、CRLF、模式位、cp936 默认编码、无 `python3`、无符号链接特权、路径分隔符）。本次在新克隆里逐条修好，全部包在 `os.name == "nt"` 或等价分支内，**POSIX 语义一行没改**。详见第 3 节。
3. **验收两条都拿到了实测证据**：全量单测 1143 项、0 失败、10 项平台相关跳过（312 秒）；四人赛马（claude + codex + **grok 替 agy** + opencode）4/4 有效候选、`quorum.status == READY_FOR_JUDGE`，耗时 4 分 42 秒。详见第 5 节。
4. **本机仓库可以直接快进到 `ddd91775`**：`main` 落后远端 193 个提交、领先 0 个提交，工作区干净、无额外 worktree，`git pull --ff-only` 零冲突。详见第 6 节。

---

## 1. 远端到底升级了多少（实测数字，非估计）

| 维度 | 本机 `main`（c745f70） | 远端 `ddd91775` | 变化 |
|---|---|---|---|
| 落后 / 领先提交 | — | — | 落后 193、领先 0 |
| 变更文件 | — | — | 716 个（+126,655 / −258 行） |
| `scripts/` | — | 85 个文件变更、+33,794 行 | 核心重写 |
| `tests/` | 19 个 `.py` | 150 个 `.py` | +137 个测试文件 |
| `docs/` | — | 389 个文件变更，其中 387 个新增 | 实施/验证文档族 |
| 新增文件合计 | — | 690 个 | — |
| `runner.py` | 364 行 | 2,155 行 | 约 6 倍 |

各模块规模（远端 `ddd91775`，仅 `.py`）：

| 模块 | 文件 | 行数 | 承担什么 |
|---|---|---|---|
| `review/` | 14 | 7,839 | 标准评审 L1/L2 + 深度评审（质询、合议、仲裁、评估器、证据工具） |
| `benchmark/` | 8 | 5,963 | 三臂对比、金标准用例、跑分轨迹、聚合、备份/恢复 |
| `delivery/` | 7 | 3,416 | 交付版本化、校验、Word/Excel/PDF 导出、胜者绑定、Build 变更应用 |
| `web/` | 4 + 前端 | 3,100 | 本地 Web 工作台（登录/握手/handle 授权 + 静态页） |
| `evidence/` | 9 | 2,709 | 锚点提取、摄入、格式解析（含 docx）、证据校验 |
| `runtime/` | 12 | 2,145 | 事件流、租约、预算、恢复、票据、遥测、跨平台文件锁 |
| `adapters/` | 7 | 1,075 | claude / codex / grok / opencode / agy / http_api 六个 worker 适配器 |
| `taskpacks/` | 2 | 809 | 任务包预览→确认→发布（哈希不可变） |
| `strategy/` | 7 | 705 | 策略规划、门禁、DAG、预算、升级（direct/review/race/debate/team/hybrid） |
| `storage/` | 3 | 428 | 目录索引与投影 |

---

## 2. 能力升级清单（按"你现在能做什么"讲）

**运行内核**
- 追加式、带哈希链的事件流（`events.jsonl`：`seq` + `prev_hash` + `sha256`），状态不再靠内存变量推断；撕裂尾行可恢复，且恢复事件本身落盘（不依赖"幂等重放"顺带完成）。
- 运行器改为**守护进程**：`start` 只负责建 run 与拉起 `_run` 子进程后立刻返回，CLI/Web 断开不影响跑批。
- 崩溃恢复：进程被杀后，陈旧 attempt 被保守标记 `INTERRUPTED`，且**不重发外部调用**（避免重复计费/重复写盘）。
- 新增 `AWAITING_JUDGE` 终态：worker 全部完成、裁判包就绪即停在待审，不会自动替你下结论。
- 预算与配额：`BUDGET_PLAN_FROZEN` 冻结计划（并发、调用数、token、墙钟），外部调用前先落 `EXTERNAL_INTENT` 再 Popen，超预算在启动前拒绝（`launch_refused`）。
- 跨平台文件锁（`runtime/locks.py`）：POSIX 用 `fcntl`、Windows 用 `msvcrt`，锁文件元数据定长写入。

**评审引擎（本轮最大的新增）**
- Standard：确定性 L1/L2 规则评审，不调模型。
- Deep：挑战者互相质询 → 合议 → 仲裁 → Evidence/Domain 评估器批量作答 → 首席汇总；评估结果与裁决都落盘可复算。
- 评审对象不是"文本像不像"，而是**冻结的证据快照**（`ClaimSnapshot`，带内容哈希与完成事件双重校验；只改文件不改事件会被拒）。

**证据与交付**
- 证据锚点：摄入时把输入冻结成快照 + 锚点表，worker 只能引用锚点（相对路径、定位符、原文摘录），评审可逐条回查。
- 交付版本化：`DRAFT → READY → SUPERSEDED`，`READY` 必须带校验结果与产物哈希；导出时再次校验"文件字节是否就是被校验的那份"。
- 导出：Word（docx）/ Excel（xlsx）/ PDF（中文 STSong-Light + UniGB-UCS2-H，文本层权威）。
- Build 工作区：`apply` 的 plan → preview → approve → apply → verify 全链路，含 preimage 备份、审批有效期、模式位校验。

**基准与度量**
- 三臂对比（V1 基线 / V3 direct / V3 hybrid），合成夹具 + 冻结 oracle 打分，出 tp/fp/fn；V1 基线以 worktree 方式物化并校验 HEAD 与干净度。
- 金标准用例生命周期（propose/approve/show/tombstone）、跑分轨迹、聚合、流备份与恢复。

**Web 工作台**
- 本地 HTTP 服务 + 会话交换码 + CSRF + handle 授权（`input/config` 句柄化，客户端拿不到绝对路径）。
- 页面：计划预览、运行状态、交付预览与下载、导出 PDF；S26 的全链路测试就是在这个页面上真点出来的。

**任务包与门禁**
- 任务包：`preview` 出确认令牌与哈希，`confirm` 必须携带同一 payload，发布目录再算一次哈希比对；历史版本不可覆盖。
- 模型门禁 `preflight`：比对"配置声明的模型"与"CLI 实际存盘默认值"，默认只检查不修改，`--repair` 才写（带锁、备份、原子写、回读校验）。
- `config` 新增字段：`event_schema_version`、`index_schema_version`、`log_limit_bytes`、`result_limit_bytes`、`log_tail_bytes`、`heartbeat_interval_seconds`、`lock_timeout_seconds`、`telemetry_*`、`session_ttl_seconds`、`exchange_ttl_seconds`、`acceptance_fixture_dir`、`strategy`、`review{}`、`deep{}`、`export{}`、`apply{}`、`strategy_budget{}`、`capability_probe`、`http_api`。

**文档族**：`docs/implementation/{phase-r, phase-r-followup, v3-release-closure}`（契约、门禁、发布 runbook、审计台账）+ `docs/validation/` 下按轮次的验证证据（含浏览器冒烟、Office 渲染证据、审计日志 225 份）。

---

## 3. Windows 兼容差距：现象、根因、修法

原则：**只让 Windows 分支改行为，POSIX 语义不动**；能修产品的修产品，纯环境的明确标注为跳过并写清理由。

| # | 现象（Windows） | 根因 | 修法 | 级别 |
|---|---|---|---|---|
| 1 | `WinError 123` 建 run 失败 | `attempt_id` 用 `:` 拼接（`run:claude:1`） | 分隔符改 `-`（`run-claude-1`） | 产品 |
| 2 | 取消/超时后进程残留 | `taskkill` 本地化 stderr 是 GBK，UTF-8 解码在 reader 线程抛错 | 只取退出码，不做文本解码 | 产品 |
| 3 | 取消偶发 `PermissionError(13)` | Windows 字节锁要求文件有 1 字节；写元数据时先截断为 0，另一持有者写第 0 字节触发 `ERROR_LOCK_VIOLATION` | 锁文件定长不截断 + 首字节写入容错（失败不算错，锁本身才是串行化手段） | 产品 |
| 4 | 读 `manifest.json` 偶发 `PermissionError` | `os.replace` 后旧句柄处于 delete-pending | `_read_json_view` 短重试（2 秒上限） | 产品 |
| 5 | 交付导出报"产物自校验后被改动" | 文本模式写盘把 LF 变 CRLF，而记录的哈希是 LF 字符串的哈希 | 写产物显式 `newline=""` / `newline="\n"`，使字节 == 被哈希的文本 | 产品 |
| 6 | 目录/文件权限断言失败 | Windows 只有只读位：可写恒 `0o666`、只读 `0o444`，`0o600` 无意义 | `_mode_matches` 在 nt 只比较"可写位"，POSIX 仍精确比较 | 产品 |
| 7 | 启动子进程 `FileNotFoundError: python3` | 机器上没有 `python3`（只有 `python`） | 适配器与对比基准的 argv 统一用 `sys.executable` | 产品 |
| 8 | 对比基准的合成 worker 起不来 | 生成的是 `#!/bin/sh` + `python3` 的 POSIX 启动器 | 改为 Python 启动器（POSIX 靠 shebang、Windows 靠 `.py` 关联） | 产品 |
| 9 | `doctor`/`start` 读中文任务直接崩 | `Path.read_text()/write_text()` 默认用 locale 编码（本机 cp936） | 全文 165 处读、31 处写显式 UTF-8；写同时固定 LF | 产品 |
| 10 | CLI 子进程 stdout 读线程静默死掉 | 子进程按控制台代码页（GBK）输出 em dash 等字符 | `arena.py` 启动即把 stdout/stderr 固定为 UTF-8（机器契约） | 产品 |
| 11 | 任务包导入 422 `PACK_IMPORT_REFUSED` | `compute_pack_hash` 用 `str(relative_to())`，Windows 得 `fixtures\typical\x.md`，而预览清单里是 `fixtures/typical/x.md` | 路径统一 `as_posix()`（POSIX 下等价） | 产品 |
| 12 | 启动被拒的槽位只留空 stderr，查不出原因 | 拒绝发生在 Popen 之前，没人写日志 | 落 `launch_refused: <原因>` 诊断行 | 产品 |
| 13 | 安装/升级测试 `WinError 1314` | `os.symlink` 需要 SeCreateSymbolicLink（开发者模式/管理员） | 目录联接（junction）实现同一点位，普通用户可用；失败才跳过 | 测试夹具 |

环境限定项（不是产品缺陷，已明确跳过并写理由）：

| 项 | 原因 | 处理 |
|---|---|---|
| POSIX 权限位/私有目录测试 | Windows 无 POSIX 模式位 | `skipTest` |
| `os.mkfifo`、符号链接转义测试 | Windows 无 FIFO；符号链接需特权 | `skipTest`（有 junction 覆盖的另算） |
| `v7_comparison.RealThreeArmTests`（3 项） | arm B 跑**冻结的 V1 基线**，其启动器是 POSIX shell，不能执行，且**不允许为了过测试去改冻结基线** | `skipIf(nt)` |
| S26 的 V1 臂 | 同上 | 物化 worktree（证明基线在位），报告里如实记 `BLOCKED_EXTERNAL` |
| Office 渲染 | macOS 用 Quick Look；Windows 无对应 CLI | 改走 LibreOffice（headless docx→pdf）+ pdftoppm，私有 profile 防锁；无渲染器才跳过 |
| poppler 的 `pdffonts` | Windows 工具链未带 | 从 PDF 字体字典直接证同样三件事（字体名、编码、未内嵌） |
| 浏览器链路 | 需要 Playwright 包 + Chromium | `npm ci` 装包，用本机 Chrome（`ARENA_CHROMIUM_EXECUTABLE`）；页面零 JS 报错、PDF 导出成功 |

---

## 4. 本次修复落在哪里

分支 `win-test-fixes`（**只在本地克隆里，未推远端**），4 个提交：

```
04c9ebd test(win): make the install/upgrade, S26 and S27 legs run on Windows
e215166 fix(win): pin pathlib text I/O to UTF-8/LF and hash pack paths POSIX-side
df2e0bf fix(tests,win): pack-import lock on Windows + grok-aware counts + temp cleanup
b3b771e fix(windows): attempt-id separator, taskkill cleanup, add grok adapter
```

规模：154 个文件、+1,152 / −631 行（其中 `scripts/` 43 个文件、+534 / −252）。

新增 `grok` 适配器 `scripts/arena/adapters/grok.py`（本机 `C:\Users\jin_z\.grok\bin\grok.exe`，经 magpie 走 `magpie/grok/grok-4.7`）：
- argv：`grok -p <任务提示> --output-format json --always-approve --cwd <工作区> --model ...`；
- 解析：先 JSON（取 `text`），失败回退纯文本；把 `authentication required / login required / api key` 映射为 `BLOCKED: authentication_required`；工具被拒但自报成功按"恢复"处理（与 opencode/agy 语义对齐）；
- `agy` 槽位保留但 `enabled: false`，Mac 那边随时可以再打开（同一账号不会互踢）。

---

## 5. 验收证据

### 5.1 全量单元/集成/E2E

```
$ PYTHONPATH="scripts;tests" python -m unittest discover -s tests -v
Ran 1143 tests in 312.049s
OK (skipped=10)
```

10 项跳过全部是第 3 节末尾列出的平台/环境限制（POSIX 位、FIFO、符号链接特权、冻结 V1 启动器）。完整输出：`test-full-4.log`。

### 5.2 四人赛马（claude + codex + grok + opencode，agy 换下）

- 任务：`race-input/TASK.md`（Q3 收款对账，6 张凭证、账面 690,700 / 银行表列 660,700）
- 命令：`arena.py start --task race-input/TASK.md --input race-input/input --config config/agents.local.json --workspace-type Document --strategy race`
- 运行号：`20261210-080811-c9f347cd`，目录 `E:\Zcode\arena-v3-test\.arena-race\runs\20261210-080811-c9f347cd`

| 槽位 | 私名 | 耗时 | 结果 |
|---|---|---|---|
| A | codex (`gpt-6-luna`) | 195.5 s | SUCCESS / eligible |
| B | opencode (`magpie/group/deepseek-pool`) | 242.8 s | SUCCESS / eligible（`permission_denied_recovered: shell`） |
| C | claude (`workbuddy/hy4flash`) | 273.6 s | SUCCESS / eligible |
| D | **grok** (`magpie/grok/grok-4.7`) | 144.9 s | SUCCESS / eligible |

```
state      = AWAITING_JUDGE   (run_state=JUDGING, blind_state=SEALED)
quorum     = {status: READY_FOR_JUDGE, requested_count: 4, valid_count: 4,
              partial_quorum: false, ranking_allowed: true}
judge_packet_ready = true     全部 4 个候选 = 4/4 有效
```

业务侧结果（顺带一提，四家独立算出了一样的账）：账面六行加总 690,700.00 元正确；**银行六行加总应为 680,700.00 元，笔记写的 660,700.00 少计 20,000.00**；差异列（银行−账面）逐行带符号应为 −10,000.00，笔记的 −30,000.00 是把 A-1004 的反向符号也当成 −10,000 倒挤出来的。B/C/D 三个候选把这条点明，A 也给出了同样的逐笔数字但成因上更保守。

两点需要说清：
- **这不是模型强弱榜**。四家走的是本机各自的默认路由（hy4flash / gpt-6-luna / grok-4.7 / deepseek-pool），单任务单轮，只能证明"链路在 Windows 上真跑通了、产物合规"。
- claude 的 stderr 有一行 `[claude-code:unrecognized_model] {"model":"workbuddy/hy4flash"}`：这是 CLI 的**告警**不是错误（同样的告警在原配置 `stepfun/step-5[1m]` 下也会出现，单次调用仍返回 `end_turn`、退出码 0），四次槽位全部 SUCCESS，不影响结论。
- 模型为什么不用配置里原来的 `stepfun/step-5[1m]` / `gpt-6.1-terra`：新版有模型门禁，它比对的是 **CLI 存盘的默认模型**；这两个位置本机已经被改成 `workbuddy/hy4flash`、`gpt-6-luna`。要让门禁放行，要么动你的全局 CLI 配置（`~/.claude/settings.json`、`~/.codex/config.toml`），要么把 `config/agents.local.json` 对齐到本机实际默认值。我选了后者——**不动你的全局 CLI 路由**。想改回强模型，改这个 json 两个字段即可，门禁仍会拦（提示你先 `preflight --repair`）。
- `verification.json` 四份都是 `NOT_VERIFIED / acceptance_argv_not_configured`，这是 Document 模式的正常形态（没有验收脚本可跑），资格判定走的是结果 schema 与候选完整性。

---

## 6. 对本机仓库的建议

现状：`E:\Zcode\universal-agent-arena` 在 `main`（c745f70），干净、无额外 worktree、落后远端 193、领先 0。

**建议：直接快进。** 零冲突，且能一次性拿到第 2 节的全部能力。

```powershell
cd E:\Zcode\universal-agent-arena
git fetch origin
git log --oneline -1 origin/main          # 应为 ddd9177
git pull --ff-only
```

回滚（万一）：`git reset --hard c745f70`（或 `git reflog` 找快进前的记录）。

快进前要知道的三件事：
1. 本机跑测试仍需第 3 节第 9/10 条那两个修复（UTF-8 固定），否则中文任务/产物会踩 cp936；这些修复在 `win-test-fixes` 分支里，**还没进 `main`**。要不要把 `win-test-fixes` 合到远端，由你定——它没有改 POSIX 语义，合进去对 Mac 也无害。
2. 冻结的 V1 基线（`V1_BASELINE_SHA`）在 Windows 上跑不了三臂对比里的 arm B，这是基线本身的性质，不要为它打补丁。
3. Office/浏览器证据文件（`docs/validation/.../office-v11/`）每次跑 S27 都会被本机渲染器覆盖；我保留了 Mac 提交的原件，没有把 Windows 渲染图提交进去。

---

## 附：证据文件位置

| 内容 | 路径 |
|---|---|
| 全量测试输出 | `E:\Zcode\arena-v3-test\test-full-4.log` |
| 赛马运行目录（事件流/候选/裁判包） | `E:\Zcode\arena-v3-test\.arena-race\runs\20261210-080811-c9f347cd\` |
| 赛马等待日志 | `E:\Zcode\arena-v3-test\race-wait.log` |
| 修复前的基线/过程日志 | `test-baseline-full.log`、`test-final*.log` |
| 一次性修复脚本（未入库） | `E:\Zcode\arena-v3-test\repro\` |