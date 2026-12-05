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
