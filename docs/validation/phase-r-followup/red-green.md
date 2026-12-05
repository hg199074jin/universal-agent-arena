# Phase R follow-up · RED/GREEN 证据

每项格式：RED（修复前真实失败 + 命令 + 实际输出）→ GREEN（同一业务期望通过 + commit）。

## F-R05a / S10：两个独立 OS 进程争抢最后额度（RED，2026-12-05，基线 b78a032）

**RED 命令**（两个独立 Python 进程，同一 file-backed ledger，planned=1/hard_cap=1，barrier 同步后各 reserve 1）：

```
PYTHONPATH=scripts python3 /tmp/reserve_probe.py /tmp/rt/ledger.json /tmp/rt/bar p1 &
PYTHONPATH=scripts python3 /tmp/reserve_probe.py /tmp/rt/ledger.json /tmp/rt/bar p2 & wait
```

**实际输出（RED）**：

```
p2: RESERVED ok, metrics=1
p2: file={'api_requests': 0, 'cli_invocations': 0, 'logical_stage_calls': 1,
          'reached': ['logical_stage_calls'], 'tokens': 0, 'turns': 0,
          'wall_started_at': 1796431000.164502}
p1: Traceback ... File "/.../arena/review/budget.py", line 130, in _record_locked
    self._persist_locked()
  File ".../arena/review/budget.py", line 96, in _persist_locked
    os.replace(tmp, self._ledger_path)
FileNotFoundError: [Errno 2] No such file or directory: '/tmp/rt/ledger.tmp' -> '/tmp/rt/ledger.json'
```

**判定**：
1. 预算检查在**进程内 `threading.Lock` + 构造时一次性读取**的模型下不成立——两个进程都认为额度可用；`record()` 不在 OS 锁作用域内重读权威状态。
2. 共享 `.tmp` 文件名造成 `os.replace` 竞态（一个进程 rename 了另一个的临时文件），失败以未捕获异常形式逃逸。
3. 业务后果：最后一份额度可能被**双重预留**，且失败不是 fail-closed 的可报告状态。

**期望业务行为（GREEN 目标）**：两个独立进程 barrier 后同时 reserve，**恰好一个成功**（另一个得到明确的拒绝，不是异常），最终账本 `logical_stage_calls == 1`，且两个进程读取的余额一致；伴随 OS 锁与锁内重读，`.tmp` 名唯一。

**关联**：F-R05a、S10–S11、原 R-T23/R-T30；PRD §10.2（reserve/settle 事务）、§04（budget 不是线程内计数器）。

### F-R05a / S10 GREEN（V1 切片）

修复 `scripts/arena/review/budget.py`：
- `record()` 现在在 **`threading.Lock` + 伴生 OS `StreamWriteLock`** 双重临界区内执行，并在锁内
  `_reload_locked()` **重读权威文件**后才判定——两个进程不再基于陈旧快照各自放行。
- `_persist_locked()`：tmp 名带 `pid+uuid`（消除 RED 中的 rename 竞态）、`fsync` 文件与目录、
  失败时清理残留 tmp 后重新抛出。
- 严格类型：非对象账本、bool 冒充 int、非法 metric 类型 → `BudgetError`（fail-closed，绝不静默视为 0）。
- 构造期容忍不可读文件（`_corrupt_reason`），严格检查留到 `record()`，使调用方能用 `BudgetError` 处理。

**GREEN 实测**（同一 RED 命令，修复后）：
```
p1: RESERVED ok, metrics=1
p2: REJECTED logical_stage_calls would exceed the cap 1
p1: file={"...","logical_stage_calls": 1,"reached":["logical_stage_calls"],...}
p2: file={"...","logical_stage_calls": 1,...}   ← 两进程读到同一权威余额
```
最终账本 `logical_stage_calls == 1`；无异常逃逸；无残留 `.tmp`。

