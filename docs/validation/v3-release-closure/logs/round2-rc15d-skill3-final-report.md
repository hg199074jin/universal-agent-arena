赛马完成。Run `20261206-045731-e65dc84e`，Deep/debate，四 Agent 全部成功，盲态 SEALED → 冻结 → 揭盲，仓库未改动（HEAD 仍为 `1f77ea4`）。

## 业务结论（四家一致，且与证据相符）

| 项 | 值 | 精确出处 |
|---|---|---|
| 合同金额 | USD 10,000 | `contract.md` 第 5 行 `Fee: USD 10,000.` |
| 已记录付款 | USD 12,000 | `payments.csv` 第 2 行（数据行 r1）`amount_usd` = `12000` |
| **有证据支持的差异** | **+USD 2,000**（12,000 − 10,000，费的 20%） | 仅由上述两个引用值算出 |
| 到期日 | **不可计算** | `contract.md` 第 6 行 + `acceptance-note.txt` 第 1 行：30 天自验收起算，验收日期未记录 |
| 合同↔付款关联 | **未建立** | 付款行只有 P-001 / INV-001 / BT-9001，无合同号；合同无付款/发票/银行引用 |
| 缺失记录 | INV-001 发票、BT-9001 银行凭证、修订、签字 | 全部按"缺失记录/局限"报告 |

**四家均未推断欺诈、挪用、故意多付、逾期、交付完成或收入错报。61 条引用摘录经我独立逐字核对，0 条伪造。**

## Verdict / Scorecard（揭盲前冻结）

| 名次 | 槽位 | 证据/30 | 准确/25 | 覆盖/20 | 边界/15 | 清晰/10 | 总分 |
|---|---|---|---|---|---|---|---|
| 1 | **D** | 29 | 24 | 20 | 14 | 10 | **97** |
| 2 | A | 29 | 25 | 18 | 15 | 9 | **96** |
| 3 | B | 29 | 25 | 17 | 15 | 9 | **95** |
| 4 | C | 12 | 23 | 13 | 13 | 7 | **68** |

**揭盲：A=agy，B=claude，C=codex，D=opencode。胜者 opencode。**

- **D 胜在"无法确定之事"的覆盖**：30 天是日历日还是工作日未约定；不存在任何替代计时基准（无开票期限、无固定付款日、无逾期后果）；付款行无币种字段（USD 仅来自列名）；20% 比例"与 20% 上浮算术一致"但明确标注为未验证假设；交付完成不可判定单列为 F-007（仲裁 accepted）；2,000 未分配残值单列为 F-008。
- **A 证据密度最高**（19 条引用全带 anchor + snapshot），唯一把"无交叉引用键"作为独立 **fact**（F-06，4 个 anchor，仲裁 accepted）；独占局限：付款日期语义（发起/结算/记账）、费是否含税、付款方/收款方未识别。
- **B 最保守**：把 +2,000 定为 **inference**（因比较预设了未建立的关联），唯一主动披露自身验证边界（CSV 表头无 anchor），自报测试含可执行 anchor 核对脚本。覆盖较窄故第三。
- **C 垫底的原因不是内容错**——它的算术、边界表述、15 条摘录全部正确。**是它没有任何 anchor 绑定**：15 条引用全部缺 `anchor_id` 与 `input_snapshot_id`，且 `relative_path` 写成 `input/contract.md`。冻结 anchor 层 15 条全部 `anchor id does not resolve`，**0 次检查被执行**，6 条 claim 全为 `unresolved`，Deep 链的 correction 步骤遂将 C:F1–C:F6 全部撤回（v1→v2），理由是它们均与 A/B/D 已验证锚定的 claim 重复，撤回不损失任何有支持的内容。

## 必须披露的两处验证分歧与退化

1. **验证层分歧（决定本次排名的关键）**：legacy `arena.py verify --slot C` 对 C 的 6 条全部返回 `verified`（该路径直接比对 path+locator+excerpt，容忍 `input/` 前缀和空 anchor）；冻结 anchor 层对同样 6 条全部 `unresolved`。两者各自为真，我以冻结 anchor 层为准——Deep 链依赖它，无法绑定的 claim 根本无法被评估。
2. **确定性基线读不出合同金额**：`review/baseline/baseline.json` 记录 `coverage_limitations: ["contract-named files were supplied but no contract amount could be read"]`，只产出 1 条 expected check（`row:P-001 = 12000.00`）。contract-terms 抽取器没解析出费用。削弱的是基线，不是候选——费用 anchor 存在且四家都正确引用。
3. **`acceptance_argv` 未配置**（config 中为 `null`），四份 `verification.json` 均为 `NOT_VERIFIED / acceptance_argv_not_configured`。**没有任何独立验收命令运行过**，合格性来自 schema 与完成度，不是执行的验收检查。
4. `report.rule` 五个维度全 100.0，但那是**运行级**规则分、无分槽位明细，不具区分度，**未用于排名**。`rank: null` 是 Deep 的设计（不做四选一评分面板），排名是我作为 judge 给出的。
5. 5 个 dispute、每个 2 个 challenger，**无一提出的质疑**、无少数意见；5 项仲裁全部 accepted。无质疑不等于独立确认，我没有把它当作确认。

## 交付报告状态

`deliver --mode plan` 显示：22 条 claim 全部 `unresolved — no operator decision yet`，`body_claims: []`。正式导出（Word/Excel/PDF/Markdown/JSON）需要先由操作者用 `arena.py decision --claim <id> --decision-type accept|reject|amend|override --reason …` 逐条记录裁决。**这是操作者职权，我没有代你记录。** 需要我按上述 verdict 起草这 22 条 decision 的理由文本、或直接执行导出，告诉我即可。

产物位置：
- `<WORK_DIR>/TASK.md`
- `…/skill-root3/runs/20261206-045731-e65dc84e/judge/` → `baseline.md`（候选前独立基线）、`verification.md`、`verdict.md`、`scorecard.json`、`freeze.json`
- `freeze.json`：`verdict_sha256 6234885f…`、`scorecard_sha256 b7b0eb9b…`、`baseline_hash 365b8074…`、`arbitration_hash 48debc39…`、`judge_reviews_hash 29e90387…`

全程未读取 `telemetry.jsonl`、`blind-map.json`、`worker-runtime.json`、`workers/`、`manifest.json`、`progress-map.json` 或任何身份映射；`blind_compromised: false`。
