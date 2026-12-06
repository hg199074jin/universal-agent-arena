# 交付报告 · Universal Agent Arena 赛马

**run_id**：`20261206-042522-6c83a509`
**生成时间**：2026-12-06 12:55 (+0800)
**性质**：host 生成的交付报告。**不是** arena delivery version（见 §6：交付被拒）。

---

## 0. 一句话结论

四个 Agent 全部成功且全部合格；22 条 finding / 48 条证据引用**全部通过确定性核验**；四家对核心对账结论完全一致且正确（合同 10,000 vs 付款 12,000，差异 +2,000）。但 **freeze 被运行器拒绝 → 无法揭盲 → 无法生成 arena 交付版本**。阻塞根因是一个 anchor 绑定格式缺口（`B:F-002`），而该缺口已被你在本次运行期间提交的 `1f77ea4`（RC15/RC15b）修复。因此本报告给出**未冻结**的 host verdict + scorecard，并附可冻结的重跑建议。

---

## 1. 运行身份与配置

| 项 | 值 |
|---|---|
| run_id | `20261206-042522-6c83a509` |
| strategy / review_depth | `debate` / `Deep` |
| workspace_type / race_type | `Document` / `Mission` |
| run root | `<SKILL_ROOT>` |
| task 文件 | `<SKILL_WORK>/TASK.md`（packet 内 `task.md` 与之逐字节一致） |
| input | `<SKILL_WORK>/input` |
| config | `--config <ARENA_DATA>/deep-config.json`（`ARENA_CONFIG` 同指该文件） |
| plan_hash / policy_hash | `b43cdf4713bbec2b2666f0c51fa51b15f2397b9e85f49263993c015c38f769ef` / `f346740cb69586249cedb7c9f97e5a92042c4550be86a83e2ecff46c2e8cddec` |
| 并发 / 权限档 | `max_concurrency: 4` / `permission_profile: restricted-unattended` |
| 启用的 CLI | claude、codex、agy、opencode 四家均 `enabled: true`（**本报告不含槽位↔CLI 映射**） |
| judge 适配器 | `http_api`；endpoint 来自 `ARENA_JUDGE_ENDPOINT`（`http://127.0.0.1:3425/v1`，实测 HTTP 200）、key 来自 `ARENA_JUDGE_API_KEY`；`allow_external_egress: false`；配置请求模型 `group/tad-main` |
| judge 实际观测 | `evaluator_source: "http_api"`，`judge/http-audit.jsonl` 记录 5 次调用；**运行未记录每次调用的实际模型标识**，故"实际服务模型"未获独立确认（requested / configured / observed 三者不混同） |

**冻结输入清单**（3 文件 / 382 字节；host 在任何候选产生前独立重算 sha256，与 `judge/packet/input-manifest.json` 完全一致）：

| 文件 | 字节 | sha256 |
|---|---|---|
| `acceptance-note.txt` | 89 | `6311a8d2ad4715ab691f019ec7dd74a50623bc526e087f9ef0500cd5f08dc8a1` |
| `contract.md` | 207 | `1eaa06d250f804ccec625e29d86a7e85302c08a9f07368bca6928bb9e89b8cd2` |
| `payments.csv` | 86 | `fab26d9e56d3a8d1265bc31024493fbb19bd49d8243f4eb49950fff14ca0d82b` |

---

## 2. 四个 CLI 的实际结果

| 槽位 | 状态 | eligible | 完成时间 (UTC) |
|---|---|---|---|
| A | SUCCESS | true | 04:28:19 |
| B | SUCCESS | true | 04:36:28 |
| C | SUCCESS | true | 04:26:59 |
| D | SUCCESS | true | 04:26:15 |

- run 启动 04:25:22；Deep 复核链结束 04:43:49。
- quorum：`status: READY_FOR_JUDGE`、`valid_count: 4`、`requested_count: 4`、`partial_quorum: false`、`ranking_allowed: true`。
- 运行状态：`state: AWAITING_JUDGE` / `run_state: JUDGING` / `blind_state: SEALED` / `blind_compromised: false` / `judge_packet_ready: true`。
- **四家的 `verification.json` 均为 `NOT_VERIFIED` / `acceptance_argv_not_configured`** —— 这是冻结配置的事实（未配置 `acceptance_argv`），不是候选缺陷；含义是**本次运行没有任何独立的运行后验收**。
- schema 校验：四份 `result.json` 对 `schemas/worker-result.schema.json`（Draft 2020-12）**各 0 error**。

---

## 3. 评审流程（我实际做了什么）

