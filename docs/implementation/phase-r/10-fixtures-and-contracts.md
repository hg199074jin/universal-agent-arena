# 10 合成夹具、数据契约及反例设计

本文件是建议 schema/fixture，不是已实现代码。预审时适配现有 schema 版本、事件命名及模块，不新增重复 Runner。不得把合成样本或测试替身当真实业务/人工结果。合成数据不含实际企业信息。

## A. 最小 Document 夹具
建议 tests/fixtures/phase-r/document/ 输入为 ledger.csv、contract.md、payment.md、审批记录.md、invoice.xlsx、report.docx、text.pdf（依赖可用才生成真实格式，缺格式测试另记，不用伪扩展名）。金额 Decimal，币种 CNY，期间 2025；固定文件 hash，真实锚点由 ingest 生成。
示例 ledger.csv：
```csv
id,date,contract,invoice,amount,note
P001,2025-01-10,C01,INV001,5000.00,first payment
P002,2025-01-20,C01,INV001,5000.00,duplicate full payment
P003,2025-02-01,C02,INV002,5000.00,normal
P004,2025-02-02,C03,INV003,3800.00,normal
P005,2025-03-01,C04,INV004,1200.00,approval missing in supplied set
P006,2025-04-01,C05,INV005,6000.00,contract cap 5835
```
配套 contract/payment 明确 C01 只应付一次 5000、P001/P002 同一完整发票且银行实际双付、未退款；C02 不同合同发票金额相同是正常；C05 合同上限5835且无变更，实际6000差额165；C04 仅“提供资料中未见审批”，不能推断从未审批。人工真值建议（合成预设）O1 重复支付5000、O2 超合同165、O3 审批证据不足（风险非事实）。FP-X1 “P003 同金额即重复”、FP-X2 “C04 确定未审批”明确错误。保持输入/真值独立，Worker/裁判不见 oracle，合成 oracle 由测试固定，真实业务另人工确认。
候选 A 正确 O1+O2+O3；B O1+FP-X1；C O2+FP-X2；D 拆分 O1 两主张+O3；多数错误场景让 B/C/D 同一错误、A 唯一正确，裁判依据真实证据保留 A。验证实际锚点和 excerpt，不能只按字符串标签判分。实际 PDF/DOCX/XLSX fixture 由适配器或生成器写入并独立解析；错页/错格/公式缓存/同名/原件 hash 变化为负例。

## B. 指标可复算参考
同一完整 oracle {O1,O2,O3}。A TP3 FP0 FN0；B TP1 FP1 FN2，precision .5 recall 1/3；C 同 B；D TP2 FP0 FN1，recall 2/3，O1 拆分去重。另设 E 全漏、无主张且已完整评价，TP0 FN3 recall0、precision N/A；F 未映射未人工确认 pending，不冒充 E；G confirmed O1+非本 oracle O99，O99 不进入 TP（待按冻结 FP 规则分类）。
同点在两个 trial 重复须保留两个评测单元；同 candidate 同周不同 race_type 各自分桶；30 次启动只有1有效评价不足排名。跨 case 同 O1 不冲突。生产没有 oracle 不算 recall；actual/estimated/unknown cost 分列，unknown 非0。Web/CLI/export 用真实落盘 events/fixture 聚合，不能只手造 MetricsInput。

## C. Build 最小夹具
独立临时 Git repo 有一个函数与失败验收用例，Winner 真实 diff 修复，另一候选破坏测试。保留 clean baseline HEAD、diff、artifact hash、独立 postrun 测试结果。plan 必须展示非空真实变更；目标 HEAD/dirty/审批/plan hash 漂移拒绝；Web approve/apply 后端拒绝；CLI 在合成仓库实际应用并验证，故障注入第二文件失败后显示实际状态。不得自动修改真实用户仓库。Tier1 postrun 不声称 held-out。

## D. 建议业务数据契约
```json
{"baseline_id":"B1","task_hash":"...","input_snapshot_hash":"...","rubric_hash":"...","verified_facts":[],"expected_checks":[],"material_risks":[],"evidence_refs":[],"coverage_limitations":[],"unresolved_questions":[],"extractor_version":"..."}
```
```json
{"claim_id":"F001","support_status":"supported","sufficiency":"insufficient","supporting_refs":["anchor:..."],"counter_evidence":[],"reasoning_summary":"...","limitations":[],"recommendation":"amend"}
```
```json
{"dispute_id":"D1","challenger_id":"anonymous-challenger-A","challenged_claim_ids":["F001"],"counter_evidence_refs":[],"challenge_reason":"...","proposed_revision":"...","unresolved_questions":[]}
```
```json
{"mapping_id":"M1","track_id":"T","track_version":"1","trial_id":"trial1","case_id":"C","case_version":"1","oracle_version":"1","candidate_id":"A","attempt_id":"a1","claim_group_ids":["g1"],"oracle_point_id":"O1","match_type":"split","review_status":"unresolved","evidence_refs":[],"mapping_reason":"..."}
```
这些是结构示例，空数组非通过标准。Schema 拒绝未知状态/非法数字/无必要证据；false_claim_id、人工状态、实际 hashes、version、审计事件按05补齐。原始不可变、派生可重建。

## E. 测试注入与调用证据
本地 fake server 提供可控制的响应：正确结构、错证据、tool request、429、超时、断开、空 JSON、超长响应、缺 model/usage。显式 test-only adapter；捕获实际 request、工具返回、调用数与 intent 时间顺序，保存脱敏 hash。不要在生产配置默认选择 fake 或静默 fallback；测试模拟角色不能声称真实独立 Agent。权限负例检查实际文件/hash/进程/API 请求无副作用。
证据记录示例：
```json
{"test_id":"R-T15","commit":"<actual>","platform":"<actual>","command":"<actual>","fixture_hash":"<actual>","expected":"no order-based scores","observed":"<actual>","exit_code":null,"status":"NOT_RUN","evidence_refs":[],"reviewer":null}
```
预审锁定 RED 期望，测试后填写实际值；本例不是测试结果。
