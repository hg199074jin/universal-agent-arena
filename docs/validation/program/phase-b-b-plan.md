# Phase B-b 文件级任务与验收计划（V2.0b）— rev1

依据：`docs/implementation/full-program/03-phase-b-b.md`、spec、B-a 冻结契约（gate-matrix 记录 PARTIAL @98f136f，BA01–06 复审 PASS）。
前置：Gate B-a PARTIAL（D18：真实 HTTP API 子项 BLOCKED、BA-T12 待操作员人工核对、Windows BLOCKED 按 D06）；基线 `3ed52de` 全量 **360 tests OK**。
范围：BB01–BB06；BB-T01..BB-T15。不做 Task Pack 全套/Track（属 C/D）。

## 0. 环境与依赖事实

Python 3.15.2 标准库。DOCX 用 zipfile+ElementTree 最小解析（段落/表格映射；复杂修订/低置信 → `parse_status=unsupported` + coverage_limitations，ADR D16 沿用）。Office 导出 PoC：MD/JSON 统一源 → Word/Excel/PDF；**不安装** pandoc/LibreOffice/Typst 等全局软件；选定渲染路径前必须 Mac 实测，中文/长表/分页/字体可读；依赖锁定前不标 supported。可选 Docling/OCR/Tier2/代码 Fusion：独立 PoC + 授权，未启用标 `not_supported`，不阻断轻量核心。

## 1. 任务表（文件级）

### BB01 DOCX + ClaimGroup + 支持性（BB-T01/T02/T03）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/docx.py` | `read_docx(path, *, section=None, table_id=None)` → ParsedRange；zip 成员/解压上限（沿用 XLSX caps）；段落 pStyle/表格 tbl 映射；修订/低置信 → unsupported |
| `scripts/arena/evidence/claims.py` | L3 支持性 `check_support`（supported/contradicted/partial/unresolved）、L4 充分性 `check_sufficiency`（sufficient/insufficient/disputed）；保留反证与资料缺失；推断不冒充事实；Check 实体（derived check_id） |
| `scripts/arena/evidence/groups.py` | ClaimGroup={group_id,claim_ids,anchor_overlap,subject,period,amount/unit,mappings[{claim_id,relation,reason,confidence,review_status}]}；确定性预分桶（subject+period+unit 哈希）后**有限语义归并**（仅 anchor_overlap 高的组）；拆分/汇总多对多；歧义不强合并；不跨 trial 自由 claim_id 统计 |
| `tests/unit/evidence/test_docx.py`、`test_claims_groups.py`、`tests/fixtures/evidence/gen_docx.py` | BB-T01（错 locator 失败）、T02（引用存在但不支持→拒绝/未决，不因票数通过）、T03（A 拆3/B 汇总1、重叠/不同期/金额多对多） |

### BB02 Deep Review / Panel / Arbitration / Budget（BB-T04..T08）

| 文件 | 内容 |
|---|---|
| `scripts/arena/review/baseline.py` | 共享 Baseline：候选进入裁判前冻结（baseline_hash）；JudgeReview={role,rubric_hash,baseline_hash,candidate_hash,order_seed,scores,veto,evidence_refs,rationale} |
| `scripts/arena/review/challenge.py` | Top-K 争议（默认 5）→ 2 挑战者单轮质疑 → 复验 → 最多 1 次集中修正（新版本，原 hash 不变） |
| `scripts/arena/review/panel.py` | Judge Panel：Rule/Evidence-Domain/Red Team/Chief 按预算选择；独立上下文、顺序 seed、rubric 冻结、veto；不简单平均/多数票；身份泄露记 compromised，原裁决不覆盖 |
| `scripts/arena/review/arbitration.py` | 争议聚类 Dispute={group_ids,positions,materiality,challenges,resolution,unresolved_reason}；未决显式保留 |
| `scripts/arena/review/budget.py` | logical_stage_calls/api_requests/cli_invocations/turns/token 分列计量；上限（计划 11/上限 12、wall-clock 1800s、并发 4）运行前冻结；触顶停新增；权威预留/结算不依赖遥测；未知请求不自动重发 |
| `tests/unit/review/test_bb_*.py`、`tests/integration/test_deep_review_flow.py` | T04（多数错误少数独有正确→按证据保留）、T05（共享单基线/顺序 seed/匿名/锚点权重非法拒绝）、T06（预算触顶不无限重试、未处理争议可见）、T07（修订新版本原 hash 不变）、T08（篡改/提前揭盲拒绝） |

### BB03 Web 深度评审页（BB-T09/T10）

| 文件 | 内容 |
|---|---|
| `scripts/arena/web/static/app.js`、`index.html` | 评审三栏（原件/锚点/裁定）、证据页（待核实/反证）、交付页（版本/复验）；操作员改判留理由；位置可追溯不虚构坐标 |
| `scripts/arena/web/app.py` | `/exports`、`/apply` 端点（继承 A 认证/幂等/expected_version）；复验 → 新 DeliveryVersion、旧审批失效、Run 不回退、默认盲态合成 |
| `tests/security/test_web_deep_review.py` | T09/T10 契约 + 权限回归 |