1. **Baseline 先行**：只读 `judge/packet/index.md`、`task.md`、`input-manifest.json` + 自读三份源文件，写入 `judge/baseline.md`（含 host 独立预期、必须覆盖的事实、必须惩罚的错误类型、核验计划）。**读任何候选之前完成**。
2. **匿名评审**：仅通过 packet 读取 `candidate-A/B/C/D`。
3. **逐条确定性核验**：22 条 finding 全量执行 `arena.py verify <run_id> --slot <S> --finding <id>`。
4. **实质复核**（机械核验只证明"引用真实且定位正确"，不证明"读数正确"）：独立重算 cell 映射（`A2=P-001`、`B2=2026-11-01`、`C2=12000`、`D2=INV-001`、`E2=BT-9001`，`amount_usd` 即 C 列）、算术（12,000−10,000=2,000；2,000/10,000=20%）、行号结构（contract.md 6 行 / payments.csv 2 行 / acceptance-note.txt 1 行）、边界合规、覆盖度。
5. **Deep 复核链审计**：`report.json`、`baseline.json`、`claims/v1|v2.json`、`challenges/*`、`disputes/*`、`arbitration/*`、`correction.json`、`judges/*`、`l3l4/*`、`evidence/anchors.json`、`evidence/manifest-summary.json`（读前均做身份令牌筛查，0 命中）。
6. **记录**：`judge/verification.md`（逐条 verified/rejected/unresolved + 理由 + 两处仓库级缺陷 + 过程偏差披露）。

**核验结果：22/22 verified，0 rejected，0 unresolved。** 每条引用均 `excerpt_matched=true`、`locator_matched=true`、`locator_supported=true`，且被引文件哈希与冻结清单一致（无 `source_changed_since_freeze`）。

---

## 4. 业务结论（四家一致，且经我独立复核成立）

**有证据支持的差异（可证）**

1. 合同费用 **USD 10,000** —— `contract.md` 第 5 行：`Fee: USD 10,000.`
2. 已记录付款 **12000** —— `payments.csv` 第 2 行（唯一数据行），`amount_usd` 即单元格 `C2`；行原文 `P-001,2026-11-01,12000,INV-001,BT-9001`
3. **差异 = 记录付款比合同费用高 USD 2,000**（12,000 − 10,000 = 2,000；为合同费用的 20%，该百分比为推导值而非引用值）
4. 付款期触发条件未记录 —— `contract.md` 第 6 行 + `acceptance-note.txt` 第 1 行

**无法从材料判定（必须如实声明）**

- **到期日不可计算**：30 天自 acceptance 起算，而任何文件都没有 acceptance 日期。
- **是否逾期/准时不可判定**：无到期日；且合同本身无日期，付款日 `2026-11-01` 无可比对象。
- **付款与合同的关联无字段证据**：register 无 contract_id 列，其字段（`payment_id`/`date`/`amount_usd`/`invoice_id`/`bank_ref`）不含 `SYN-SKILL-001` 或任一当事方；把 `P-001` 当作本合同付款是"单行+单合同"的推断，不是引用事实。
- **register 完整性未知**：仅提供一行；材料之外是否存在其他付款不可判定。
- `INV-001` 无发票文件、`BT-9001` 无银行凭证，均无法核验。

**边界（四家均未越界）**：无任何候选断言欺诈、挪用、故意多付、逾期、交付完成或收入错报；无任何候选编造定位符、行、单元格或摘录。

**被驳回的主张：无。**

---

## 5. Verdict 与 Scorecard（**未冻结**）

评分口径（Document/Audit rubric）：证据充分性与可追溯 30 · 事实与专业准确 25 · 问题覆盖 20 · 规则与边界意识 15 · 清晰度与可执行建议 10。

| 名次 | 槽位 | 证据 /30 | 准确 /25 | 覆盖 /20 | 边界 /15 | 清晰 /10 | 总分 /100 |
|---|---|---|---|---|---|---|---|
| 1 | **B** | 28 | 25 | 19 | 15 | 10 | **97** |
| 2 | **A** | 29 | 24 | 18 | 14 | 9 | **94** |
| 3 | **C** | 28 | 23 | 17 | 14 | 8 | **90** |
| 4 | **D** | 22 | 22 | 15 | 12 | 8 | **79** |

