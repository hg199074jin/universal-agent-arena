# 12 竖切片执行清单、参考输入和标准产物

这份文件把大任务变成可以直接执行的开发顺序。不要让各 Agent 分别完成整模块后再试图集成；每个切片都必须连生产者、消费方、真实入口、负例和业务产物一起提交。以下是已有 S01–28/R-T 的细化，不是新功能或追加门禁。

| 切片 | 修改顺序及文件 | 当场必须展示 | 关联 S |
|---|---|---|---|
| V0 基线 | 原全量 suite；读取09–12/原矩阵；固定HEAD、RED | 实际失败/skip、证据台账、Pack未验收硬拒绝 | S28准备 |
| V1 权威事务 | events.py→lifecycle.py→budget.py→strategy/budget.py→runner真实 launch | 两独立进程只获一次最后额度；未知不重发；同版本冲突写只一次 | S10–12 |
| V2 协议调用 | http_api.py→evaluators.py→真实 local server | 服务收到请求前 intent已存在；OpenAI/Anthropic body/tool loop、usage/observed | S04–06 |
| V3 基线与 Standard | baseline.py→evidence.py→runner→judge_packet | 1 Worker+真实独立HTTP；独立事实/金额、缺裁判不freeze | S01–03 |
| V4 Deep与交付 | deep.py→snapshot→evaluators.py→arbitration→version/synthesis→export | V1误报撤回、V2新主张复验、实际后续请求及报告正文 | S07–09 |
| V5 scope+Build | auth/app/CLI→真实 freeze winner binding→plan/apply | A只读隔离B；合法Document写；真实Build diff+CLI执行 | S13–14 |
| V6 每试验指标 | mappings/track/golden→aggregation/metrics→CLI/Web/backup | 同trial双候选、partial/zero recall、真实不同cohort/画像/趋势 | S15–17 |
| V7 三臂 | comparison.py→真实V1原生CLI→normalized result→evaluation→报告 | 独立root、同输入、真实终态、可复算三臂结果 | S18–19 |
| V8 Pack | loader→app.py→app.js→实际 start | preview/confirm/atomic import/使用；恶意负例 | S20–21 |
| V9 证据和交付Web | claims/preview/review/decision→renderEvidence→renderDelivery→export/download | 实际用户点击、原件、改判、下载解析 | S22–23 |
| V10 其他页及浏览器 | Agent/History/Pack/任务联动→tests/browser | 七页真实操作、实际数据及下载，失败清理 | S24–25 |
| V11 全链终审 | 合成总demo、Office、真实授权probe/平台、原矩阵 | 输入输出哈希、独立复算、最终冻结SHA；缺项诚实 | S26–28 |

V1/V2/V3 为先决依赖；V5 可与 V6 独立并行，V8可先准备但写路径须授权/CAS就绪。不要在 V4 完成后把 V6/V9 作为“已完成待验”；每切片验收通过后自动继续。只针对有依赖的失败暂停，其余继续；不无限追加优化。切片 reviewer 在开工前确认 RED 样本/期望，在提交后检查完整调用链。每切片独立证据可供下一次上下文直接复用。

## A. 合成材料（明确事实，非真实企业）
复用原 phase-r/10-fixtures-and-contracts.md 的数据语义，实际生成输入文件。示例最小 ledger.csv：
```csv
id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
```
contract.md 必须明确 C01/INV001 合同总额5000且仅一次应付、C02/INV002 合法单次5000、C03合法3800、C04合法1200、C05合同上限5835且无变更。payment.md 独立证实 P001/P002 均实际全额支付、未退款或冲销，P006实际6000，C02等实际正常。approval.md 明确仅所提供资料中没有 C04 审批记录，不能认定从未审批。实际 PDF/XLSX/DOCX 使用真实格式适配器生成并独立读取，缺工具单列，不用伪扩展名。使用真实 ingest 生成 anchor IDs，不能硬编码假 A1 指向不存在原文；oracle 在独立 test scoring 目录，不送 Worker/裁判。
独立 baseline（不读候选/Oracle）至少从合同与付款核算 P001+P002=10000，C01应付5000，差额5000；P006 6000−5835=165；P003虽同金额但不同合同发票，不能据此判重复；C04 资料限制。使用 Decimal("6000.00")-Decimal("5835.00")。实际 evidence_refs 由真实行/段 anchor 决定，保存 check_ids、输入 hash。
Oracle O1 重复支付5000；O2 超合同165；O3 C04审批资料不足风险。FP-X1 C02同金额即重复；FP-X2 C04确定未审批。固定规则：O1/O2事实、O3风险，措辞不足不算同一个结论；FP 单位是独立错误主张。合成模拟角色输出要显式 test-only，不证明真实模型智能；用真实 Runner/HTTP/工具/冻结/导出链证明软件。

