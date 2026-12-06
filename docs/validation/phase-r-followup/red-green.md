# Phase R follow-up · RED/GREEN 证据

每项格式：RED（修复前真实失败 + 命令 + 实际输出）→ GREEN（同一业务期望通过 + commit）。

## F-R05a / S10：两个独立 OS 进程争抢最后额度（RED，2026-12-05，基线 b78a032）

**RED 命令**（两个独立 Python 进程，同一 file-backed ledger，planned=1/hard_cap=1，barrier 同步后各 reserve 1）：

```
PYTHONPATH=scripts python3 <TMP>/reserve_probe.py <TMP>/rt/ledger.json <TMP>/rt/bar p1 &
PYTHONPATH=scripts python3 <TMP>/reserve_probe.py <TMP>/rt/ledger.json <TMP>/rt/bar p2 & wait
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
FileNotFoundError: [Errno 2] No such file or directory: '<TMP>/rt/ledger.tmp' -> '<TMP>/rt/ledger.json'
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

## F-R03 / S04–S06：真实 HTTP 协议、tool loop、intent 先于请求（V2 切片）

**RED 事实（b78a032，读码确认）**：OpenAI 路径把整个 messages 再 `json.dumps` 成单条 user
字符串；Anthropic 用 `Bearer` 而非 `x-api-key`/`anthropic-version`；usage 只读 header；
`model=configured` 冒充 observed；无 tool loop；`max_output_bytes` 恰好读上限（截断被当成功）；
audit 在请求之后才写；provider 未识别时默认 openai。

**GREEN 实现**（`scripts/arena/adapters/http_api.py`）：
- `HttpApiConfig.from_config`：**provider 必须显式**（openai/anthropic），未知 provider 拒绝；
  endpoint 去尾斜杠；`request_url()` 避免 `/v1` 重复拼接。
- `_openai_body` / `_anthropic_body`：真实 message 数组；Anthropic 使用 `system` 字段 +
  content blocks + `max_tokens`。
- `_headers`：OpenAI `Authorization: Bearer`；Anthropic `x-api-key` + `anthropic-version: 2023-06-01`。
- `_send`：读取 `max_output_bytes + 1`，超限**拒绝**（不静默截断）。
- `_extract_text(..., with_tool_calls=True)`：解析 OpenAI `tool_calls[]` 与 Anthropic
  `tool_use` blocks。
- `_classify_usage(headers, bytes, data)`：**body usage 优先**（`prompt_tokens/completion_tokens`
  或 `input_tokens/output_tokens`），observed model 来自响应 `model`，缺失即 null。
- `judge()`：每轮（含 tool 续轮）经 `reserve_external_call` 先落 durable intent 再发送；
  每次结算一次；HTTPError → `known_failure`；传输异常 → `unknown`（保留预留、不重试）；
  非 JSON/非对象 → `known_failure`；usage 跨轮累加。

**测试**：`tests/security/test_followup_s04_s06_http_protocol.py`（10 项，真实 loopback server
捕获线上字节）——OpenAI 真实消息数组、Anthropic 头与 system、`/v1` 不重复、tool 第二轮真实请求
与结果回送、usage 累加 12、无 executor 拒绝、超限拒绝、429 known_failure 且只请求一次、
非 JSON 拒绝、**server 收到请求前 intent 已落盘**、未知 provider 拒绝。
命令 → 10 OK。**回归**：http_adapter + r08_real_review + r04 → 41 OK；全量 **772 OK / 2 skips**。

## F-R01 / F-R02 / S01–S03：内容型基线与真实 Standard Review（V3 切片）

**RED 事实（b78a032，读码 + 实跑确认）**：`baseline.py` 只写 `baseline_hash`/`candidate_hash`
等哈希，**没有任何业务内容**——没有 verified_facts、没有金额、没有 evidence_refs，`freeze_baseline`
根本不读输入快照；`judge_packet.freeze_verdict` 只检查 manifest 里的布尔值，所以"基线已冻结"可以
是空壳。`evidence.py` 的 `run_review` 全程本地确定性打分，**没有任何一次真实 evaluator 调用**，
却把 `completed=True` 写进报告——"Standard Review 已完成"从未经过模型。§12 要求的 5,000 重复支付、
165 超额、C04 资料限制都无法从产物中复现。

**GREEN 实现**：

- `scripts/arena/review/baseline.py`（重写，schema v2）
  - `_derive_contract_terms`：仅从合同类文件解析 C0x 合同额与"仅应付一次"标记（中英标记词）。
  - `_derive_payments`：按列别名映射 CSV（id/date/contract/invoice/amount/payment_status）。
  - `_derive_facts`：同合同+同发票被支付 ≥2 次且 `payable_once` → 重复支付事实（Decimal 差额）；
    否则按 `check_decimal_total` 算合同上限超额。C02 同金额但不同合同/发票 → 不判重复（FP-X1 不成立）。
  - `_derive_risks`：C04 无审批记录 → `risk_hypotheses`，措辞固定为"不足以认定实际未经审批"
    （FP-X2 不成立）。
  - `derive_baseline`：只读冻结输入，返回 `content_status`（`complete` 或 `incomplete:<原因>`）；
    模型输出只能进 `proposed_facts`（`unverified`），永不成为 `verified_facts`。
  - `freeze_baseline`：`_atomic`（唯一 tmp 名 + fsync + os.replace），篡改守卫，schema_version=2。
- `scripts/arena/review/evidence.py`（重写）
  - `_frozen_eligible_candidates`：只取 manifest 中 `eligible=True` 且流里 `RESULT_FROZEN` 的候选
    （当前 attempt），不再 glob 全部输出。
  - 稳定 claim id = `public_slot:finding_id`，绝不用陈述文本做 key。
  - `run_evidence_judge`：确定性引用解析单独标注 `deterministic_evidence`，**不冒充** AI 角色。
  - `run_review`：必须有一次真实 `evidence_domain` 调用，携带 rubric 实际内容与匿名 claim；
    覆盖不全、答案不可用、无 evaluator、规则预算超限 → `REVIEW_INCOMPLETE`；
    "引用存在≠支持"：模型说 `supported` 但其引用被拒（未知 anchor 或确定性 L2 不符）→
    `unsupported_citations` 阻断完成。
- `scripts/arena/runner.py`：`_freeze_shared_baseline` 在任何裁判看到候选前冻结共享基线；
  Standard review 复用**同一个 run 级 ledger**，`resolve_judge_evaluator` 真实解析 evaluator，
  报告写入 manifest 与 `REVIEW_COMPLETED` 事件（含 reason/rubric_hash/evaluator_source）。
- `scripts/arena/judge_packet.py`：`freeze_verdict` 重读产物而非信任布尔值——`review/report.json`
  必须存在、可解析、`completed`、`evaluator_source` 非空、无 `uncovered_claims`，且基线
  `schema_version>=2` 且 `content_status` 不以 `incomplete:no_frozen_evidence` 开头。
- `scripts/arena/review/deep.py`：Stage 3 复用 `load_baseline`（candidate_hash 一致时）或
  以真实 rubric 重新冻结，修正原先 `rubric_hash=policy_hash` 的错误绑定。

**业务结果（真实调用链，非断言构造）**：合成材料经真实 `ingest_snapshot` 生成 anchor，
`derive_baseline` 得出重复支付 `5000.00`（P001+P002，C01/INV001）、合同超额 `165.00`
（C05 5,835 vs P006 6,000），C04 仅风险且措辞为"不足以认定"，C02 不产生任何重复事实；
所有 `evidence_refs` 均为真实 anchor，所有 check 均 L2 verified。

**测试**：
- `tests/unit/review/test_followup_v3_baseline_standard.py`（13 项，新增）：真实 5000/165 事实、
  C04 是资料限制而非"确定未审批"、两候选共享同一基线且基线不来自候选、无快照 → incomplete
  而非空通过、模型提议永不成为已验证事实；Standard Review 的 rubric 内容与权重送达 evaluator、
  无 evaluator → incomplete 且 freeze 被拒（REVIEW_INCOMPLETE）、答案不可用、claim 未覆盖、
  断链引用（`B:F-9`）被拒、不合格候选被排除、坏 claim 形状被拒；
  `NoAdapterFreezeChainTests` 用**真实子进程 runner + fake CLI + 无 adapter** 跑完整链，
  断言 AWAITING_JUDGE、review incomplete、`rank is None`、基线含 `5000.00`/`165.00`、
  `evaluator_source == "none"`。
- 既有契约测试按新契约更新（旧断言编码的是缺陷行为）：`test_evidence.py` 期望
  `deterministic_evidence` 标签；`test_review_flow.py` 期望无 evaluator 时 incomplete 且
  `rank is None`；`test_deep_review_flow.py` 的 artifacts 夹具补齐 schema v2 基线与 report。

**回归**：全量 **789 tests / 0 fail / 2 skips**（`PYTHONPATH=scripts python3 -m unittest
discover -s tests -t .`，224s）。

## F-R05b / V3：读路径 liveness 探测杀死健康 run（真实竞态，全量 suite 暴露）

**RED 事实**：V3 全量跑出 `tests/e2e/test_cli_compat` 由 `AWAITING_JUDGE` 变成 `INTERRUPTED`。
12 次高压复现 1 次命中，事件链末尾为 `... REVIEW_COMPLETED → MANIFEST_STATE_MISMATCH →
RUN_STATE_CHANGED`。根因不是测试抖动：`refresh_run_state` **先**由事件流派生状态、**后**探测
runner 是否存活。读者若持有中途快照（view=RUNNING），而生产者在两步之间已跑完整个 run
（流已到 JUDGING）并退出，则"runner 已死"这一真实观察被错误套用到"仍在 RUNNING"的陈旧结论上，
提交 `JUDGING → INTERRUPTED`（状态机合法边），**永久摧毁一个已产出、正等待操作员的 run**。

**GREEN 实现**（`scripts/arena/runner.py`）：探测存活**先于**判定；仅当 runner 已死时重读
manifest 视图（此时无人再写，快照稳定），再以**派生状态**判定：只有
`_ORPHANABLE_STATES = {QUEUED, RUNNING, CANDIDATES_FROZEN, VERIFYING}` 才是"生产者未完成的工作"；
JUDGING/VERDICT_FROZEN 表示产物已交付、等待操作员，**不得**被 liveness 探测孤儿化。视图必须
仍为 RUNNING/STARTING 才进入孤儿判定，从而排除 pid 尚未写入的 QUEUED 窗口（"没启动"≠"死了"）。

**测试**：`tests/unit/runtime/test_reader_liveness_race.py`（4 项，新增）——陈旧读者不得中断
已产出 run；生产者死在活跃工作中**仍**必须 fail-closed 为 INTERRUPTED；存活 runner 永不中断；
终态 run 永不中断。RED 验证：把恢复块临时还原为旧顺序 → `test_stale_reader_never_interrupts_a_produced_run`
失败（`'INTERRUPTED' == 'INTERRUPTED'`）；恢复修复 → 4 OK。

**回归**：全量 **789 OK / 0 fail / 2 skips**；`tests/e2e/test_cli_compat` 连跑 3 次全绿；
40/60 次高压复现 0 次误中断。

## V4 / S07–S09：ClaimSnapshot 链、合法评分集、报告正文（真实业务内容）

**RED 事实**（`d8431d8` 时代代码，读后写入）：`deep.py` 从不物化 ClaimSnapshot，而是用
`_load_claims` 直接 glob `workers/*/result.json`——裁判评的"候选"就是原始 worker 输出，正是
10-core-contracts §4 禁止的回退。`_consolidated_correction` 的 `new_candidate_hash` 由**修正
记录**（旧 hash + action + 陈述）算出，从不写修订后的 claim 集：所谓 V2 是一张便条的哈希，
下游读不到被修正的主张。`judge_review` 只要带 `score_source` 就接受**任意** `scores`——
`{"accuracy": 2.0}` 是合法评分，`{"accuracy": True}` / NaN / 未知维度从不被拒。
`synthesis.build_delivery` 输出 `- **{claim_id}**: included — {reason}`：整篇正文只有 claim id
和操作员理由，金额、期间、陈述、证据从未进入文档，且 `_candidate_claims` 又 glob 了一次 workers。
`export.export_delivery` 读 `claim["statement"]/claim["amount"]`——`build_delivery` 从不产出
`amount`，于是 Word/Excel/PDF 每列渲染为空。

**GREEN 实现**：

- `scripts/arena/review/claims.py`（新增）：`snapshot_v1` / `snapshot_v2` / `load_snapshot` /
  `latest_snapshot`。稳定 id `public_slot:finding_id`（旧 schema 的 `claim_id` 作兼容映射并记录
  `legacy_claim_id`）；每条 claim 携带 `input_snapshot_hash`/`rubric_hash`/`baseline_hash`；
  引用经 L1 解析 + L2 `check_accuracy` 复验，绑定 `file_id/locator_payload/content_hash/
  excerpt_or_value/check_status/check_id`（不是 anchor id 集合）；`snapshot_sha256` 是**语义内容
  哈希**（排除自哈希/时间戳），`load_snapshot` 复算并拒绝被篡改或半写的文件；V1 不可变，V2 以
  `previous_sha256` 绑定 V1 且是**完整内容快照**。新主张必须"引用真的支持它"：anchor 可解析
  但摘录不在原文中 → `unresolved` + `refused` 理由，绝不静默接受。review 自己引入的主张归
  `CORRECTION_SLOT="review"` 所有——不得伪造给从未提出它的候选。
- `scripts/arena/review/deep.py`：Stage 1 物化 V1，其后**所有**阶段读快照、不再 glob workers；
  challenger / correction / judge / chief 的请求都携带 `snapshot_id` + `snapshot_sha256` +
  该快照的 claims。`_consolidated_correction` 返回 `(correction, v2)`，撤回按**位置**解析到
  全部断言该位置的 claim（同一错误被四个候选提出时四份一起撤回，否则同一错误会换个 slot 存活），
  新增主张经 `snapshot_v2` 复验后才算 accepted，未被支持者记入 `verification_refused`；
  `old/new_candidate_hash` 即 V1/V2 的内容哈希。`_load_claims` / `_first_round_refs` /
  `_candidate_hash` 改为**显式墓碑**：陈旧调用者得到明确错误，而不是静默评原始 worker 输出。
- `scripts/arena/review/baseline.py`：`validate_scores` + `ScoreError`——每维齐全、无未知维度、
  有限非 bool、0–100，`weighted_total = Σ(score×weight)/100`；单维 `{"accuracy": 80}` 不是评分集，
  抛错即"缺一位裁判"，绝不修补成部分评分。`judge_review` 记录 `rubric_dimensions` /
  `weighted_total` / `snapshot_sha256`，并对真实 run（基线带 `rubric_hash`）强制按冻结 rubric 校验。
- `scripts/arena/delivery/synthesis.py`：`build_delivery` 读**已复核快照**（V2 优先），正文逐条给出
  陈述、金额/期间/对象、证据 anchor + 定位 + **原文摘录**、限制、建议，`decision.reason` 单独
  标注为复核理由；撤回的主张即便操作员接受过也不进正文，只在 `review_log` 标注；`snapshot_sha256`
  绑定交付所依据的快照；无复核阶段的 run（direct/race/hybrid）以同一确定性 normalizer 物化 V1，
  `snapshot_source` 如实说明来源。`_candidate_claims` 的 workers glob 删除。
- `scripts/arena/delivery/export.py`：金额回退 `amount_decimal`；新增 evidence 列（anchor + 定位 +
  有界摘录）与 limitations/recommendation 列；Word/Excel/PDF 共用同一列定义。
- `scripts/arena/web/app.py`：`GET /runs/{id}/review` 新增 `claim_snapshot`（含 hash 与 `verified`），
  被篡改的快照只返回 `verified: false` + error，绝不当作已复核内容投影。

**业务结果（真实调用链）**：合成 6 行 ledger + 合同 + 付款确认，经真实 `ingest_snapshot` 生成
anchor；四候选（A 载 O1+错误主张 X，B/C/D 重复 X 制造错误多数）→ V1 五条 claim（X 出现 4 次，
`status=proposed`）→ 质疑者以 P003/C02 反证 → 修正撤回 **全部 4 份 X** 并新增
`review:NEW-1 = C05 实付 6000.00 超出上限 5835.00 共 165.00`（P006 真实 anchor，L2 verified）→
V2 内容哈希 `e48eeeab…`，`previous_sha256 == V1`，X 不在任何 accepted 事实中 → 四位裁判各得
5 维评分（`weighted_total 78.5`）→ chief 依 anchor 裁决 → 交付正文含 `5000.00`/`165.00` 与
`P001`/`P002`/`P006` 原始行文本，Word/Excel 解析同样含这些值。

**测试**：`tests/unit/review/test_followup_v4_deep_delivery.py`（12 项，新增）——V1 物化且可按哈希
重读、V2 撤回 X 且只接受经复验的新主张、无关 anchor 与未知 anchor 的新主张被拒、裁判/修正收到的是
快照而非 worker glob（含 V2 哈希绑定）、单维/NaN/bool/未知维度/越界评分被拒而完整评分被接受、
交付正文含陈述/金额/证据、Markdown 正文引用真实来源行、撤回主张绝不复活。
`tests/security/test_web_deep_review.py::test_review_payload_exposes_the_verified_claim_snapshot`
（新增）——Web 投影带 hash 且篡改后 `verified=false`。

**修复过程中发现并修掉的真实缺陷**：

1. `_frozen_eligible_candidates` 的 `legacy_glob` 回退把 **worker 名字当 slot**，于是
   `claude:F-1` 直接进了裁判/质疑者的 prompt——候选身份泄漏。改为按名字序分配 A/B/C…，
   manifest 路径也删掉 `slot_by_worker.get(worker_id, worker_id)` 的回退。
2. liveness 判定只看**派生状态**，而 `AWAITING_JUDGE`/`AWAITING_INTEGRATION` 是机器外的兼容态、
   只存在于 manifest 视图：team run 停在集成闸门时派生状态仍是 `VERIFYING`，被误判为孤儿并
   永久中断（`test_six_strategy_e2e` 暴露）。改为同时尊重视图中的操作员闸门态；
   `tests/unit/runtime/test_reader_liveness_race.py::test_operator_gate_state_in_the_view_is_never_interrupted`
   RED 验证：移除该守卫 → `'INTERRUPTED' != 'AWAITING_INTEGRATION'`，恢复 → 绿。
3. `record_dispute` / `arbitrate` 对重复 id 直接抛错，导致同一 run 上重跑 Deep（或评分集被拒后
   重跑）崩溃。改为**按内容幂等**：id 即内容哈希，同内容复用冻结记录，不同内容仍拒绝；
   `arbitrate(version=None)` 追加下一版本，显式版本保持不可变。

**回归**：全量 **809 tests / 0 fail / 2 skips**（`PYTHONPATH=scripts python3 -m unittest discover
-s tests -t .`，226s）；`compileall` scripts+tests OK；`git diff --check` 无空白问题；
`node --check app.js` OK。既有 R04/R08/bb_remediation/synthesis 夹具按新契约更新（旧夹具用单维
评分、旧签名 fake、workers glob 哈希——编码的正是被修掉的行为）。

## V4 收尾 / F6·F10·F13–F20：策略语义、失败关闭边界、评审证据（真实业务内容）

第二批实质整改。每条都先让对应测试在**未改源码**时失败（RED 命令与真实输出见下），再改实现，
再确认同一测试转绿；`git stash` 只回退源码、保留测试，以证明失败来自缺陷而非夹具。

### F6 — winner/fusion 只改标签（10 §5「不能仅改 strategy 标签」）

**RED**：`test_winner_delivers_only_the_winning_slot` —— winner 交付把**所有**候选的 included 主张
都写进正文；`test_fusion_dedupes_across_candidates` —— 同一主张在四个候选里出现四次，正文出现
四次；无冻结胜出者时 winner 仍照常交付（`AssertionError: RuntimeError not raised`）。

**GREEN**（`scripts/arena/delivery/synthesis.py`）：
- `winner`：无冻结 scorecard 胜出槽位即 `RuntimeError DELIVERY_STRATEGY_UNRESOLVED`——winner 不是
  默认值，而是"必须有一份冻结裁决"的承诺；有胜出者时只保留该槽位主张，其他槽位逐条以
  `status=excluded` + `note` 说明"belongs to slot X, not the winning slot Y"。
- `fusion`：`build_claim_groups` 跨槽位去重成组（归一化 subject/period/unit + 陈述相似度 ≥0.6 +
  anchor 重叠 ≥0.5，且金额不冲突），组内**胜出槽位的副本领衔**，其余记 `corroborated_by` 不再重复列示。
- `strategy_report` 如实报告：胜出槽位、合并组数、`adds_beyond_winner`。融合相对胜出者无额外贡献时
  明写"无（融合内容与胜出者相同，如实说明）"；无冻结胜出者时明写"未冻结胜出者，无法比较"——
  绝不因策略标签而暗示融合有增益。
- 复核阶段自己确立的主张（`review:NEW-1`）以 `strategy_basis="review_correction"` 随 winner 一同交付：
  它是修正带来的真实内容，不隶属于任何候选槽位。

**修复过程中发现并修掉的自身缺陷**：首版 F6 补丁（a）把复核新增主张一并排除，会删掉 12 §B 的
`Y=O2`（C05 6000 vs 上限 5835，超 165）；(b) 没有跨候选去重，融合只是换个标签；(c) 无胜出者时
winner 照单全收。三者均由上述测试直接暴露。

### F16 — `validate_delivery` 从不复核主张证据（"引用存在≠支持"）

**RED**：`test_a_body_claim_quoting_text_the_anchor_lacks_fails` —— 正文行引用 `A1` 但摘录写
"Payment is overdue."（anchor 实为"Payment due within 30 days."），校验仍 `valid: True`。

**GREEN**：`validate_delivery` 对每条 included 主张调用 `_evidence_problems`：至少一条证据引用；
每个 anchor 必须解析；引用摘录必须出现在 `anchor.excerpt_or_value` 中；记录的 `content_hash` 必须与
anchor 一致；至少一条通过。`synthesis` 侧同步降级：复核未验证证据（`status=unresolved` 或只有
`rejected_refs` 而无 `evidence_refs`）的主张即便被操作员接受也转 `unresolved`，理由写明
"the review did not verify this claim's evidence; it is not delivered as a fact"。

### F10 — 候选选择的失败开放边界

**RED**（5 项）：manifest 损坏但目录里有一堆 worker → 全部被当作候选；无 `events.jsonl` 的 run 仍
被评审；manifest 无法枚举 worker 时按 glob 兜底；等等。

**GREEN**（`scripts/arena/review/evidence.py`）：以 `RUN_CREATED` 事件判定"这个流真的创建过"。
`manifest_corrupt` 仅在流确实创建过时成立；裸目录（无 `RUN_CREATED`）仍走 `legacy_glob`；
`stream_absent` / `stream_unreadable` 返回空集合并如实标注来源；每个候选都强制要求 freeze 事件。
**代价**：两个 V4 夹具原本只靠 manifest 标记就期待可评审，按新契约补上 `RESULT_FROZEN` 事件——
这正是被修掉的行为。

### F13 — 决策未绑定快照（操作员的"接受"跟着 claim_id 漂移）

**RED**：`test_a_decision_bound_to_another_snapshot_does_not_deliver` —— 对 V1 某主张 accept 后，
把同 claim_id 的陈述改写并重冻结，交付仍把改写后的内容当作已接受事实。

**GREEN**：`create_decision` 记录 `snapshot_sha256`（经 `review.claims.latest_snapshot` 复算，篡改即抛错）；
`synthesis` 比对决策快照与当前快照，不一致则该主张 `unresolved` + note
"the operator decision was made against snapshot … re-decision is required"，绝不沿用。

### F14 — Deep 跑到一半死掉留下僵尸 JUDGING

**RED**：`test_a_deep_run_that_died_mid_review_is_not_left_a_zombie` —— Standard 记录在 Deep 链
开始**之前**就写了，所以它的存在证明不了 Deep 完成；孤儿探测看到"已有 review"便永不中断，run
永远停在 JUDGING（freeze 又拒绝不完整的 Deep）。

**GREEN**（`scripts/arena/runner.py`）：`review_depth == "Deep"` 时以 `manifest.review.deep` 是否
含 `completed` 判定，而非只看 Standard 记录。正向对照
`test_a_finished_deep_run_is_never_interrupted`：诚实声明 incomplete 的 Deep 是**已交付结果**，
仍等操作员处理，不得被中断。

### F15 — 未匹配的撤回被静默丢弃

**RED**：`test_an_unmatched_withdrawal_is_recorded_not_silently_dropped` —— 修正要求撤回一个不存在的
主张，`unmatched_withdrawals` 不存在、无事件、无拒绝理由，看上去像"撤回成功"。

**GREEN**（`scripts/arena/review/deep.py`）：记录 `unmatched_withdrawals`；无匹配时
`rejected_reason = "CORRECTION_WITHDRAWAL_UNMATCHED"` 并发出专用
`CORRECTION_UNMATCHED_WITHDRAWAL` 事件（该分支在 `CORRECTION_RECORDED` 之前返回，所以必须单独发）。

### F17 — legacy `claim_id` 主张从未被评审，且被双重识别

**RED**：`test_a_legacy_claim_id_finding_is_actually_reviewed` —— 只带 `claim_id`（无 `finding_id`）的
finding 在评审侧被跳过；且评审与快照对同一主张给出两个不同 id（`LEGACY-1` vs `A:LEGACY-1`）。

**GREEN**（`scripts/arena/review/evidence.py`）：`_finding_identity` / `_claim_id_for` 委托给
`claims._finding_identity` / `_canonical_claim_id`，两侧对同一主张永远得到同一 id，并记
`legacy_claim_id`。

### F18 — 枚举启发式把两份独立批准当成"漏了 C04"

**RED**：`test_two_separate_approval_notes_are_not_an_enumeration` —— 两行独立批准（各批准一份合同）
被判为"枚举批准清单却漏掉 C04"，凭空造出 3 条假风险（`R-APPROVAL-C03/-C04/-C05`）。

**GREEN**（`scripts/arena/review/baseline.py`）：按来源文件分组批准，只有**同一份文件**批准 ≥2 份
合同才算枚举，`enumeration_anchors` 也只取这些文件的 anchor。两条独立批准不再互相指控。

### F19 — 一次评审可绑定两个不同候选；契约 schema 形同虚设

**RED**（本批最严重的一类，且此前完全不可见）：
```
test_a_review_cannot_be_bound_to_two_different_candidates → AssertionError: ValueError not raised
   （实测可记录 candidate_hash=AAAA… 且 snapshot_sha256=BBBB… 的评审）
test_a_recorded_review_satisfies_its_published_schema
  → SchemaError: $ has additional field: rubric_dimensions
test_a_production_baseline_satisfies_its_published_schema
  → SchemaError: $.candidate_hash must be string   （生产 Deep 路径传 None）
```
根因是三层叠在一起：`judge_review` 把同一个哈希以两个名字各存一份且分别由调用方传入；两份 schema
用 `additionalProperties: false` 却漏声明写入器真实产出的字段；而仓库**自己的校验器**
`arena.schema._validate` 在 `"type": ["string","null"]` 上直接崩溃（`TypeError: unhashable type: 'list'`），
所以没有任何东西能发现记录与契约已经分叉。

**GREEN**：
- `judge_review`：`candidate_hash` 与 `snapshot_sha256` 是**同一身份**；两者不一致直接
  `ValueError`（"a judge review binds ONE candidate"）；记录只存一次（`candidate_hash`）。
- `scripts/arena/schema.py`：支持类型联合；补 `pattern` / `exclusiveMinimum` / `exclusiveMaximum`
  （仓库 25 份 schema 里真实用到的另外两个关键字），未知关键字仍然拒绝——实现的是**闭合子集**，
  没实现的关键字必须报错而不是被静默忽略（否则只校验懂的部分就叫"通过"）。`relative_path`
  逃逸检查只对**存在的字符串**生效，`null` 不再被误报为逃逸路径。
- `schemas/judge-review.schema.json` / `baseline.schema.json` / `claim.schema.json` /
  `decision.schema.json` / `delivery.schema.json` 改为描述**真实产出**的记录：`candidate_hash` 可为
  null（09 §C 已把候选完整性移出基线）、`decision.snapshot_sha256`（F13 新增）、delivery 的
  `strategy_report`/`body_claims`/`review_log`/`validation`、claim 的 `amount_decimal`/`evidence_refs`
  等。`claim.schema.json` 原描述的是**没有任何代码产出**的规格级实体（`evidence_ids`/`amount`）。
- 新增 `tests/unit/test_contract_schemas.py::EmittedRecordMatchesSchemaTests`：用**生产写入器**
  造出 claim/baseline/judge-review/decision/delivery 记录，逐条对 published schema 校验；外加
  `test_every_shipped_schema_is_usable_by_this_validator` 遍历全部 25 份 schema。

**falsifiability 验证**：`git stash push -- schemas/ scripts/arena/review/baseline.py scripts/arena/review/deep.py`
（保留测试）→ 20 项中 13 项失败；恢复 → 全绿。

### F20 — 非有限值快照导致未捕获 ValueError

**RED**：`test_a_non_finite_snapshot_is_refused_not_a_crash` —— 含 `NaN` 的 snapshot 让
`json.dumps(..., allow_nan=False)` 抛裸 `ValueError`。
**GREEN**（`scripts/arena/review/claims.py`）：`load_snapshot` 捕获 `ValueError/TypeError` →
`ClaimSnapshotError("snapshot v{n} is not canonically hashable (…)")`，是**拒绝**而不是崩溃。

### 顺带修掉的真实测试缺陷：CAS 竞态测试的夹具前提

全量 suite 间歇性出现 `[409, 409] != [201, 409]`（`test_concurrent_same_version_mutation_applies_once`）。
不是"良性乱序"：`[409, 409]` 意味着**两个写者都没成功**。根因是 `_expected_version` 取事件流最大
seq，而该 run 的 fake agent 仍在**活跃写入**，GET 到 race 之间版本合法前进，于是两个写者都基于过期
版本被正确拒绝。CAS 无错，是测试假设了"静止的 run"。

改为重试直到真正观察到同一版本上的竞争：`count(201) > 1` 立刻失败；`STATE_CONFLICT` 立刻失败
（不空转）；20 次仍未观察到一次成功的 CAS 也失败。**falsifiability 验证**：把 `_check_version`
的比较改成恒真后，该测试**第一次尝试**即报
`both writers applied at version 8: [(201, {'version': 1}), (201, {'version': 2})]`——重试没有削弱它。
连续 8 次单跑 OK。

### F9 — Web 主张面板仍 glob `workers/*/result.json`（显式延后到 V9）

`_claims_payload`（`scripts/arena/web/app.py:737`）仍直接遍历 `workers/*/result.json`，把**未评审**的
worker findings 当作主张面板内容投影，`app.js:438` 真实消费该端点。这与 10 §4「评审读快照、不 glob
workers」相冲突。**本轮不修**，理由：该端点属于 V9「证据+交付 Web」切片（claims/preview/review/
decision/renderEvidence/renderDelivery/export/download 整体交付），单独改这一个端点会让面板
一半读快照一半读 glob，比现状更危险。**V9 必须以 ClaimSnapshot 为唯一来源并补浏览器实测**。
记录在此，不作为已完成项。

### 回归

全量 **856 tests / 0 fail / 2 skips**（`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`，
229s）。`compileall` scripts+tests OK；`git diff --check` 干净；`node --check app.js` OK。

## V5 / S13–S14：作用域隔离与真实 Build winner binding（F-R15 / F-R16）

### S14 / F-R16 — `winner-binding.json` 没有生产写者（本轮修复）

**RED 事实**：`grep -rn "winner-binding" scripts/` **只命中 `web/app.py` 的读者**（`:1442`），
整个仓库没有任何写者。也就是说：Build run 可以冻结出 winner，却无法产出 plan；
Web plan 端点读的是一份只能手工捏造的文件——正是 S14 明文禁止的
"不能手工 fixture 写文件充当 E2E"。04-wp2-security §27 的原话是"确认 winner-binding.json
是否有生产写者；若没有，补真实绑定产物"，答案是没有。

**GREEN**：
- 新增 `scripts/arena/delivery/winner_binding.py`：从 run **已经冻结**的产物派生绑定，不发明任何内容——
  `judge/scorecard.json`（哪个槽位胜出）→ `blind-map.json`（槽位→worker）→
  `workers/<worker>/diff.patch`（该 worker 的真实 diff）→ `worker-runtime.json`（候选切出的
  base commit）。**只用胜出者的 diff**：输家的工作绝不出现在 patches 里，因为 apply 真的会写文件。
- 接进真实 freeze 路径（`judge_packet.freeze_verdict`，即 `arena.py freeze-verdict` 调的同一个函数）：
  冻结时立即产出绑定，并把结果写进 `VERDICT_FROZEN` 事件（`apply_binding.status` =
  `written` / `not_applicable`（Document run）/ `unavailable`（附真实原因））。
- CLI `arena.py apply --mode plan` 在未手传 `--files/--patch` 时**优先消费冻结绑定**，并用
  `base_head` 作为 `expected_head`；手写 plan 的老路径保持不变。

**修复过程中发现并修掉的自身设计错误（两次）**：
1. 首版把 unified diff 直接塞进 `patches[path]`。`apply_plan` 是**整文件写入**，不是 patch 应用——
   实测 `AssertionError: 'diff --git a/module.py …' != 'VALUE = 2\n'`：文件会被写成一坨 diff 文本。
   改为从 `workers/<worker>/snapshot/`（评审与验收真正打分的冻结候选树）读取**改后内容**，
   diff 只用来确定**哪些文件**变了。
2. 删除型变更被当作空 patch，会留下一个空文件并报告成功。改为显式拒绝：
   "the winning candidate deletes files, which this apply path cannot express"。
   同理，没有文件头的二进制 diff 不再被当成"无变更"，而是明确报错。

**真实链路验证**（`tests/integration/test_winner_binding.py`，15 项）：
- 冻结一个真实 Build winner → 绑定出现，`files=["module.py"]`、`patches` 是文件内容、`base_head` 正确；
- `freeze_verdict` 端到端（不是直接调 helper）：事件里 `apply_binding.status == "written"`；
- Document run → `not_applicable` 且**不写**绑定文件；缺 diff → 仍冻结（verdict 是评审结论）但
  状态 `unavailable` 且说明原因；
- 输家槽位的文件不出现在绑定里；
- **完整 CLI 链**：冻结绑定 → `--mode plan`（不手传任何 diff）→ `approve` → `apply` → `verify`，
  且 apply 落在**独立 clone**（隔离目标），源仓库保持 `VALUE = 1` 不变；
- 手写 `--files/--patch` 的旧路径仍可用。

**falsifiability**：把 `binding_status = _produce_apply_binding(run)` 换成常量后，10 项里 4 项失败
（`- not_applied / + written`）；恢复 → 全绿。

### S13 — 作用域隔离与合法 Document 写

已由既有 `tests/security/*` 覆盖（scoped A 不能读 B 的列表/统计/原文/下载；合法 full/granted
Document 写可执行，只读负例不破坏）。本轮未改动该路径，**未重新实测浏览器端**——浏览器端
七页真实操作属于 V10 验收，届时以实际点击补证。这里只声明：本轮没有削弱任何只读隔离。

### Web 写拒绝

`web/app.py:1419` 在**任何 plan 记账之前**对 `approve`/`apply` 返回 `403 CLI_ONLY`，因此下面
`mode == "apply"` 的分支不可达；既有测试 `test_phase_r_r03:132`、
`test_web_deep_review:384/517/526` 已断言该拒绝。

### 回归

全量 **871 tests / 0 fail / 2 skips**（231s）。

---

## c48996a 独立复核的整改（P1/P2/P3）与 V6（S15）

复核结论为 **NEEDS_REVISION**。复核者无 shell，因此其全部结论均为"读代码"；下面每一条都由我在
本机**执行复现**后才动手，未采纳任何未经执行的判断。

### P1 — F19 未闭合：schema 与真实记录仍有 4 处漂移（复核正确，我先前的声明过度）

用复核给出的探针在真实 `build_delivery` 输出上运行，**4 条全部复现**：

```
0 A:F-1 included SCHEMA ERROR: $.claims[0].amount must be ['number', 'null']
1 A:F-2 withdrawn SCHEMA ERROR: $.claims[1].status must be one of ['included','excluded','unresolved']
2 NOPE-1 unresolved SCHEMA ERROR: $.claims[2] missing required field: statement
A:F-2 withdrawn SCHEMA ERROR: $ has additional field: withdrawn_reason
```

- `amount` 被写成**十进制字符串**（`claims._decimal` 对任何非空输入返回 str），而 schema 声明
  `number`。钱必须是精确十进制、不能是 float——**错的是 schema，不是代码**，故改 schema。
- `withdrawn` 是真实状态（复核撤回 / 首席驳回），schema enum 缺它。
- 决策指向未知 claim id 时，未解析行缺 `statement`。这里选择**改生产者**补 `"statement": None`
  而不是放宽契约：缺 statement 的交付行对读者不可读，null 才是诚实值。
- V2 撤回 claim 带 `withdrawn_reason`，而 `claim.schema.json` 是 `additionalProperties:false`。
  撤回理由必须可审计（否则行悄悄消失），故在 schema 中显式声明。

修后同一探针 **0 失败**，且整份 delivery 文档也通过校验。这是对"schema 描述真实产出"的
**可执行**证明，而不是文字声明。

### P2 — F20 生产者侧非有限值

执行复现：`{"confidence": NaN}` 的 result 让 `snapshot_v1` 抛裸
`ValueError: Out of range float values are not JSON compliant`（无 claim id、无类型）。
`json.loads` 接受 NaN，且 NaN 与任何边界比较均为 False，所以校验器也放行。两层都修：

- 校验器 `number` 类型现在要求 `math.isfinite`（NaN/Inf 不是 JSON 数字，fail closed）；
- 生产者在捕获时抛 `ClaimSnapshotError` 并**点名 claim**：
  `claim 'A:F' carries a non-finite confidence (nan)`。

### P2 — F6 诚实策略报告的两处不实（先复现，后修）

复现 1：去重时 `B:F-1` 同时留下 `included` 与 `excluded_by_strategy` 两条日志，MD 两行都印。
修：`_exclude_by_strategy` 先**撤回**该 claim 的 `included` 条目再追加排除原因。

复现 2：只有复核修正 `review:NEW-1` 时，winner 与 fusion 正文**完全相同**，但
`adds_beyond_winner: true`、MD 印"额外贡献：review:NEW-1"。修：额外贡献改为"winner 策略
**不会**交付的主张"，修正槽位与胜出槽位同等对待。修后 `adds_beyond_winner: false`，MD 印
"无（融合内容与胜出者相同，如实说明）"。

### P2 — F16 零引用主张炸掉整份交付并烧掉版本号

复现：一条无证据主张 + 一条有证据主张 → `RuntimeError: delivery validation failed`，且
`v1.json` 已落盘、旧版本已被 supersede。两层修：

- 零 `evidence_refs` 的主张与 `unresolved` 主张同等**降级**（这正是该分支的职责）；
- 校验**提前到分配版本之前**（校验只读 claim 行，不需要版本号），失败不再烧版本、不再
  supersede 已批准版本。

修后：无证据主张 → `unresolved`，有证据主张照常交付，`valid: true`，`version: 1`。

### P2 — F13 只剩一半：请求里的 snapshot_sha256 被忽略（陈旧视图顺序）

`POST /runs/{id}/decisions` 忽略请求中的 `snapshot_sha256`。若 V2 在"查看"与"点击"之间落地，
服务端会把接受绑到 V2——正是 F13 的另一个顺序。修：`create_decision` 接受
`expected_snapshot_sha256`，不匹配即 `SNAPSHOT_SUPERSEDED`（409）；CLI 增
`--snapshot-sha256`；Web 传入并回显绑定的 hash。省略该字段的旧调用方行为不变（仍绑定当前
快照），且交付侧继续拒绝 hash 不匹配的决策。

### P2 — F17 旧 claim_id 跨候选冲突

复现：两个候选都用 `claim_id="C1"` → 快照里**两个不同陈述共用一个 id**（`['C1','C1']`）。
按 10 §4 改为恒 `"<slot>:<finding_id>"`，旧值作为兼容映射存 `legacy_claim_id`。

随之而来的真实问题：按旧 id 记录的决策会与规范 id 脱钩。新增 `_apply_legacy_ids`，**仅在
唯一**时才映射（两个候选共用 `C1` 正是 F17 要消除的歧义，11 §1 禁止猜测）。并修正一处我
自己引入的回归：精确 id 的决策**优先**，不被旧 id 映射覆盖（否则会把操作员已改判的
内容复活）——由既有 F13 测试 `test_a_decision_bound_to_another_snapshot_does_not_deliver`
捕获。

### P3

- `winner` 策略下 scorecard 指向**无任何主张的槽位**却照常交付空正文：现拒绝，但只在
  "快照里有主张、却不属于该槽位"时拒绝——空 run（什么都没断言）与"操作员否决了全部胜出
  主张"仍是诚实空正文，不误伤。
- CLI `arena deliver` 对上述拒绝改走 `{"error":…}` / exit 2，不再是 traceback。
- 校验器接受 `additionalProperties` 子 schema 却从不应用：现真正校验（`patches`/`agents`）。

### V6 / S15 — 完整性必须来自显式完成动作（11 §1）

这是本轮真正的设计问题。我先把两条既有测试跑到失败，确认它们**编码的是被取代的规则**：

- `test_rejection_binds_its_own_point` 断言 rejected → `fp=1`；11 §1 明确
  "拒绝某 mapping 只表示映射不成立，不自动产生 FP；确认 false_claim_id 才计"。
- `test_recall_zero_when_complete_eval_misses_all` 断言 `recall=0`，而当时完整性是从
  **点位覆盖推断**的，因此"完整评估无发现"这条规则**根本无法表达**（没有 mapping 可观察）。

11 §1 给出唯一正解：`complete 只能由明确的完成动作产生`。于是新增 `EVALUATION_COMPLETED`
（独立 stream，避免一个文件两种 stream_id）与 `complete_evaluation()`：

- 有 pending / 有未复核点位 / 有未复核预期主张 → **拒绝完成**（"我说完了"不是"做完了"的证据）；
- 完成**必须与映射库对账**：声称已确认却没有 confirmed mapping 支撑 → 拒绝
  （否则完成动作可以凭空制造 TP）；
- 完成的**分母是它自己的 oracle**，不用调用方后来传入的 oracle 计 FN。

由此两条规则同时成立（实测）：
`T1: tp=2 fn=8 recall=0.2`（10 点全复核）、`T2: tp=0 fn=3 recall=0.0`（完整无发现）。

falsifiability：分别关掉"对账"与"完成分母"两处，对应测试各自失败；恢复 → 全绿。

**真实入口**：新增 CLI `arena evaluation`（16 个维度 + oracle/复核/确认/pending + actor/
channel/reason/synthetic），实测：部分复核 exit 2 并说明缺 `O3`；全复核 exit 0；
`history` 得 `tp 2 fn 1 recall 0.667 units 1/1`；伪造完成 exit 2
（`the completion claims points no confirmed mapping supports`）。

`metric_definition_version` 由 `"1.0"` → `"1.1"` 并改为引用模块常量（原先硬编码字符串）：
S15 改的是**语义**，1.0 与 1.1 的数字不可比。

### V6 / S16 — cohort/scope 必须真正过滤（05 §2、11 §1）

**第一层（结构性）**：`cohort` 只是输出标签。`evaluate(root, cohort=...)` 两条路径返回
**完全相同**的数字；更糟的是 `load_catalog_facts` 对 `discover_runs()` 返回的字符串做
`run["run_id"]`，第一次遇到已登记 run 就 `TypeError`——它**从未被任何界面调用过**，
cohort 分离因此长期没有任何事实来源。这正属于"把业务要求简化为结构实现"。

**第二层（对账时发现的真实缺陷）**：为了让 cohort 真正过滤，评测单位的身份必须完整。
11 §1 的 `evaluation_key` 含 `run_id`/`attempt_id`，但聚合与完成对账只用了
`(track, trial, candidate, oracle)`。生产 cohort 没有 trial，于是**所有生产 run 塌缩成
同一个单位**，实测三处后果（改动前，均为执行复现）：

| 现象 | 复现输出 |
| --- | --- |
| 第二个 run 命中同一 point，propose 冲突、发现丢失 | `IdempotencyConflict: idempotency key 'mapping-proposed:mb308c6a44b32741c' already used at seq 1` |
| run-a 的完成可被 run-b 的 confirmed mapping "支撑" | 伪造完成**被接受**；`units` 只有 1 个 `('', '', 'claude', 1, True)` |
| 两次完成互相覆盖 | 4 维 key 下 `completed_evaluations` 只剩 1 |

修法（两处身份必须一致，否则对账与评分会各说各话）：

- `_mapping_id` 纳入 `run_id`/`attempt_id` —— 两个 run 各自命中同一点是**两个独立样本**，
  第二条不得因 id 冲突被丢弃（与 F-R06 加 `candidate` 同一道理）。
- `_unit_key` / `_completions_by_unit` / `complete_evaluation` 的对账单元统一为
  6 维 `(track, trial, run, attempt, candidate, oracle_version)`。
- scope 对完成的过滤补上 `run_id`：原先只查 track/trial，被授权的 scoped 会话**看不到
  自己 run 上的完成**（未发现即完整评估会被整条丢掉）。

Falsifiability（逐项关闭后重跑，均按预期失败，恢复后全绿）：

```
# 身份退回 4 维 + _mapping_id 去掉 run/attempt
ERROR test_two_runs_may_record_the_same_point_and_are_two_units   IdempotencyConflict ...
FAIL  test_a_completion_cannot_borrow_another_runs_mapping        AssertionError: MappingError not raised
FAIL  test_a_scoped_caller_sees_its_own_completion                AssertionError: 0 != 1
(4/4 ProductionUnitIdentityTests 失败)

# 只退回完成侧的 scope 条件
FAIL  test_a_scoped_caller_sees_its_own_completion                AssertionError: 0 != 1
```

（第一轮 falsification 里另两条报 ERROR 而非 FAIL，是我把 key 生成退回 4 维却没退回解包
造成的自伤，不是旧行为的表现——如实记录，不当作旧缺陷证据。）

**真实入口与业务输出**：

- CLI：`arena history --cohort production|track` 走同一 `evaluate`。
- Web：`GET /api/v1/history/metrics` 同一次 `evaluate` 调用两次（两 cohort），session 的
  run 授权集作为 `scope`；`scoped` 标志显式回传。新增安全测试：授权 `run-a` 的会话只看到
  `run-a`（`active_mappings=1`、`counts.runs=0`），不是全量统计。
- Web/CLI 一致性测试改为**对每个 cohort 分别比对**（原先只比 production，控制组数据
  会被两边"一致地"错算）：fixture 是受控 trial，断言 track `tp=1/fp=0`、production
  `tp=0/active_mappings=0`——cohort 是过滤器，不是标签。
- 事实层改用 R01 `canonical_state`（陈旧 manifest 谎报 COMPLETED 会被事件流否决），
  费用未知记 null 而非 0，部分已知不冒充合计；失败/取消 run 留在分母。

**残余假设（如实标注）**：`session.run_ids` 为空的会话按"操作员自身实例会话"处理，
获得整实例视图；只有被授予具体 run 的会话才是 scoped。这是既有鉴权模型（`exchange`
签发的空会话 + `grant_run` 追加授权），本轮未改；Web 仅绑定 loopback。

### 回归

全量 **902 tests / 0 fail / 2 skips**（233s；上一轮 886）。benchmark 101、S16 新增 unit 4
（`ProductionUnitIdentityTests`）+ security 1（scoped session）。

### V6 / S17 — 真实画像/趋势/排名 + 唯一报告入口（05 §3、11 §21）

**三处独立缺陷，全部先复现再修**：

1. **两套评分模型并存**。`metrics.py` 自带 `MetricsInput/snapshot`（1.0 语义：TP 全局去重、
   FP=所有 rejected），与 `aggregation.evaluate`（1.1：按评测单位、FP=确认的错误主张）同时
   存在。同一份数据走两条路会得到不同答案——正是"两个不同业务实现"。
2. **趋势函数只有测试调用**。`trend_buckets` 要求 6 个维度，但 `load_catalog_facts` 从不产出
   `rule_version`/`track_version`/`week`，真实调用永远返回空。
3. **导出把 golden case 当候选**。`backup.export_report` 用"确认的 golden case 数"当 TP，
   把 `human_reviewer` 掩码后**当作 candidate**——既不是脱敏（它改了计算口径），也不是评测。

**修法（单一入口 + 真实事实来源）**：

- `metric_definition_version` 只在 `metrics.py` 定义一次（1.2），`aggregation` 导入它；
  `test_metrics.py::SingleDefinitionTests` 用 `assertIs` 锁死（防止再次出现第二个常量）。
- 删除 1.0 的 `snapshot/precision_recall/agent_profiles/private_leaderboard/track_record_trend/
  recommendation_boundaries` 与只服务它们的测试；保留并真实接入 5 个原语
  （`unique_contribution`、`win_rate`、`attempt_denominators`、`MappingInput`、常量）。
  "小样本不推荐"的规则改由 leaderboard 的 `evaluable_samples` 闸门执行（有测试），
  不再是无人调用的辅助函数。
- 事实来源逐个落地，缺就记 null：
  - `week` ← run 事件流最后一条 `occurred_at`（不是 manifest 时间戳）；
  - `config_fingerprint` ← track trial 的冻结值；生产 run 用**该 run 自己**的
    `model_evidence.observed` + `capability.version` 派生（未暴露 model 时仍可比较 CLI 版本，
    但 profile 标注 unknown 维度，不排名）；
  - `task_family` ← 冻结 golden case（case 定义自己的 family）；
  - `rule_version` ← 冻结的 `review/baseline/baseline.json`（只有 review/debate 才有）；
  - `track_version` ← trial 或 `manifest.trial_ref`；
  - `frozen_verdict` ← `judge/scorecard.json`，**必须**与 `freeze.json.scorecard_sha256`
    哈希一致；`blind_map` 只在 `blind_state=REVEALED` 后读取（未揭示不得反匿名）；
  - 尝试/成功/失败/耗时/token ← run manifest 的 worker 条目（真实 elapsed/usage）。
- **排名闸门**：只在该分组可比较 + 完整评测样本 ≥ 30 + 至少两个可排名候选时给 rank；
  否则 `insufficient_evaluable_samples` / `comparison_dimensions_missing` / `no_peer_in_group`。
  "30 启动 1 有效"因此永远不是一个样本量 30 的排名。
- **趋势桶**：`config_fingerprint/task_family/race_type/workspace_type/strategy/week` 缺一不建桶
  （计入 limitations）；`rule_version/track_version` 是整个群体都没有的来源，按 null 建**独立的**
  未知桶并标注 `unknown_dimensions`（已知值绝不与未知混桶）。
- **墓碑**：05 §1 要求"保留冻结历史证据但排除当前 active 统计或标失效"。`confirmed_oracle_points`
  增 `include_tombstoned`，聚合用"历史 oracle − active oracle"得出失效点集；失效点**不计 TP 也
  不计 FP**——否则撤回一个 case 会把候选已完成的正确工作变成假阳性。
- **报告**：`export_report` 调同一个 `evaluate`，只把 `completion_actor` 换成按报告加盐的别名，
  数字不动；写入前若已有不同内容的报告，**先归档**再写（`reports/archive/`），版本升级或数字
  变化都不再无声覆盖。新增真实 CLI 入口 `arena report export --cohort --out --root`。

**真实数据探针**（v3 worktree 的 3 个真实 E2E run，无任何人工 fixture）：

```
$ arena report export --cohort production --root . --out <TMP>/...
{"metric_definition_version": "1.2", "tp": 0, "fp": 0, "fn": null,
 "evaluable_samples": 0, "profiles": 9, "trends": 0,
 "limitations": ["no trend bucket can be formed: …",
                 "leaderboard rows withheld: comparison_dimensions_missing=9",
                 "cost unknown or partial for 3/3 run(s) — never reported as 0",
                 "no evaluation unit exists: no recall/precision can be claimed"]}
counts: {"runs": 3, "attempts": 9, "trials": 0, "evaluations": 0, "failed": 0, "unknown": 1}
claude  | cfg cfge3c613536 | race Mission | ws Document | runs 1 | dur 82.372s | cost unknown
opencode| cfg cfg75fd3cdda | race Mission | ws Document | runs 1 | dur 290.328s | cost unknown
```

即：真实 run 的 agent 配置、耗时、尝试数被如实列出；没有评测样本所以不报 precision/recall；
成本未知不写 0；排名因比较键缺 `task_family/rule_version/track_version` 而全部 withheld
（生产 run 目前不记录这三项——这是**对操作员可见的缺口**，不是伪造排名）。

**浏览器验证（真实 Web，非静态字符串）**：起 `arena web` → 一次性码换会话 → 点"历史" →
"加载评测指标" → 展开"样本 1"。页面渲染 cohort 卡（TP/FP/FN/分母/覆盖）、Agent 画像表
（比较键、评测/完整、独有贡献、尝试(失败)、耗时/token、成本、正式胜率）、正式排名（含未排名
原因）、趋势桶（周/样本/TP/FP/成本/备注）、限制列表，样本行可展开到 run/case/状态/周/真实性。
截图：`docs/validation/phase-r-followup/s17-history-page.png`。控制台仅 favicon 404。

**浏览器验证抓到一个真实缺陷**：track cohort 的画像里出现了普通生产 run 的 worker——run 富集
pass 扫了整份 catalog。已在 `evaluate` 按 `trial_ref` 划分 cohort 目录（有 trial → controlled，
无 trial → production），并加 `CohortIsolationInProfilesTests` 锁死。

**Falsifiability（逐项关闭后重跑，均按预期失败，恢复后全绿）**：

```
# A 排名闸门改用"永远通过"
FAIL test_thirty_launches_one_valid_sample_is_not_ranked   AssertionError: 2 is not None
# B 去掉 scorecard 与 freeze 的哈希核对
FAIL test_a_tampered_scorecard_is_not_truth                AssertionError: True is not false
# C 失效点集返回空（墓碑点重新计入 FP）
FAIL test_a_tombstoned_point_is_invalidated_not_a_false_positive   AssertionError: 0 != 1
# D 报告直接覆盖（不归档）
FAIL test_a_metric_version_upgrade_archives_the_previous_report    AssertionError: 0 != 1
# E 去掉 cohort 目录过滤（浏览器发现的泄漏）
FAIL test_track_profiles_exclude_ordinary_production_runs
```

**回归**：全量 **914 tests / 0 fail / 2 skips**（236s）。新增 S17 单测 20
（`test_followup_v6_profiles_trends.py`）+ Web 静态验收 1；`PERF metrics profiles/trends
2000 units: 0.027s`。

**如实保留的边界**：`rule_version` 对普通 race 仍为 null（平台不持久化该版本），因此
"同规则"排名在生产 cohort 目前只能 withheld；`task_family` 只在有冻结 golden case 时可解析；
per-agent 成本没有任何记录，profile 只报 run 级成本状态与未知比例。


### V7 — 三臂真实比较（S18–S19；05 §4、12 §V7）

**旧实现的实际行为**（全部先读代码确认）：

- `_run_arm` 默认 `agent_command="/bin/true"`：这是"跑通"但没有业务结果——`/bin/true`
  不会写 result.json，arm 永远到不了 AWAITING_JUDGE。
- `_run_v1_arm` 用 **`v3_wait`** 等待 V1 run（契约明确禁止），且只识别短 SHA `"2a441d3"`；
  V1 没有自己的 `freeze/reveal` 调用。
- 三臂共用同一个 `root`（无独立 root）；没有任何 normalizer、oracle 评分、写回或报告
  ——`run_three_arms` 只是把三次 runner 调用的 state 拼起来。

**实装**（`scripts/arena/benchmark/comparison.py` + `arena compare run` + 测试 worker）：

- `ComparisonSpec` 冻结：task 文本 hash、input bytes hash、case/version/oracle/version、
  oracle 点与已知错误主张、每臂 worker/声明、repeats、**full 40 位 V1 SHA**、timeout。
- 每臂独立 root（`arm-<trial>/`），共享同一个只读 source；V1 臂由
  `git worktree add --detach <path> <full_sha>` 创建，执行前验证
  HEAD **完全等于** full SHA + 工作树干净 + CLI 存在，否则 `BLOCKED_EXTERNAL`。
- V1 臂走 **V1 原生 CLI**：`start → wait → freeze → reveal`，与 V3 臂完全同协议；
  测试断言 V1 run 的 `public-status.json` 含 V1 专有键 `judge_packet`（V3 是
  `judge_packet_ready`），证明是 V1 runner 写的。
- 合成只允许显式注入：`tests/support/synthetic_agent.py` 写 schema 合法 result.json；
  spec 拒绝 `synthetic:false`（真实模型需授权，不自动跑），也拒绝任何
  `agent_command` 注入（`/bin/true` 无从进入）。
- `normalizer_version = 1`：只读冻结产物（`workers/*/snapshot/result.json`、
  hash 校验过的 scorecard、verdict、reveal 后的 blind map），claim 与 oracle 按
  "空白归一化后字符串相等"匹配；未匹配的 claim 单列 `unmatched`，**不自动计 FP**。
- 评分独立于 judge：匹配结果写成真实 mapping（track/trial/run/candidate）+ 显式
  `EVALUATION_COMPLETED(synthetic=true, actor=synthetic-oracle-scorer)`，数字由
  `aggregation.evaluate` 产出；报告给出 `recompute` 命令，第三方可复算。
- 重复 trial 用 `A-r1/A-r2...` 独立行，报告 artifact 同一 id **永不覆盖**。

**实跑（示例 spec，真实 V1 CLI）**：

```
$ python3 scripts/arena.py compare run \
    --spec docs/validation/phase-r-followup/v7-comparison-spec.json \
    --root <TMP>/v7-comparison --v1-worktree <TMP>/v7-v1