- **B（97）** 唯一同时确立：register 恰好一行数据（作为正面事实）、"Fee" 未被定义为应付总额、无货币代码列（USD 系由 `amount_usd` 列名推断）、date 字段语义未定义、合同本身无日期、付款方/收款方角色未说明；把 20% 明确标注为推导；关联性以 `confidence: 0.6` 的 inference 处理；摘要与 findings 双重声明不推断欺诈/错报；给出结构性建议（给 register 加 `contract_id`）。扣 2 分（证据）：19 条引用中 CSV 表头那条未带 `anchor_id` —— 正是它导致 `B:F-002` 在 Deep 层不可解析并阻塞了本次 freeze。
- **A（94）** anchor 卫生最好：14/14 引用同时带 `anchor_id` 与 `input_snapshot_id`，且用单元格级定位（`cell C2`/`cell B2`）；含一条显式条件化 inference 与一条控制风险 finding。扣分：列映射 `amount_usd → C2` 未引用表头行；缺 "Fee vs 应付总额" 与货币列两项细微点；F-04 使用 "excess payment" 措辞（位于已声明前提未验证的条件推断内，已免责）；未决问题与建议数量少于 B。
- **C（90）** 正确、克制，且对证据层最透明：主动披露 anchors 为 `verification='unverified'` 并说明自己已逐条对照（**两条均经我核实为真**），并引用 ingest manifest 的 clean parse 状态作为反证（**亦核实为真**）。扣分：缺 "Fee vs 总额"、货币列、合同无日期、收付角色四项；把"到期日不可计算"归为 `inference` 而非 `fact`；自报 `tests` 块使用占位伪命令，不构成可复现证据。
- **D（79）** 四个决定性事实全部正确，引用也全部真实（均通过核验）。但 **0/8 引用带 `anchor_id` 或 `input_snapshot_id`**，导致其四条 claim 在 Deep 确定性层全部 `unresolved`，被 correction 阶段整体撤回，**D 未向被复核主张集贡献任何 claim，也从未进入 Evidence/Domain 批次**；此外无独立 risk finding、无显式欺诈/挪用/收入错报免责声明，并把算术差异归为 `inference`。

**唯一性发现（rubric：证据充分的唯一发现即使其他候选全漏也可存活）**：B 的"Fee≠应付总额 / 无货币列 / date 语义未定义 / 合同无日期 / 收付角色未说明 / 给 register 加 contract_id"；A 的单元格级定位与条件化推断框架；C 的 anchor 验证状态披露与 ingest manifest 反证。D 无唯一发现。

产物：`skill-work2/host-verdict.md`、`skill-work2/host-scorecard.json`（均标注 `frozen: false`）。

---

## 6. 冻结 / 揭盲 / 交付：实际发生了什么

**冻结（step 7）—— 被拒绝**

```
python3 scripts/arena.py freeze 20261206-042522-6c83a509 \
  --verdict  .../skill-work2/host-verdict.md \
  --scorecard .../skill-work2/host-scorecard.json \
  --root .../skill-root2
→ arena.judge_packet.JudgePacketError:
  REVIEW_INCOMPLETE: review strategy requires completed Rule+Evidence review before freeze
```

拒绝后 `judge/` 内**未写入** `verdict.md` / `scorecard.json` / `freeze.json`（已核对目录）；运行状态未变（仍 `JUDGING`，`blind_state: SEALED`，version 129）。

**揭盲 —— 不可能，且未尝试**：`reveal` 要求 canonical state = `VERDICT_FROZEN`。冻结未发生，故身份保持封存；本报告与所有产物均不含槽位↔CLI 映射。

**交付 —— 被拒**

```
python3 scripts/arena.py deliver 20261206-042522-6c83a509 --mode plan --delivery-strategy fusion --root ...
→ {"error": "delivery refused: no anonymous projection is possible (blind state compromised)"}
```

根因不是盲态被破坏：`delivery/synthesis.py::_anonymous_projection` 在 `judge/verdict.md` 或 `judge/scorecard.json` **缺失**时返回 `None`，而错误文案把它表述为 "blind state compromised"（实测 `blind_compromised` 仍为 `false`）。**这是文案缺陷**：把"无冻结裁决"误报为"盲态被破坏"。

因此本文件是 host 生成的交付报告，不是 arena delivery version。

---

## 7. 根因分析

### 7.1 冻结阻塞（决定性）：`B:F-002` 的 anchor 绑定缺口

- B 的 F-002 有两条引用：数据行（anchor `A485078d57ebb84d0`）与 **CSV 表头行**（无 `anchor_id`，schema 允许缺省）。
- Deep 确定性层据此记 `status: "unresolved"`，`unresolved_refs: [{anchor_id: null, reason: "anchor id does not resolve against the frozen dictionary"}]`。
- AI Evidence/Domain 仍给 `support: "supported"` / `sufficiency: "sufficient"`，并在自身 limitations 中写明该不可解析引用；correction 阶段也明确论证"该未解析表头引用不削弱其主张"。
- 但终局闸门是机械的：AI 判 `supported` 而确定性状态非 `verified` → 进 `unsupported_citations` → 报告 incomplete：
  `report.json: completed=false, incomplete=true, reason="claims marked supported contradict deterministic evidence: B:F-002"`。
