# G0 关闭方案（APPROVE_WITH_FIXES，10×P1 + 1×P2）

日期：2026-12-03 · 审核模型 `magpie/group/reviewer` · 主开发 `magpie/group/free-first`（不同模型，独立性成立）
原始裁定：APPROVE_WITH_FIXES，无 P0。以下逐条关闭后 G0 = CLOSED，P01–P04 方可开始。

## P1-01 T09–T32 完整文件级计划 + 模块路径统一

统一 canonical 路径（以 03-implementation-design.md:22 为准，traceability.md 原 `arena/events.py` 等作废）：

- `scripts/arena/runtime/events.py` — append/read/recover（hash 链、伴生锁、读边界）
- `scripts/arena/runtime/locks.py` — companion lock（.write.lock、短读锁、全局锁）
- `scripts/arena/runtime/state.py` — Run/Attempt/DeliveryVersion/BlindState 转换与 guard
- `scripts/arena/runtime/attempts.py` — attempt 生命周期、replay、进程身份/intent
- `scripts/arena/runtime/recovery.py` — 恢复扫描、tombstone、残留处置
- `scripts/arena/runtime/telemetry.py` — 高频遥测分轨（独立文件，不进主链）
- `scripts/arena/storage/catalog.py` — catalog stream 注册/tombstone/Quick 轮换
- `scripts/arena/storage/projection.py` — SQLite 派生索引 + rebuild
- `scripts/arena/web/{app,auth,views,sse}.py` — 本地 Web（stdlib http.server，无框架依赖）
- `scripts/arena/eligibility.py`、`scripts/arena/model_evidence.py`、`scripts/arena/config.py`（resolve_config）
- `schemas/event.schema.json`、`schemas/config.schema.json`、`schemas/api.schema.json`（新增任务）
- `tests/unit/runtime/`、`tests/unit/storage/`、`tests/unit/web/`、`tests/security/`、`tests/e2e/`

T09–T32 文件级任务表（RED→GREEN、依赖）见 plan/task-plan.md（本文件体系第四节指针，实际内容在 plan-task-details.md）。

## P1-02 probe 与契约对齐（已修）

- B04 probe 已修正：读 `runtime["workers"]` 中 worker_id==claude 的真实记录（原读错误顶层键导致假证据）。修复后重跑仍 8/8 RED，脚本 SHA-256 `a70f8f82988d4c0ca1cc99aafa950efc5cea2bae76f35b249271ebd2e4418c98`。
- B02 验收改为入口级：T02 实现 `resolve_config(explicit_path, env_var_name, repo_local_path, strict)`，`default_config()` 保持纯函数（默认值不变）；入口级测试覆盖显式/环境/本地/默认/无效显式（无效 → ConfigError）。probe 保持现状作为现状证据。

## P1-03 资格函数覆盖第三处

Scheduler 改造（不删现有负例）：
- `WorkerResult` 只保留原始事实：status/reason/returncode/cleanup_verified/observed_concurrency/elapsed；`eligible` property 删除。
- 资格唯一函数 `scripts/arena/eligibility.py: worker_eligible(...)` 输入：status、schema_valid、verification_status、cleanup_verified、integrity_ok、workspace_type、independent_acceptance；输出 `{eligible, reasons[], verification}`。
- 缺失字段默认：verification_status 缺省 = NOT_VERIFIED（保守不合格），cleanup_verified 缺省 = False，integrity 缺省 False；Build 时独立验收非 PASSED 一票否决。
- scheduler 测试迁移：test_scheduler.py 的 eligible 断言改为 fact 断言（BLOCKED 仍 status=BLOCKED），资格负例转移到 eligibility 测试与集成测试。

## P1-04 有界 I/O

- 读：result.json 与 worker 日志以 `read_limit` 分块读（默认 8 MiB），超限即拒绝（JSON 解析前），截断 JSON 永不 valid；日志尾读 64 KiB。
- 写：scheduler stdout/stderr 写入侧累计字节超 log_limit（默认 10 MiB）→ 停止写入并追加 truncation marker（文件尾），保留字节与原始计数进事件。
- Schema 增补：maxBytes/maxProperties、changed_files 与 evidence relative_path 同一路径策略（拒绝绝对/`.`/`..` 越界）、max depth。
- 负例：截断 JSON 不得 valid、日志文件不超限、超限输出可安全结束。

## P1-05 Quick 轮换持久化契约（catalog 级）

- catalog stream 新增 `QUICK_ROTATION_ALLOCATED` 事件：payload = {rotation_generation_id, worker_pair:[id_a,id_b], allocation_key}，全局锁下分配；同一 allocation_key 重试幂等返回原分配；崩溃后重放 catalog 重建当前世代。
- run 引用世代：SLOT_ASSIGNED payload 增加 `rotation_ref`；旧世代缺失时按 allocation_key 重放判定。
- 测试：分配幂等、崩溃窗口重放、跨 run 不重复组合、run 引用世代可查。

## P1-06 冻结状态机 transition/guard 表

（写入 plan/state-machines.md，摘要如下，正表见该文件）