## B. Deep V1/V2 验收样本（期望，不是实测）
V1 候选 A: O1+FP-X1（含错误主张 X）；B/C/D 可安排同一错误，制造多数错误少数正确。质疑实际引用 C02、不同 invoice 与付款记录；修正撤回 X 并增加 Y=O2（合法新 C05合同锚点+P006）；另一新主张引用不相关 C03 anchor 必须拒绝。V2保留 O1、加入 O2、将 X 标 withdrawn，O3 若审阅证据不足以支持确定违法则只列风险/未决。真实后续 evaluator request 和最终 document model 均包含 V2 hash 及 V2 内容，不能只有 hash。
最终报告参考正文（文案允许同义，事实/金额/证据/限制必须等价）：
### （一）存在重复支付款项5,000.00元
C01合同约定该发票仅应支付5,000.00元。经核对合同及付款明细，P001、P002均对应INV001，实际支付合计10,000.00元，且未见退款或冲销，超出应付金额5,000.00元。
证据：实际合同段落、P001/P002行及支付确认的真实锚点（由系统填入）。
建议：核实并追回重复支付款项，完善付款与发票核对机制。
### （二）合同款项超额支付165.00元
C05合同约定最高支付金额5,835.00元，未见合同变更，P006实际支付6,000.00元，超出合同上限165.00元。
证据：实际合同段落、P006行及付款记录。
建议：核实超额原因，按合同约定整改。
### 资料限制（如适用）
C04审批资料在已提供材料中未见，不足以认定实际未经审批，需进一步核实。
正文不得包含“C02重复支付”或“C04确定未审批”；若保留撤回记录，应在独立审核日志，不是报告事实。独立测试解析 JSON、MD、DOCX/XLSX/PDF（实际已支持）比对 5000/165、refs、正确语义，不能只 assert 文件存在或报告包含“included”。

## C. 指标独立复算矩阵
同一 oracle O1/O2/O3；下列为固定测试期望，而非预先规定真实 V3 必须获胜。
| 样本 | 真正完成评价时的候选 | TP | FP | FN | Precision | Recall |
|---|---|---:|---:|---:|---:|---:|
| A | O1,O2,O3 | 3 | 0 | 0 | 1 | 1 |
| B | O1,FP-X1 | 1 | 1 | 2 | 0.5 | 1/3 |
| C | O2,FP-X2 | 1 | 1 | 2 | 0.5 | 1/3 |
| D | O1拆分两条,O3 | 2 | 0 | 1 | 1 | 2/3 |
| E | 已完整确认无正确发现/无主张 | 0 | 0 | 3 | null | 0 |
| F | 仅部分人工核对 | — | — | — | pending | pending |
| G | 无oracle | — | — | — | null | null |
实际三臂可用 A/B/D 或任意可控制测试替身，另设计 V3 更差场景证明不预设胜者；必须从三个真实程序输出独立复算，而不是把本表直接写入指标结果。不同 candidate 同 trial O1 不冲突；两个 trial 各 O1 独立计；Production一个样本与 Track另两个样本实际过滤，不能同结果换标签；30启动1可评不排名。

## D. 最小 reviewer 交付格式
每切片一条记录：source_sha / test_id / real entry command / fixture_hash / RED observed / GREEN observed / producer artifact path+hash / consumer request or read proof / final output facts / independent reviewer findings / blocker。示例“V4：V1含 X，V2撤回；真实 HTTP request claims 无 X 有 Y，文档解析确有165及 P006 anchor，旧候选hash未变”，必须提供实际证据路径。禁止只有“修复成功”“检查通过”“代码已接线”。
最终 reviewer 再从原 S01–28 逐条独立检查输出（不是复用上一轮缺陷清单）；可在不耗费真实模型的合成 server 上重跑。原 R-T01–50 与其他阶段回归仍有效。只有实际代码证据、用户操作链、未完成项一致才允许 CODE PASS；如果仍缺内部功能，如实停止 FAIL/INCOMPLETE，不为获得 PASS 改验收。