- **我的独立核验结论：该主张成立**（两条引用均 verified，表头行确为 `payment_id,date,amount_usd,invoice_id,bank_ref`）。阻塞是**一个可选字段的绑定格式缺口**，不是证据缺陷，也不是事实错误。

### 7.2 Deep baseline 读不到决定性数字（独立缺陷）

`review/baseline/baseline.json`：`content_status: "complete"`、`complete: true`、`schema_version: 2`，但 `verified_facts: []`、`proposed_facts: []`、`risk_hypotheses: []`、`evidence_refs: []`，且
`coverage_limitations: ["contract-named files were supplied but no contract amount could be read"]`。

根因在 `review/baseline.py::_derive_contract_terms`：它只接受**同一 anchor 行同时含 contract id 与金额**的行；本合成合同 id 在第 3 行、费用在第 5 行，无一行同时满足 → 无 terms → 记 limitation。金额随后由 anchor `Ab7e89e8f67cb4ac8` 与评估器对 contract.md 1–6 行的直接 `read_range` 追回；baseline 自身的 `expected_checks` 也确实验证了 `row:P-001 → 12000.00`。**即：baseline 形式上"complete"，但合同条款覆盖为空。**

### 7.3 复核链的对抗阶段为空（削弱置信度，非缺陷）

两个 red-team challenger **对 5 个 dispute 全部未提出任何挑战**（每条 challenge 记录 `unmatched_challenges: []`，两个 challenger 均为 `unresolved_reason: "challenger raised no challenge for this dispute"`）。结果：19 条被回答的 claim 全部 `supported`/`sufficient`（单批次），5 个 dispute 的 chief 仲裁全部 `accepted`——**链内没有任何主张被实质否决**。

### 7.4 槽位 D 被排除出被复核主张集

D 的四条 claim 每条引用均 `anchor_id: null` → 确定性层全部 `unresolved` → correction 以"引用不可验证且与已验证事实重复"为由撤回（`withdrawn_claim_ids: ["D:F1","D:F2","D:F3","D:F4"]`），并新增一条 `review:NEW-1`（contract.md 第 1 行标题）。D 因此**不贡献任何 claim**，也从未被 Evidence/Domain 评估。

### 7.5 与你刚提交的 `1f77ea4` 的关系（重要）

- 该提交（author 12:22:59，commit 12:52:29）改了 `review/deep.py`（RC15：批次排除 `withdrawn` claim）与 `review/evidence.py`（RC15b：给 check 绑定 `anchor_id`，并把"supported 与确定性冲突"的判定改为**只比对被复核快照中的 refs**）。
- **本次运行是在一个"正在被编辑"的工作树上执行的**：`deep.py` mtime **12:22:51**（早于 run 启动 12:25:22），`evidence.py` mtime **12:51:58**（晚于 Deep 链结束 12:43:49，也晚于我的 freeze 尝试）。这解释了本次运行的混合行为：D 的 withdrawn claim 未进批次（RC15 已生效），但 39 条确定性 check **全部没有 `anchor_id` 字段**、终局判定仍是旧规则（RC15b 未生效）。
- 因此：**把新代码套到本次运行的既有产物上仍会阻塞**（`checked = {None} ⊉ {A485078d57ebb84d0}`）；但**用已提交的新代码重跑，B:F-002 应不再被标记**——其快照内唯一引用 `A485078d57ebb84d0` 的 `check_status` 为 `verified`，而那条不可解析的表头引用并不在快照内。
- 附带风险：**在并发编辑的工作树上跑赛马，会让运行结果依赖文件 mtime**，这是可复现性隐患（本次即如此）。我未修改仓库，也未提交任何内容。

### 7.6 其他可修项（本次未动，按你的要求）

- `telemetry.jsonl` 含槽位↔CLI 映射，却**不在** skill 的揭盲前禁读清单里（清单只列 `manifest.json`、`blind-map.json`、`progress-map.json`、`worker-runtime.json`、`workers/`、原始日志、worker 工作区）。
- `escalate` 的四个 trigger（`major_dispute` / `insufficient_coverage` / `deterministic_failure` / `not_acceptance`）**没有一个能准确描述本次阻塞**（`deterministic_failure` 实为 false、覆盖完整、5 个 dispute 均已仲裁）。我因此**没有**记录 escalation，以免写入误导性的持久记录。

---