### BB04 导出（BB-T11）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/export.py` | MD/JSON 统一源 → Word(docx 最小写)/Excel(xlsx 最小写)/PDF(HTML+打印 PoC)；结论/金额/限定语一致；公式注入与路径安全；导出新文件、覆盖需确认；选定路径锁定依赖 |
| `tests/unit/delivery/test_export.py`、`tests/fixtures/export/` | T11 同源一致性、中文可读/分页；负例：覆盖拒绝、公式注入拒绝 |

### BB05 Build Apply（BB-T12/T13）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/build_apply.py` | plan→preview→approve→apply→verify；approval 绑定 repo、target HEAD、计划 hash、结果 hash；dirty/HEAD 变化拒绝；不自动 stash/reset/push/merge；默认 Winner；失败保留 Winner/独立工作区与恢复证据 |
| `tests/integration/test_build_apply.py` | T12（dirty/HEAD 变/未批准→拒绝无修改；合法批准只应用精确计划）、T13（集成失败不合并） |

### BB06 可选 PoC（BB-T14/T15）

- 隔离 Tier2 / 实验代码 Fusion：独立 worktree PoC + 负例 + 平台/授权证据；未启用标 `not_supported`。
- 真实 Document/Build 各 ≥1 场 Deep 回归（BB-T15）——**真实 Deep 运行需预算授权记录，无记录记 BLOCKED 不自证**。

## 2. 事件与幂等（追加进 events.py）

| kind | key | visibility |
|---|---|---|
| BASELINE_FROZEN | `baseline-frozen:<run>` | private |
| DISPUTE_RECORDED | `dispute:<dispute_id>` | private |
| JUDGE_REVIEW_RECORDED | `judge-review:<run>:<role>:<order_seed>` | private |
| ARBITRATION_RECORDED | `arbitration:<run>:<version>` | private |
| REVIEW_BUDGET_REACHED | `budget:<run>:<metric>` | private |
| DELIVERY_EXPORTED | `export:<delivery_id>:<version>:<format>` | public |
| BUILD_APPLY_PLANNED/APPROVED/APPLIED/VERIFIED | `apply:<run>:<step>` | public（plan/verify public，approve/apply private→揭盲后投影） |

全部加入 `REQUIRES_IDEMPOTENCY`；不进入遥测流。

## 3. 冻结阈值（沿用 + B-b 新增）

沿用 B-a §7 全部。新增：DOCX zip caps 同 XLSX；Top-K=5；逻辑调用计划 11/上限 12；wall-clock 1800s；并发 4；导出单文件 ≤ 源文档 3×（防失控）；apply 审批 TTL 24h。

## 4. RED 证据与提交顺序

每个 BB 先 RED（ImportError/AttributeError 记录）再 GREEN；BB-T14/15 为验收/回归（ACCEPTANCE 标记，不自证 PASS）。

## 5. 授权状态与 Gate B-b 记录

- 真实 Deep 运行（BB-T15）、Office 导出渲染实测、Tier2/代码 Fusion：需预算/授权/实测记录；无记录 → 对应子项 **BLOCKED**。
- Gate B-b 预期 **PARTIAL**（BLOCKED 子项单列）；其余 BB-T01..T13 需全绿；PARTIAL→PASS 需用户授权记录 + 操作员核对。

## 6. 验收矩阵（BB-T01..T15）

| ID | RED 先证 | GREEN 断言 |
|---|---|---|
| BB-T01 | 无 docx reader | 章节/表格映射准确；错 locator → 明确失败；复杂修订 → unsupported |
| BB-T02 | 无 L3/L4 checks | 引用存在但不支持结论/缺反证 → 拒绝或未决；不因票数通过 |
| BB-T03 | 无 ClaimGroup | 拆3/汇总1、重叠/不同期/金额多对多；歧义保留不误合；不跨 trial 统计 |
| BB-T04 | 无 challenge | 多数错误、少数独有正确 → 按证据保留少数 |
| BB-T05 | 无 panel | 共享单基线、顺序 seed、匿名；锚点/权重非法 → 拒绝 |
| BB-T06 | 无 budget | 超 Top-K/触顶 → 不超冻结预算、不无限重试、争议可见 |
| BB-T07 | 无版本化修订 | 修订/仲裁 → 新版本、原 hash 不变；无新增证据停止 |
| BB-T08 | 无篡改检测 | 篡改/提前揭盲 → 拒绝；未决不宣称最终 |
| BB-T09 | 无三栏页 | 原件/锚点/待核实/反证可追溯；改判留理由 |
| BB-T10 | 无复验 | 复验 → 新 DeliveryVersion、旧审批失效、Run 不回退、默认盲态 |
| BB-T11 | 无 export | 同源 MD/JSON/Word/Excel/PDF 一致；中文/分页；拒绝覆盖/公式注入（实测子项无授权 BLOCKED） |
| BB-T12 | 无 apply | dirty/HEAD/未批准 → 拒绝无修改；批准只应用精确计划 |
| BB-T13 | — | 集成失败 → 不合并、保留 Winner/恢复证据 |
| BB-T14 | — | 可选 PoC 独立证据；未启用 not_supported |
| BB-T15 | ACCEPTANCE | 真实 Deep 双模式（待授权 BLOCKED 则单列） |

## 7. 流程门

1. 本 rev1 经独立审阅确认 → BB01 RED→GREEN 逐任务。
2. 完成后独立 Gate B-b 审阅 → PARTIAL/PASS 按 §5。
3. 通过后进入 C（Windows 子项 BLOCKED 不降标）。
