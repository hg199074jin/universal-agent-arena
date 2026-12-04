# A01.2 B01–B09 RED 核查与 T01–T32 文件级追踪

日期：2026-12-03 · 分支：`feat/arena-v3-program` @ `a393ec9`（G0 证据绑定的 HEAD；A01 交付后提交 `62b634a`）· 基线：`2a441d3`
复现脚本：`docs/validation/program/red-probes/b-red-probes.py`（SHA-256 `a70f8f82988d4c0ca1cc99aafa950efc5cea2bae76f35b249271ebd2e4418c98`，`PYTHONPATH=scripts python3 …`，8/8 RED，exit 0）

## 一、RED 核查结果（本轮实测，非推测）

| ID | RED 证据（实测） | 结论 | 派发 |
|---|---|---|---|
| B01a | Build 工位 SUCCESS+schema valid+**verification_status=NOT_VERIFIED** → `finalize_results` 置 `eligible=True` | **证实**：results.py 独立重算资格，未把 NOT_VERIFIED/清理失败纳入 | A02/T01 |
| B01b | 工位 SUCCESS+schema valid+**cleanup_verified=false** → `eligible=True` | **证实**：资格判定分散在 scheduler/runner/results 三处，清理失败可被合法 JSON 洗白 | A02/T01 |
| B02 | `ARENA_CONFIG` 指向 max_concurrency=2 的文件，`default_config()` 仍返回 4 | **证实**：显式 > 环境 > repo 本地配置 > 默认的优先级未实现 | A02/T02 |
| B03 | 默认 preflight 把临时 CODEX_HOME 的 `model` 由 old 改为 new-model | **证实**：自动修复全局配置，需改默认 check-only + 显式授权 repair | A02/T03 |
| B04 | 跑完真实 fake-agent run，`worker-runtime.json` 无 requested/configured/observed 三层字段 | **证实**：模型证据只有 CLI 信封片段，三层未分离 | A02/T04 |
| B05 | 150KB stdout 被完整读入内存（`read_text` 全量） | **证实**：日志无界读入；截断仅取尾部，读取无界 | A02/T05/T18 |
| B06 | 同一 run：claude 创建槽 B，裁判包 blind-map 槽 A | **证实**：progress-map 与 blind-map 两次独立 shuffle，匿名槽不稳定 | A02/T07 |
| B07 | 文本证据核验（V1 现状） | **延后**：多格式锚点/L1–L2 属 B-a/L3–L4 属 B-b；A 只保留文本证据+快照完整性 | 后续阶段 |
| B08a | 2MB summary 通过 schema；`changed_files=["../../etc/passwd"]` 通过 | **证实（A 范围）**：结果体积/路径限制缺失；快照完整性已有（既有测试覆盖） | A02/T08 |
| B08b | 严格 held-out 验收分配 | **延后**：B-b 可选 | B-b |
| B09 | 环境项：Mac 两模式历史验收未在本 worktree 复跑；Windows 本机无环境 | Mac 复跑属 A06/T30；**Windows T31 本机无环境 → BLOCKED（不降标准）** | A06/T30/T31 |

## 二、B01–B09 → T01–T32 派发矩阵（节选，详见 backlog.md）

| 缺陷 | 修复落点（T） | 依赖 |
|---|---|---|
| B01 | T01 单一资格函数 + Build 门禁 | schema/results/runner |
| B02 | T02 配置优先级与来源记录 | config.py、arena.py、web |
| B03 | T03 check-only 默认 + `--repair` 授权路径 | preflight.py |
| B04 | T04 requested/configured/observed 三层 | runner/adapters/judge_packet |
| B05 | T05 进程树/心跳/残留扫描 + 有界日志 | process/scheduler/runner |
| B06 | T07 冻结稳定 public slot + 私有映射 + 轮换持久化 | manifest/judge_packet/config |
| B08a | T08 体积/路径/日志限额 + hash 完整性 | schema/scheduler/workspaces |
| B09 | T30 Mac E2E 复跑；T31 Windows BLOCKED | A06 |
| R13/R14/R15 | T15/T14/T09–T13 事件日志/索引/锁/恢复 | A03 新模块 |
| R16 + 单槽 | T17–T24 cancel/replay/API/SSE/认证 | A04 新模块 |