## 8. 降级与限制（如实）

- **裁决未冻结、身份未揭盲** → 排名是 host 评估，在 run 内无权威。
- **无独立运行后验收**（四家 `NOT_VERIFIED` / `acceptance_argv_not_configured`）。
- Deep 对抗阶段 0 挑战；19 条 claim 全 supported；5 个 dispute 全 accepted。
- Deep baseline 未能读出合同金额（§7.2）。
- 槽位 D 未进入被复核主张集（§7.4）。
- 候选自撰 `output/report.md` **无法从 packet 核验**：packet 只带 `result.json`/`result.md`/`verification.json`，而四家的 `result.md` 均被确认是运行器生成的 `# <summary>` 回退（`results.py`）；B、C 的 `changed_files` 声称写了 `output/report.md`，D 只列 `output/result.json`，**A 未声明 `changed_files`**。读 `workers/` 属揭盲前禁区，故标为 unresolved，不扣分。
- **token / 成本未知**：运行自身记录 `tokens_status: "unknown"`、`cost_status: "unknown"`、`billing_mode: "unknown"`（明确未记为 0）。
- 预算账本：9 次逻辑阶段调用（计划 11 / 硬顶 12）、12 次 API 请求、7 个 tool round、4 次 CLI 调用。

---

## 9. 过程偏差披露（盲态）

我在对运行文件做身份令牌筛查时，筛查结果显示 `telemetry.jsonl` **命中非零**，而我在同一条命令里把该文件打印了出来——它包含槽位↔CLI 映射。**这是我的失误（筛查结果本应作为读取的闸门）。** 处理：

- 该映射**未被使用、未被记录、未在本报告或任何产物中出现**；
- baseline、候选评审、22 条核验、实质复核与评分**全部基于匿名 packet 完成**，且都在我看到该文件之前完成；
- `events.jsonl`（同样含身份信息）已筛查并**未读取**；
- 运行 `blind_state` 仍为 `SEALED`，未执行也未尝试揭盲。

---

## 10. 需要你决策的选项

| 选项 | 内容 | 我的判断 |
|---|---|---|
| **A. 接受现状** | 采用未冻结的 host verdict + scorecard + 本报告；身份保持封存 | 可行；结论本身证据充分（22/22 核验、四家一致），但排名在 run 内无权威 |
| **B. 授权重跑（同任务/同配置）** | 用已提交的 `1f77ea4` 在**干净工作树**上重跑 Deep/debate，预期 `B:F-002` 不再被标记 → 可冻结、可揭盲、可生成 arena 交付版本 | **推荐**；这是唯一能拿到"冻结+揭盲+正式交付"的路径。属新 run（新 run_id、新四个 worker），需你授权 |
| **C. 授权 `replay --slot B`** | 仅重跑 B 槽位以补上表头引用的 anchor | 不推荐：会改变候选基线，且是否重跑 Deep 链需另行确认；同时不解决 §7.2 |
| **D. 授权修仓库缺陷** | `_derive_contract_terms` 的同行约束（§7.2）、`_anonymous_projection` 错误文案（§6）、skill 禁读清单补 `telemetry.jsonl`（§7.6）、escalate trigger 缺口 | 本次**未做任何仓库修改**（`git status scripts/ schemas/` 为空，HEAD 由你推进） |
| **E. 授权记录 escalation** | 把本次阻塞写入 run 的持久记录 | 需接受 trigger 语义不精确（§7.6），故我未擅自记录 |

---

## 11. 产物清单

| 路径 | 内容 |
|---|---|
| `<SKILL_WORK>/TASK.md` | 冻结任务文件 |
| `<SKILL_WORK>/host-verdict.md` | 未冻结 host 裁决（含证明事实、驳回项、排名与理由、降级说明、业务结论） |
| `<SKILL_WORK>/host-scorecard.json` | 未冻结 scorecard（含 `winner_slot: "B"`、维度分、核验统计、Deep 链状态、冻结尝试结果） |
| `<SKILL_WORK>/final-report.md` | 本报告 |
| `.../skill-root2/runs/20261206-042522-6c83a509/judge/baseline.md` | 读候选前写下的 baseline |
| `.../judge/verification.md` | 逐条核验记录 + 两处仓库级缺陷 + 过程偏差披露 |
| `.../judge/packet/` | 匿名评审包（`index.md`、`task.md`、`input-manifest.json`、`candidate-A..D/`） |

**仓库状态**：未修改、未提交、未 push/merge；`scripts/`、`schemas/` 工作区干净；HEAD 在本次运行期间由 `c739695` 变为 `1f77ea4`（**由你提交**，非我）。