**测试**：`tests/unit/review/test_followup_s10_cross_process_budget.py`（5 项）
- 两独立 OS 进程恰一赢家（真实 subprocess，非线程/非同进程两对象）
- 五进程仍恰一赢家
- 损坏账本 fail-closed
- 持久化 bool 被拒
- 无残留临时文件

命令：`PYTHONPATH=scripts python3 -m unittest tests.unit.review.test_followup_s10_cross_process_budget -v` → 5 OK。
**负控制**：移除 OS 锁 + 锁内重读 → 恰一赢家测试变红（已实测）。
**回归**：R06-R09 + phase_c_round2 + bb_deep_review + usage → 56 OK；全量 750 OK / 2 skip。

## F-R14 / S12：权威流 CAS（V1 切片）

**RED**：`events.append` 无 `expected_version`；`lifecycle.transition_run` 在锁外先读
`canonical_state` 再追加——两个独立进程可同时通过 `validate_run_transition` 后各自追加，
产生双重状态迁移（并发的"最后一个写者"胜出而非被拒绝）。

**GREEN 实现**：
- `events.append(..., expected_version=N)`：幂等查找**先于**版本比对（合法重放即使流已推进
  仍返回原记录）；非整型/负/bool 版本拒绝；版本不符抛 `VersionConflict(expected, actual)`，
  且**不追加**。检查与写入在同一 `StreamWriteLock` 内。
- `lifecycle.transition_run`：版本 CAS + 冲突时基于**新权威状态**重新 validate 并重试一次，
  第二次仍冲突则抛出（绝不盲目重试）。

**测试**：`tests/unit/runtime/test_followup_s12_stream_cas.py`（4 项）
- 陈旧版本写冲突且不追加（seq 保持）
- 幂等重放优先于版本漂移（返回原 seq，不追加）
- bool/负数版本拒绝
- **两个真实 OS 进程**同版本并发：恰一个 APPENDED、一个 CONFLICT，最终 seq=3

**负控制**：略去 `expected_version` 传入（等价于旧行为）→ 跨进程测试变红。
命令：`PYTHONPATH=scripts python3 -m unittest tests.unit.runtime.test_followup_s12_stream_cas -v` → 4 OK。
**回归**：gate_a_fixes + state + phase_r_r01 + S12 → 43 OK；全量 754 OK / 2 skips。

## F-R05a / S11：外部调用票据（intent 先于调用、单一结算、未知不重发）

**RED**：worker spawn 在启动**之后**才写 `EXTERNAL_INTENT`，预算在 finalize 才补记；
崩溃可导致"扣了额度无证据"或"有证据无额度"，未知结果也没有"保持预留"的路径。

**GREEN**：新增 `scripts/arena/runtime/tickets.py`
- `reserve_external_call()`：**先**在共享账本 reserve（跨进程 OS 锁内重读），**再**写
  durable `EXTERNAL_INTENT`（operation_id / stage / kind / request_sha256 / reserved /
  deadline_utc / config_fingerprint）。两步都在调用方发出请求之前完成。
- 若 intent 写入失败：因**可以证明请求从未发出**，`ledger.release()` 安全退回（唯一合法释放场景）。
- `settle_external_call()`：只允许一次 `EXTERNAL_RESULT`；status ∈ success/known_failure/unknown；
  记录 observed_model / usage / response_sha256 / error_class。**unknown 保留预留**，不退。
- 幂等：同 operation_id 且同 request hash → 返回 `is_replay=True` 与既有结算状态，**不重复预留**；
  同 operation_id 但不同 request → `TicketError`。
- `BudgetLedger.release()` 新增：仅在可证明未发出时使用，带"不得超额释放"守卫。

**测试**：`tests/unit/runtime/test_followup_s11_external_tickets.py`（8 项）——intent 先于结算且已扣账、
单一结算、unknown 不退、重放不重复扣、同 op 异请求拒绝、超额时无 intent、intent 失败退还、
非法 status 拒绝。命令 → 8 OK。**回归**：全量 **762 OK / 0 fail / 2 skips**。