## 三、T01–T08 文件级任务（Phase A 首轮 RED→GREEN）

canonical 路径统一（见 g0-closure.md P1-01）：`arena/runtime/*`、`arena/storage/*`、`arena/web/*`；T09–T32 明细见 plan-task-details.md。

- T01 `scripts/arena/eligibility.py`（新）：`worker_eligible(status, schema_valid, verification_status, cleanup_verified, integrity_ok, workspace_type, independent_acceptance)` → `{eligible, reasons[], verification}`。**三处判定全收口**：scheduler `WorkerResult.eligible` 属性删除（只留原始事实）、runner.py、results.py 全部改调它；Build 无独立验收 verification_status≠PASSED ⇒ 永不合格；缺字段保守默认（verification_status 缺省 NOT_VERIFIED、cleanup_verified 缺省 False）。RED：B01a/B01b（GREEN 后必须 false）。
- T02 `scripts/arena/config.py`+`arena.py`：`resolve_config(explicit, env_var=ARENA_CONFIG, repo_local=root/config/agents.local.json)`，记录 `config_source`；显式无效 → ConfigError 退出码 2，不静默回退。RED：B02。
- T03 `scripts/arena/preflight.py`：`run_model_preflight(config, repair=False)`；默认只读报告；`repair=True` 需锁+时间戳备份+原子写+回读校验； Magpie 永不触碰。RED：B03。
- T04 `scripts/arena/runner.py（实现并入 runner；model_expectations 在 manifest 校验）`（新）：attempt 记录 requested（配置/argv）、configured（preflight 报告）、observed（CLI 信封/回执，仅可关联时）；未知=null+reason；匿名投影剔除。RED：B04。
- T05 `scripts/arena/process.py`+`scheduler.py`：PID+启动身份双校验；心跳租约文件；残留扫描 `arena doctor --scan-leftovers`；日志 tail 只读 64KB+写入侧截断标记。RED：B05。
- T06 既有（wait 超时不取消、状态恢复）——保持绿。
- T07 `manifest.py`：创建时冻结 public slot（写入 manifest 与 progress-map，裁判包复用同一映射，裁判阅读顺序另行 shuffle）；Quick 轮换持久化到 run 记录。RED：B06。
- T08 `schema.py`：`maxBytes/maxProperties`、changed_files 与 evidence relative_path 同一路径策略（拒绝绝对/越界）、max depth；scheduler 写入截断+marker（有界 I/O 见 g0-closure.md P1-04）。RED：B08a。
- T09–T16 A03：`runtime/events.py`（追加式 hash 链+伴生锁+恢复）、`runtime/locks.py`、`runtime/state.py`、`runtime/attempts.py`、`runtime/recovery.py`、`runtime/telemetry.py`、`storage/catalog.py`、`storage/projection.py`（SQLite 派生+rebuild）+ `schemas/event.schema.json`。RED：PoC P01/P02/P03 后逐条 TDD；T09/T14 拆 Mac/Win 子项（Windows 无环境 BLOCKED）。
- T17–T24 A04：`web/{app,auth,views,sse}.py`（/api/v1、SSE、一次性交换码、BlindState 门禁）+ CLI `doctor --register-input`、`cancel --slot`、`replay`；API 契约见 api-contract.md。RED：PoC P04 后逐条 TDD。
- T25–T28 A05：三页 Web（创建/评审/历史）；无构建前端（本机无 Node/npm，A05 处置见 g0-closure.md P1-10）；T29 CLI-only 兼容回归。
- T30 Mac E2E 复跑（真实四 CLI，合成材料）；T31 Windows BLOCKED（无环境）；T32 install/rollback。

## 四、验收矩阵（Phase A 汇总）

T00 基线 ✅（126 OK）→ A01.2 RED 8/8 证实 → G0 独立预审 → G1 PoC → A02–A06 全绿 → Gate A。
Gate 通过条件：T00–T32 全绿或合法 BLOCKED（仅 T31）；无未关闭 P0/P1；Windows 不降标准。