summary: {"frozen": 3, "blocked": 0, "failed": 0,
          "degradation": "C-r1 recall 0.250 is below A-r1 recall 1.000"}
A-r1 v3-direct  tp=2 fp=0 fn=0 recall=1.0
B-r1 v1         tp=2 fp=0 fn=0 recall=1.0     # 真实 V1 CLI, HEAD=2a441d38…
C-r1 v3-hybrid  tp=1 fp=1 fn=3 recall=0.25    # 人为退化，如实报告
recompute = "python3 scripts/arena.py history --cohort track --root <TMP>/v7-comparison/scoring --oracle-points P-1,P-2"
```

**过程中被真实执行打回的三处**（都不是设计假设能替代的）：

1. Worker 把 `result.json` 写在 workspace 根 → `worker-prepared inputs changed during run`
   （runner 只归档并校验 `output/`），且 result 不可见。改为写 `output/result.json`。
2. `workspace_root` 指向 input 目录：runner 会在其下创建 workspace 子目录，
   污染冻结输入并让 manifest 变化。改为每臂 `arm-<id>/workspaces/`。
3. codex adapter 读 JSONL（`item.completed`/`turn.completed`），claude adapter 读单 JSON
   envelope：合成 worker 只回 envelope 时 hybrid 的 codex worker FAILED（
   `no_final_message`）即使 result.json 合法。worker 现按调用方协议回答。

**Falsifiability**（逐项关闭 → 对应测试失败 → 恢复全绿）：

```
# 去掉 V1 HEAD 全等检查
FAIL test_a_v3_checkout_is_not_accepted_as_the_v1_baseline
# 允许 spec 注入 agent_command（/bin/true 入口）
FAIL test_an_agent_command_cannot_be_injected        ComparisonError not raised
# 去掉 scorecard 与 freeze 的哈希核对
FAIL test_a_tampered_scorecard_is_not_normalized       {...} is not None
# 去掉报告不可覆盖保护
FAIL test_an_existing_comparison_artifact_is_never_overwritten   not raised
```

**回归**：`tests/integration/test_v7_comparison.py` 11 项全绿（含真实 V1 三臂 ≈20s）；
全量见本节末尾。缺失 V1 时 3 项真实臂测试 **skip**（不是 PASS），并且
`BlockedEnvironmentTests` 断言 BLOCKED_EXTERNAL 记录、退出码 3 语义与复现命令。

**旧 API 的处置**：`run_three_arms` 与 `_git_head` 已删除（无其他生产调用者；CLI 与
全部测试已迁移到 spec/`run_comparison`/`v1_identity`），旧 round-3 单测改写为直接
验证 `v1_identity` 的 full-SHA 语义，而不是留着两个入口各说各话。


**如实边界**：本切片的三臂是"真实 V1 CLI + 真实 V3 产品 + 显式合成 Worker/Judge"，
不是真实模型比较；真实模型臂需要授权配置，`spec_from_dict` 直接拒绝 `synthetic:false`。
`history` 的复算输出是全部臂的 micro 汇总，逐臂数字须按 `units[].trial` 分组读取
（报告 `recompute` 字段已注明）。

**全量回归：924 tests / 0 fail / 1 skip（253s）**；唯一 skip 是 Windows ACL 专属用例
（`test_workspace_dirs_keep_acl_inheritance`），V7 的真实 V1 三臂 3 项**实际执行**而非 skip。


### V8 — Pack 受控导入（S20–S21；06 §1、11 §2）

**旧实现的实际行为**（读码 + 现有测试确认）：

- `POST /packs` 收到字段就 `import_pack` 直接写盘：没有 preview、没有确认 token，
  一次请求即可把外部内容写进 `<root>/packs`；页面还写着"导入端点为已冻结面"。
- 校验只有：`..`/绝对路径、禁扩展名（`.sh/.py/.js/.exe/.ps1`）、1 MiB 载荷、
  id/version 正则。没有大小写冲突、重复 JSON 键（`json.loads` 是 last-wins）、
  设备名/控制字符路径、per-file/文件数上限、schema 白名单。
- **外部 pack 声明 `network: true` 时，只要 `authorization_ref` 非空就放行**——
  等于把审计引用当授权（旧测试 `test_valid_external_import_requires_authorization_for_network`
  正是这样断言的）。
- 写文件是"边校验边写进最终目录"，第二个文件失败会留下半个 pack；没有 fsync、
  没有锁、没有注册事件、没有读时 hash 复核。
- 计划只用 `pack_ref`，不含 `pack_hash`；plan 与 Worker 输入没有可核对的同一 hash。

**实装**：

- `loader.py`：`preview_pack`（全内存校验 + 归一化 manifest + `pack_hash` +
  一次性 token，绑定 instance/session/payload sha256/权限/TTL 300s；token 只存
  sha256）→ `confirm_pack`（校验绑定、原子 rename 消费 token、`import_pack`
  原子发布 + `PACK_IMPORTED` 注册；任一步失败回滚，无半成品）。
- 严格校验：≤512 KiB/≤64 文件/单文件 ≤256 KiB、NFC/控制字符/NUL/反斜杠/盘符/
  `..`/空段/段尾点空格/Windows 设备名/大小写冲突/重复键、扩展名白名单、
  禁止 `oracle/`、`golden-cases/`、schema 白名单、external 禁 network/shell。
- `GET /packs` 与 `resolve_pack` 对已注册 pack 读时重算 hash 并与注册事件比对；
  被改后 `verified: false` / `PACK_NOT_FOUND`，不默默使用。
- `build_execution_plan` 新增 `pack_hash` 并进入 canonical hash；CLI plan/start、
  Web /plans、Web /runs 复用 plan 全部传入；`start_run` 只解析一次 pack 并同时
  用于 plan 与工作区注入。
- Web：Pack 页真实两阶段导入（本地选文件 → 预览 manifest/权限/警告 → 确认 →
  刷新目录 → "创建任务"把 `pack@version` 交给任务页），传给后端的是实际文件
  字节，不是 fixture 文本。

**Web 实跑（浏览器）**：隔离 root + 一次性交换码，真实 DOM 完成
`预览通过：3 个文件，214 字节` → `已导入 p-browser@1.0.0` → 目录行
`runtime/已校验/创建任务` → 任务页 `pack-select = p-browser@1.0.0`。截图
`v8-pack-page.png`。HTTP 集成测试另起真实 race run，断言 manifest.pack、
execution_plan.pack_hash 与预览 hash 三者相同，工作区有 `pack/RUBRIC.md` 且无
`pack.yaml`。

**Falsifiability**（逐项关闭 → 对应测试失败 → 恢复全绿）：

```
# A 去掉 confirm 的 payload hash 绑定
FAIL test_a_tampered_payload_is_refused
# B 不消费一次性 token
FAIL test_replay_of_the_token_is_refused
# C 去掉注册失败回滚
FAIL test_a_failed_registration_rolls_the_pack_back   AssertionError: True is not false
# D 去掉大小写冲突检查
FAIL test_case_insensitive_collisions_are_refused     AssertionError: PackError not raised
# E 去掉读时注册 hash 校验
FAIL test_a_pack_modified_after_registration_is_refused   201 != 404
# F 去掉 preview/confirm 硬门禁
FAIL test_packs_reject_import_without_the_preview_protocol   200 != 403
```

**如实边界**：外部 pack 只收文本/数据模板（白名单），Office/PDF 模板未纳入；
POSIX `fcntl` 锁，Windows 未验证（BLOCKED_EXTERNAL）；手工放入的 runtime pack
仍可解析但标 `unregistered`，不冒充已校验。详见 `v8-pack-import.md`。

**全量回归：959 tests / 0 fail / 1 skip（265s）**；唯一 skip 仍是 Windows ACL 用例。
新增 35 项：loader 29（preview/confirm、路径/大小/schema、原子回滚、注册校验）、
Web 契约 3、真实 run 集成 2、Pack 页 DOM 1。无 pack 的 plan hash 与 V8 前完全一致
（已用 HEAD 旧 planner 对照验证），只有选中 pack 的计划才新增 `pack_hash` 分量。

## V9 — 证据工作台与 READY 交付导出（S22–S23）

**RED（改动前可复现）**：`_claims_payload` 无快照时回退 `workers/*/result.json`；
决定无 idempotency，重试被 CAS 挡成 409；导出直接渲染调用方 dict，DRAFT 也可导出，
不校验产物哈希；docx 被 pandoc 判 `DocxError`，xlsx 缺 Content_Types（openpyxl
打不开），PDF 是 HTML PoC；导出无授权下载端点；Web 交付页 `claims_preview` 只是
decisions 摘要。逐项测试在旧行为上失败（见 `v9-evidence-delivery.md` §2）。

**实装**：

- `app.py::_claims_payload` 只读 `latest_snapshot`；无快照 → 空 claims +
  `legacy_unverified` + reason，绝不 glob workers；每条主张附锚点视图、反证、
  L1–L4、决定历史；预览按 run 作用域解析。
- `version.create_decision` 支持 `expected_snapshot_sha256`/`idempotency_key`；
  Web 路由 key 命中时先返回原决定（跳过 CAS），同 key 不同内容 409
  `IDEMPOTENCY_CONFLICT`。
- `synthesis.assemble_delivery`（preview/plan，不分配版本）与 `build_delivery`
  （写 vN.json/md、`delivery_json_sha256`、`mark_delivery_ready`、state=READY）。
- `export.export_delivery(source_dir=...)`：记录/状态/产物哈希全检；JSON 导出改名
  `.export.json` 避免覆盖版本记录；渲染**已验证文档**而不是调用方 dict；真实
  docx/xlsx/文本 PDF；DRAFT/SUPERSEDED/TAMPERED/缺失/路径逃逸/公式注入/比例超限
  全拒绝。
- `GET /exports/<id>` 授权 + 读时 sha256 + attachment；`GET /deliveries` 版本/导出
  清单，重新校验产物哈希（不符 → TAMPERED，不可导出）。
- Web 交付页：preview（正文/校验/Markdown/策略）→ execute READY（哈希/validation）
  → 版本清单（READY/SUPERSEDED）→ 整数版本选择 → Word/Excel/PDF/MD/JSON 导出
  → 下载；只读会话禁用写操作。CLI preview 改真实 `assemble_delivery`，execute
  返回真实 state/artifact_hashes。

**浏览器实跑**：隔离 root 真实 ingest→snapshot→人工接受；证据页显示 snapshot v1、
1 条主张、P001/P002 行上下文、L1–L4 verified，页面提交 `amend` 生成 v2 决定；
交付页执行出 v1 READY，再次执行出 v2 且 v1 SUPERSEDED；下载 Word v1（sha256
`f0d61d95…`，pandoc 解析出 P001/P002/5000.00）与 PDF v2（sha256 `5bb8e47b…`，
pdftotext 解析出金额与两行证据）；选择 v1 导出得到
`EXPORT_REFUSED: ... superseded`。截图 `v9-evidence-page.png`、
`v9-delivery-page.png`。

**Falsifiability**（逐项关闭 → 对应测试失败 → 恢复全绿）：

```
# A 去掉 READY 状态判断
FAIL test_a_draft_version_is_refused                  ExportError not raised
# B 去掉产物 sha256 校验
FAIL test_a_tampered_artifact_is_refused              ExportError not raised
# C 用调用方 dict 渲染 Excel
FAIL test_export_renders_the_verified_artifact...     'c1' not found in sheet
# D 清单不再标 TAMPERED
FAIL test_download_is_authorized_and_hash_checked     'READY' != 'TAMPERED'
# E 路由不再先查 idempotency_key
FAIL test_a_decision_is_versioned_idempotent...       409 VERSION_CONFLICT != 201
# F 去掉 superseded 标记检查
FAIL test_a_second_version_supersedes...              status 201 not in {409,422}
# G 无快照回退 worker 原始主张
FAIL test_a_run_without_a_snapshot_projects_no_worker_claims
```

**全量回归：979 tests / 0 fail / 1 skip（277s）**；唯一 skip 仍是 Windows ACL 用例。
新增/改写：S23 安全验收 6、S22 安全验收 6、导出单测 14、Web/CLI/schema 回归随
真实 state 与新增字段更新。schema 增补 `counter_evidence`、`idempotency_key`、
`delivery_json_sha256`、`state` 并保持旧记录可选兼容。如实边界见
`v9-evidence-delivery.md` §7（PDF 文本层非版式保真、无对象存储/分页、Windows 未验证、
浏览器为合成数据）。

## V10 — Agent 生效配置、七页联动与浏览器工程（S24–S25）

**RED**：Agent 页只有启用/model/限制四列，没有 requested/configured/observed 与
验证状态；无 `tests/browser/`，无法重复执行七页操作/下载解析/清理；Web 新建 run
不自动出现在历史索引（需显式 doctor）；历史页错误分支引用不存在的 `#metrics-panel`，
异步失败会抛 null page error；无 SPA 切换关闭 SSE、375px、跨实例、logout 的浏览器
负例。

**实装**：

- `_agents_impl` 读取生效配置来源；requested/configured/observed 分离；优先取
  worker attempt 级 model_evidence（manifest 的 run-start 副本仅回退）；只有真实
  envelope 暴露 model 才 `observed`，否则 configured_only/unobserved；不返回命令/
  私有路径。
- Agent 页 8 列渲染 + 配置来源/失败提示；历史错误分支 optional 修复。
- `tests/browser/`：Playwright 1.65.1 固定依赖、fixture 生成器（source/config/
  handles/pack/合成 golden+mappings+evaluations）、真实 server helper、真实
  Chromium 七页流程；fake worker 从 `input/ledger.csv` 派生真实 anchor；合法 CLI
  freeze + snapshot_v1 + doctor --rebuild-index；失败路径 finally 清理只读 workspaces。
- 流程实际断言：pack 预览/确认/任务 handoff；plan/persisted plan/manifest/workspace
  的 pack hash 一致；证据 P001/P002 + L1–L4 + 页面 accept；v1→v2 READY、v1
  SUPERSEDED；v2 Word/PDF 下载字节 sha 与记录一致，pandoc/pdftotext 解析
  P001/P002/5000.00；v1 导出 EXPORT_REFUSED；Agent observed 原因；History 两 cohort
  数字与样本展开；375px 无溢出；未授权/跨实例/logout/SPA 关闭 SSE/刷新。

**浏览器实跑**：`cd tests/browser && npm ci --offline && node run_workbench.mjs`，
最终 exit 0；run `20261205-084108-f994b663`，preview hash `eb8f1cc7…`，snapshot
`ac0297f3…`，Word sha `af61e913…`，PDF sha `8693c550…`；日志
`browser-v10/run.log`，截图 `browser-v10/01-task.png` … `08-evidence-narrow.png`。

**Falsifiability**（逐项关闭 → 对应测试失败 → 恢复全绿）：

```
# H Agent 状态永远 observed
FAIL test_no_run_evidence_never_claims_verified          observed != configured_only
# I 不读 worker attempt 级证据
FAIL test_attempt_evidence_wins_over_the_run_start_snapshot
# J SPA 路由切换不关闭旧 SSE
FAIL browser: old SSE stream was not closed on route switch (null)
```

**全量回归：983 tests / 0 fail / 1 skip（278s）**；skip 仍为 Windows ACL 用例。
新增 4 个 Agent 生效视图安全测试；浏览器工程为 Node 验收，不计入 unittest 数字。
如实边界见 `v10-pages-browser.md` §6（合成数据/fake worker、历史数字 synthetic、
PDF 文本层非版式保真、浏览器二进制外部前置、doctor 索引仍显式）。

## V11 — 合成全链、Office/长文与最终验收（S26–S28）

**RED / 已在旧实现复现的真实缺陷**

- `runner.py` 的 Deep 分支调用 `resolve_judge_evaluator(_frozen_config, run.run_dir)`
  未绑定 run/ledger：真实 Deep 的 8 个 HTTP 请求没有 `EXTERNAL_INTENT`；而 Deep
  编排器已对同一调用记账，直接把 ledger 传给 adapter 会重复计费。旧事件流只有
  worker+Standard 2 个 intent，`CORRECTION/JUDGE/CHIEF` 请求先于任何 durable
  intent。
- `run_existing` 在通过“未知 intent 不自动重发”等拒绝检查**之前**就把
  `manifest["runner"]` 改写为恢复进程 pid 并安装 SIGTERM handler；拒绝路径返回后
  调用 `cancel_run` 会向**调用者自己的进程组**发 SIGTERM，触发 `SystemExit: 143`。
  全量 suite 的真实 order-dependent 失败复现了该路径（单测单独跑曾偶然通过）。
- Standard runner 把已解析的 `http_api` evaluator 传入 `run_review` 时一律标
  `injected`，业务来源被误报。
- S26 旧版手工调用 `run_deep_review`，没有生产 Standard/Deep 链；没有同一 run 的
  浏览器导出；三臂 B 臂未执行真实 V1。

**GREEN**

- `charge_budget=False` 的 external intent：Deep 8 个请求先写 intent
  （`reserved={}`），预算只由编排器记一次；S26 断言 10 intents/10 settlements、
  9 个 HTTP request hash 全部命中。
- `run_existing` 的 manifest 注册与 signal handler 移到所有拒绝检查之后；拒绝时
  manifest 仍指向原 runner，不再劫持调用者进程组。`test_unknown_intent...` 增加
  “拒绝后 runner pid 不变”的断言。
- `run_review` 支持生产入口 `evaluator_source="http_api"`；测试注入仍为
  `injected`；S26 manifest `review.evidence_domain_source == http_api`。
- S26 生产链：真实 runner → Standard/Deep 真实 loopback server → V2 judge payload
  → freeze/decisions/READY delivery → Word + 浏览器 PDF 下载 → oracle TP3/FP1、
  history 复算 → A/B/C 三臂（B 为真实 V1 CLI clean worktree）。
- S27：81 条中文长文 docx/xlsx/PDF 真实生成、officecli 校验、pandoc/openpyxl/
  pdftotext 解析、Quick Look/pdftoppm 渲染；见 `office-v11/`。

**Falsifiability**

```
# K 不写 Deep intent
FAIL S26: expected 10 intents / request hash missing
# L judge 只带 hash 不带 V2 claims
FAIL S26: judge payload snapshot_sha256/claims
# M 撤回的 X 复活
FAIL S26 body/browser preview/PDF no-X assertions
# N baseline 无业务事实
FAIL S26 baseline 5000/165/refs/checks
# O 拒绝的 recovery 仍写 manifest
FAIL test_unknown_intent_refuses_recovery_without_respawn: runner pid changed
# P Standard 生产 evaluator 误标 injected
FAIL S26 manifest review.evidence_domain_source == "http_api"
```

**最终全量**：见 `final-report.md`；本文件不预先写 PASS。

### V11 终审 P1 整改（独立 reviewer 在 a9630e1 发现）

**RED（代码/测试可复现）**

- **S05 工具轮只在测试 lambda 里存在**：`HttpJudgeEvaluator.__call__` 从不传
  `tools`/`tool_executor`；仓库没有生产白名单执行器，也没有 run_id/路径/Shell/
  越界拒绝。真实模型一旦 tool_call，Deep 直接 INCOMPLETE。
- **S06 3xx 自动跟随**：`_send` 用裸 `urllib.request.urlopen`，默认
  `HTTPRedirectHandler` 会把 `Authorization` 重发到重定向目标 host；无测试。
- **S11 worker 事后记账**：spawn 只写 `request_hash` 无 `reserved`，ledger 在
  finalize 才按 `len(workers)` 扣费；超 cap 的 worker 仍会启动。
- **S12 决策/交付版本竞态**：`create_decision` 读 `decisions.jsonl` 取 max+1 后
  直接 append，CLI 无锁；`create_delivery_version` 的 `expected_version` 是死参数。
  两个进程可同时产生同一版本并互相覆盖。
- **S27 非确定性**：`ZipFile.writestr` 用当前时间戳，同内容 docx/xlsx 每次导出
  sha256 不同；`render-status.pdf_pages` 硬编码 9（实际 10）。

**GREEN（实现 + 反证测试）**

- 新增 `scripts/arena/review/tools.py`：仅 `get_manifest/get_anchor/read_range/
  get_check_result`；`run_id` 必须等于 evaluator 授权 run；`read_range` 只接受
  `file_id` + 白名单 locator 字段，按 manifest sha256 校验冻结副本，拒绝路径/
  Shell/跨 run/越界；结果按 16KiB 有界。`HttpJudgeEvaluator` 对真实 HTTP adapter
  传入 provider 对应 schema 与执行器；OpenAI 回送 assistant `tool_calls`，Anthropic
  回送 assistant `tool_use` + user `tool_result` 块。
- `_RefuseRedirects` 拒绝全部 3xx 并把结果结算为 `known_failure/http_3xx`；loopback
  测试证明重定向目标收到 0 个请求。
- worker 在 `Popen` 前通过 `reserve_external_call(counters={cli_invocations:1,
  logical_stage_calls:1})` 预留并写 durable intent；预算拒绝由 Scheduler 返回
  `launch_refused`，不启动进程、不写 spawn result；finalize 只汇总事件，不再扣费。
- `create_decision` / `create_delivery_version` 在 `StreamWriteLock` 内完成
  读-校验-分配-写；`expected_version` 参与比较并拒绝陈旧分配。4 进程 spawn 测试
  证明决策只有一个 v1、交付版本严格 1..4。
- OOXML 固定 ZIP 时间戳（1980-01-01），同内容重复导出 sha256 稳定；S27 的 PDF
  页数从实际 `pdfinfo` 读取，pdffonts 用结构化行断言 `emb=no, uni=yes`。

**Falsifiability**

```
# Q 去掉工具执行器
FAIL test_production_evaluator_passes_tools_and_executes_a_round: no second request
FAIL test_production_evaluator_refuses_shell_and_cross_run_tools: ToolError
# R 跟随 302
FAIL test_redirect_is_refused_and_credentials_are_not_forwarded: target saw request
# S worker 不预留
FAIL test_only_the_funded_worker_launches...: 2 SUCCESS / ledger 2
# T 去掉版本锁
FAIL test_decisions_from_independent_processes_have_distinct_versions: duplicate v1
FAIL test_delivery_versions_from_independent_processes_are_unique: duplicate version
# U 恢复动态 ZIP 时间戳
FAIL test_word_and_excel_bytes_are_reproducible
```
