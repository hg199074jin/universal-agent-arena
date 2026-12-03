# 状态机转换与 Guard 冻结表（Phase A，P1-06）

实现：`scripts/arena/runtime/state.py` 唯一转换入口；每条转换 = (from, to, guard, reason_code)。非法边一律 409 STATE_CONFLICT（API）或 StateError（内部）。expected_version = 对应权威流 last_seq。idempotency_key 同 payload → 200 已提交；不同 payload → 409 IDEMPOTENCY_CONFLICT。

## Run

| # | from | to | guard | reason_code |
|---|---|---|---|---|
| R1 | CREATED | PREFLIGHT | config 校验通过（显式配置错误不在此重算，配置已进门） | CONFIG_INVALID |
| R2 | CREATED | BLOCKED | 配置无效/输入注册失败 | CONFIG_BLOCKED / INPUT_BLOCKED |
| R3 | PREFLIGHT | INPUT_FROZEN | task/input hash 冻结完整；model_expectations report 通过或未启用 | INPUT_INTEGRITY |
| R4 | PREFLIGHT | BLOCKED | preflight check-only 报 mismatch 且未授权 repair | PREFLIGHT_MISMATCH |
| R5 | INPUT_FROZEN | QUEUED | catalog RUN_REGISTERED durable（全局锁、注册事件已提交） | REGISTRATION_PENDING |
| R6 | INPUT_FROZEN | BLOCKED | 输入限额/symlink/hash 变化 | INPUT_LIMIT |
| R7 | QUEUED | RUNNING | 首个 attempt STARTING 持久化 | — |
| R8 | RUNNING | CANDIDATES_FROZEN | 全部 attempt 终态且快照 hash 校验完成 | SNAPSHOT_INTEGRITY |
| R9 | CANDIDATES_FROZEN | VERIFYING | finalize 已提交（资格函数已算） | ELIGIBILITY_PENDING |
| R10 | VERIFYING | JUDGING | quorum ≥1（0 → FAILED_NO_VALID_CANDIDATE） | QUORUM_ZERO |
| R11 | JUDGING | VERDICT_FROZEN | freeze 事件+packet/verdict/scorecard/blind-map hash 校验 | FREEZE_HASH |
| R12 | VERDICT_FROZEN | COMPLETED | reveal 事件已提交（或显式保持揭盲前终态 COMPLETED_SEALED） | REVEAL_PENDING |
| R13 | 任一活跃态 | BLOCKED | 工作区/进程身份不明 | INTERRUPTED→BLOCKED（恢复后） |
| R14 | 任一活跃态 | INTERRUPTED | runner 心跳丢失/PID+start token 失配 | HEARTBEAT_LOST |
| R15 | 任一活跃态 | FAILED | 不可恢复错误（quorum 0 等） | RUN_FAILED |
| R16 | 任一活跃态 | CANCELLED | 取消意图持久化+进程树清理确认 | CANCEL_IN_PROGRESS→CANCELLED |
| R17 | 终态 | 任意 | **拒绝** | STATE_TERMINAL |
| — | （legacy 公共视图） | AWAITING_JUDGE | VERDICT_FROZEN 的兼容投影 | legacy_state 字段，不写事件 |

## Attempt

| # | from | to | guard | reason_code |
|---|---|---|---|---|
| A1 | PENDING | STARTING | 同 slot 无活跃 attempt；run 处于 QUEUED/RUNNING/CANDIDATES_FROZEN 前 | SLOT_BUSY |
| A2 | STARTING | RUNNING | 进程启动成功（PID+start token 记录） | SPAWN_FAILED |
| A3 | RUNNING | SUCCEEDED | returncode=0 且 cleanup_verified 且业务 schema valid 且完整性（资格函数） | CLEANUP_UNCERTAIN |
| A4 | RUNNING | FAILED | 非零退出/JSON/schema 无效 | EXIT_NONZERO / SCHEMA_INVALID |
| A5 | RUNNING | BLOCKED | WAITING/认证/权限拒绝（adapter 分类） | ADAPTER_BLOCKED |
| A6 | RUNNING | TIMEOUT | 超时且进程树清理确认 | CLEANUP_UNCERTAIN |
| A7 | RUNNING | CANCELLED | 单槽取消意图+清理确认 | CLEANUP_UNCERTAIN |
| A8 | RUNNING | INTERRUPTED | 心跳丢失且无法确认结果（intent 已提交无 result） | INTENT_UNKNOWN |
| A9 | 终态 | 任意 | **拒绝**；replay 创建新 attempt（新 attempt_id、attempt_no+1、retry_of 引用） | STATE_TERMINAL |
| A10 | CANDIDATES_FROZEN 后 | — | **replay 拒绝** | ATTEMPT_FROZEN |

## DeliveryVersion（骨架，仅 reducer/fixture）

DRAFT → SYNTHESIZING（可跳过直连 VALIDATING）→ VALIDATING → READY → AWAITING_APPROVAL（按需）→ DELIVERED；
失败边：BLOCKED / FAILED / CANCELLED；superseded 为追加事件不改 Run。不实现合成/导出器/人工改判 UI。

## BlindState

| from | to | guard | reason_code |
|---|---|---|---|
| SEALED | REVEALED | Run=VERDICT_FROZEN 且 freeze 记录 hash 复算通过 | REVEAL_UNFROZEN / HASH_MISMATCH |
| SEALED | COMPROMISED | 任意（检测到身份泄漏等） | — |
| REVEALED / COMPROMISED | 任意 | **不可逆，拒绝** | BLIND_IRREVERSIBLE |

## 事件 → 状态映射（公开投影去重键）

WORKER_* / SLOT_ASSIGNED → run_state 快照事件；telemetry kind 独立流无 seq。

## Phase B-a 守卫增量（D17，冻结）

| # | from | to | guard | reason_code |
|---|---|---|---|---|
| R11a | JUDGING（strategy=review） | VERDICT_FROZEN | REVIEW_COMPLETED + rubric/baseline/checks hash 绑定 + 无确定性 veto；缺复核拒绝 | REVIEW_INCOMPLETE / DETERMINISTIC_FAILURE |
| D1 | Delivery DRAFT | SYNTHESIZING/VALIDATING | 仅已裁定主张；盲态合成默认 | — |
| D2 | Delivery VALIDATING | READY | validation_status=passed（结构/hash/一致性）；unresolved 保留并在交付报告中列明，不阻断 | DELIVERY_INCOMPLETE |
| D3 | Delivery READY | DELIVERED | 无审批要求时直接交付；配置要求审批时经 AWAITING_APPROVAL 且 approval_ref 有效 | APPROVAL_STALE |
| DEC1 | Decision（独立追加） | — | 不改 Run 状态；base_version 过期 → 409 BASE_SUPERSEDED；旧审批失效 | — |

### R11b（BB02）：Run `JUDGING`→`VERDICT_FROZEN` 在 Deep 模式下增加仲裁前置

- `strategy=review` 且 `review_depth=Deep`：freeze 前必须有完成的 Deep 评审（REVIEW flow 记录 `manifest.review.completed`）且仲裁已记录（`ARBITRATION_RECORDED`）。
- 缺 Deep 完成/仲裁 → 409 `REVIEW_INCOMPLETE`/`ARBITRATION_PENDING`，与 R11a 一致的 fail-closed。
- Race 模式不受影响；Standard review 维持 R11a。