- Run：CREATED→PREFLIGHT（guard: 配置有效）→INPUT_FROZEN（guard: hash 完整）→QUEUED（guard: catalog 已注册 RUN_REGISTERED）→RUNNING→CANDIDATES_FROZEN→VERIFYING→JUDGING→VERDICT_FROZEN→COMPLETED；活跃态→BLOCKED/FAILED/CANCELLED/INTERRUPTED 依具体 guard+reason；终态不重开（含终态 cancel 仅幂等返回已终态）。
- Attempt：PENDING→STARTING→RUNNING→SUCCEEDED|FAILED|BLOCKED|TIMEOUT|CANCELLED|INTERRUPTED；终态不可覆盖；replay 新建 attempt 同 slot；CANDIDATES_FROZEN 后 replay=409 FROZEN_ATTEMPT。
- DeliveryVersion（骨架）：DRAFT→SYNTHESIZING(可跳过)→VALIDATING→READY→AWAITING_APPROVAL(按需)→DELIVERED；失败边 BLOCKED/FAILED/CANCELLED。
- BlindState：SEALED→REVEALED（仅 VERDICT_FROZEN + hash 校验）/COMPROMISED（不可逆）；SEALED 后任何要求揭盲的请求 409。
- legacy `AWAITING_JUDGE` 作为公共兼容视图映射进 JUDGING，不写 legacy 事件。

## P1-07 冻结阈值（G1 前，PoC 只允许记录校准证据不得为通过负例改值）

| 字段 | 值 | 单位/规则 |
|---|---|---|
| log_limit_bytes | 10×2²⁰（10 MiB） | 单 worker stdout/stderr 文件；超限截断+marker |
| result_limit_bytes | 8×2²⁰（8 MiB） | result.json 读限；超限拒绝、不 valid |
| log_tail_bytes | 64×2¹⁰ | 内存尾读 |
| heartbeat_interval_seconds | 5 | attempt 租约心跳 |
| lock_timeout_seconds（短读锁） | 10 | 读边界获取超时→错误 |
| lock_timeout_seconds（写锁） | 30 | append/注册超时→错误 |
| telemetry_retention | 24h 或 8 MiB 滚动 | 高频遥测落盘上限 |
| session_ttl_seconds | 3600 | Web 会话 |
| exchange_ttl_seconds | 60 | 一次性交换码（契约固定） |
| input_max_bytes/files | 沿用现有 1 GiB/2000 | 不变 |

config/agents.example.json 增补上述字段（默认值=冻结值）。

## P1-08 T09/T14 双平台拆分

- T09 → T09-Mac（本机双进程并发 append/读验证）、T09-Win（无环境 BLOCKED，禁止 mock 冒充）；T14 同样拆分。
- gate-matrix.md、preflight.md 同步：Windows 子项无环境时 BLOCKED，不阻塞其余 Gate A 验收项（除 Windows 项自身）。
- 实现按平台接口隔离 + 单元测试覆盖 Windows 分支；真机证据待环境。

## P1-09 P04 前最小 OpenAPI/JSON Schema

- plan/api-contract.md：path 前缀统一 `/api/v1`；POST /session/exchange（code≥128bit、60s、单次、fragment 清除、Cookie HttpOnly/SameSite=Strict/Path=/、实例名校验、Origin/Host 校验）；POST /runs（input_handle/config_ref 注册 API：CLI `doctor --register-input <path>` 注册受控 handle，持久引用、撤销、越界拒绝）；CSRF token 签发=登录响应返回 + 每 mutation 校验；run A 会话访问 run B 拒绝；422/401/403/404/409/413/503 reason code 表冻结。

## P1-10 A05 前端工具链阻断处置

- 外部阻断记录：本机无 Node/npm、无安装授权。
- 处置选择（记录在案）：A05 走**无构建前端**——Python 标准库 `http.server` 直接服务静态 HTML/CSS/JS（原生 ES2020，无 npm 依赖、无框架），质量门=Python 侧视图/认证/SSE 单元测试 + 内容安全负例（XSS/身份泄漏）+ CSP/no-store；不宣称 npm lint/typecheck/build 通过。若后续用户授权安装锁定工具链，再补 npm 质量门；此前 T25–T28 的"前端质量"以等价测试门验收。

## P2-01 证据与措修正

- evidence-index.md：traceability.md 已产出（更新措辞），补齐 probe 命令/HEAD/脚本 SHA/exit code/输出绑定。
- progress.md Phase B-a/B-b"自动推进"：**裁定维持自动推进**——用户当前全周期 Goal 明确"完成 Gate A 内部验收后，自动进入 Phase B-a"，覆盖 Phase A 旧 README 的"完成后停止"措辞；冲突记录于 decisions.md D10。

## 关闭顺序

1. 本方案落盘（本文件）→ 2. plan-task-details.md / state-machines.md / api-contract.md 三份契约文件 → 3. 更新 gate-matrix/preflight/evidence-index/progress/decisions → 4. 提交 → 5. G0 = CLOSED → P01 开始 PoC。
