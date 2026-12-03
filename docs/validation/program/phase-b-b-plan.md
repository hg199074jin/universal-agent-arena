# Phase B-b 文件级任务与验收计划（V2.0b）— rev2（审阅修复后）

依据：`docs/implementation/full-program/03-phase-b-b.md`、spec、B-a 冻结契约（gate-matrix 记录 PARTIAL @98f136f，BA01–06 复审 PASS）。
前置：基线 `dbf849d`（含 rev1 计划）全量 **360 tests OK，exit 0**（协调者运行，干净树）。
范围：BB01–BB06；BB-T01..BB-T15。不做 Task Pack 全套/Track（属 C/D）。

## 0. 环境与依赖事实

Python 3.15.2 标准库。DOCX 用 zipfile+ElementTree 最小解析（段落/表格映射；复杂修订/`w:ins`/`w:del`/内容控件 → `parse_status=unsupported` + coverage_limitations，ADR D16 沿用）。Office 导出 PoC：MD/JSON 统一源 → Word/Excel/PDF；**不安装** pandoc/LibreOffice/Typst 等全局软件；Typst 分支标 "not evaluated (install unauthorized)"；选定渲染路径前必须 Mac 实测（中文/长表/分页/字体），Windows 导出子项 **BLOCKED（D06）**；浏览器打印自动化路径沿用 D13 launchctl 路线，未实测前 PDF 标 `not_supported`。可选 Docling/OCR/Tier2/代码 Fusion：独立 PoC + 授权，未启用标 `not_supported`，不阻断轻量核心。

## 1. 任务表（文件级）

### BB01 DOCX + L3/L4 + ClaimGroup（BB-T01/T02/T03）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/docx.py` | `read_docx(path, *, section=None, table_id=None)` → ParsedRange；zip 成员上限同 XLSX（单成员超限 → `unsupported`，不截断）；段落 pStyle/表格 tbl 映射；tracked 修订/`w:ins`/`w:del`/内容控件 → unsupported |
| `scripts/arena/evidence/ingest.py`（接线，P1-1） | `.docx` → type `docx`；`_extract_docx_anchors` 分支（段落锚 `docx{path,block_index,section}`、表格锚 `docx{path,table_id,row?,col?,section}`）；`EXTRACTOR_VERSION="arena.evidence/1.1"`（解析器变化递增，D16）；1.0 锚点不宣称跨版本稳定 |
| `schemas/anchor.schema.json`、`schemas/evidence-ref.schema.json`（P1-1） | locator_type 枚举加 `docx`；payload `{path,block_index,table_id?,row?,col?,section}`；部分解析 DOCX 的 manifest-summary 行按 `parsed\|unsupported` 二选一（无法诚实分段 → unsupported 整文件） |
| `scripts/arena/evidence/claims.py` | L3 `check_support`（supported/contradicted/partial/unresolved）、L4 `check_sufficiency`（sufficient/insufficient/disputed）以 **SupportCheck/SufficiencyCheck 实体**输出（各自 derived check_id，rule_version `arena.evidence.claims/1.0`）；保留反证与资料缺失；推断不冒充事实 |
| `schemas/check.schema.json`（P1-2） | layer 枚举扩 L3/L4；新增 `support_status`/`sufficiency_status` 字段；`status` 保持 4 值枚举不变（B-a 兼容） |
| `scripts/arena/evidence/groups.py` | ClaimGroup 实体（见 §2 契约）；**确定性归并**（stdlib）：规范化 subject+period+unit 相等 AND anchor_overlap ≥ Y AND 语句相似度 ≥ X（字符 n-gram Jaccard）；X/Y 冻结于 §3（拟定需 PoC 校准）；任何模型归并为可选授权路径，默认 `merge_mode=deterministic`；拆分/汇总多对多；歧义不强合并；不跨 trial 自由 claim_id 统计 |
| `tests/unit/evidence/test_docx.py`、`test_claims_groups.py`、`tests/fixtures/evidence/gen_docx.py` | T01：生成 .docx 导入 ≥1 可解析 `type=docx` 锚点；tracked 修订/`w:ins`/`w:del` → unsupported 不伪造；1.0 锚点不宣称跨 1.1 稳定；错 locator → 明确失败。T02：引用存在但不支持结论/缺反证 → 拒绝或未决，不因票数通过；`kind=inference` 依赖事实级证据 → L3 ≤ partial、L4 携带 claim_kind；把推断标成事实 → rejected。T03：拆3/汇总1、重叠/不同期/金额多对多；阈值下归并为 no-op（不强制合并）；1→3 与 N→1 均发 mapping 行（relation ∈ split_of/aggregate_of/supports/contradicts）；不跨 trial 统计 |

### BB02 Deep Review / Panel / Arbitration / Budget（BB-T04..T08）

| 文件 | 内容 |
|---|---|
| `scripts/arena/config.py`（P1-3 启用） | 解除 Deep 守卫（仅 `strategy=review` 下可用）；新增校验字段 `review.deep.{top_k,planned_logical_calls,hard_cap,wall_clock_seconds,concurrency}`、`export.max_file_ratio`、`apply.approval_ttl_hours`；三处同步（config.schema.json、agents.example.json） |
| `scripts/arena/review/deep.py`（P1-4） | `run_deep_review(run_dir, ...) -> DeepReport`：有序阶段清单——① 首轮各角色独立分析（产出 Dispute.positions；**不生成 JudgeReview**——裁判从不早于基线）② 确定性校验（B-a L1/L2 复跑）③ 共享 Baseline 冻结（`BASELINE_FROZEN` 每 run 恰一次，spec「候选进入裁判前」）④ Top-K 争议 ⑤ 2 挑战者单轮质疑（产出 `Dispute.challenges`，非 JudgeReview）⑥ 复验 ⑦ ≤1 次集中修正（须引用首轮未见的 ≥1 evidence_ref，否则 `CORRECTION_NO_NEW_EVIDENCE` 拒绝，争议保持 unresolved_reason）⑧ 裁判/仲裁（**唯一**产生 JudgeReview 的阶段：role+order_seed+修正后 candidate_hash）⑨ 盲态合成 |
| `scripts/arena/review/baseline.py` | 共享 Baseline（`BASELINE_FROZEN`，private，key `baseline-frozen:<run>`）；JudgeReview={role,rubric_hash,baseline_hash,candidate_hash,order_seed,scores,veto,evidence_refs,rationale}（全部 JudgeReview.baseline_hash 相等） |
| `scripts/arena/review/challenge.py` | Top-K 争议（默认 5）→ 2 挑战者单轮质疑 → 复验 |
| `scripts/arena/review/panel.py` | Judge Panel：Rule/Evidence-Domain/Red Team/Chief 按预算选择；独立上下文、顺序 seed、rubric 冻结、veto；不简单平均/多数票；身份泄露记 compromised，原裁决不覆盖 |
| `scripts/arena/review/arbitration.py` | 争议聚类 Dispute={group_ids,positions,materiality,challenges,resolution,unresolved_reason}；未决显式保留 |
| `scripts/arena/review/budget.py`（含 M-13 承接：**worker-result 2.0 schema**（B-a 延后项）与 **blind 事实记录** `active_judge_unverified`/`judge_identity_sealed`/`operator_identity_visible`——T05 匿名依赖 blind 事实，实施或显式再延后） | logical_stage_calls/api_requests/cli_invocations/turns/token 分列；上限（计划 11/上限 12、wall-clock 1800s、并发 4）运行前冻结；触顶停新增；**优先预留裁决/交付预算**（spec line 20）；权威预留/结算不依赖遥测；未知请求不自动重发；CLI 内部轮次无法硬控（明示）；触顶后续作需新授权记录 |
| `scripts/arena/runner.py`（P1-3 派发） | `review_depth=="Deep"`（仅 strategy=review）派发 Deep 编排器；完成后 `run.manifest["review"]` 记录（R11a 保持） |
| `scripts/arena/judge_packet.py`（P1-3 冻结绑定） | Deep 冻结前置（完成 Deep 评审 + 仲裁已记录）；VERDICT_FROZEN payload 增 `arbitration_hash`、`judge_reviews_hash`、真实 `baseline_hash`（不再 None） |
| `scripts/arena/review/rule.py`（P1-2） | accuracy/veto 只统计 `layer in {L1,L2}`；L3/L4 实体不影响 B-a 评分（回归测试：追加 L3/L4 后 Rule Judge 报告不变）；L3/L4 行 `status=verified`（已评）或 `unsupported`（输入缺失），语义在 support_status/sufficiency_status |
| `docs/validation/program/state-machines.md`（**实施时必须实际写入 R11b 行**，Gate B-b 核验） | Run JUDGING→VERDICT_FROZEN 在 Deep 模式下的仲裁前置 |
| `tests/unit/runtime/test_poc_events.py`（M-1：断言无新事件 kind 进入 telemetry.jsonl）、`tests/unit/review/test_bb_*.py`、`tests/integration/test_deep_review_flow.py` | T04（少数独有正确由测试自算的确定性 check 裁定，非 fixture 标签）；T05（恰一次 BASELINE_FROZEN、全部 JudgeReview.baseline_hash 相等、裁判评修正后 candidate_hash、顺序 seed/匿名；锚点/权重非法拒绝）；T06（超 Top-K/触顶 → 不超冻结预算、不无限重试、未处理争议可见）；T07（修订/仲裁 → 新版本、原 hash 不变；无新增证据停止）；T08（篡改/提前揭盲拒绝；未决不宣称最终） |

### BB03 Web 深度评审页（BB-T09/T10）

| 文件 | 内容 |
|---|---|
| `scripts/arena/web/app.py` | `GET /api/v1/runs/{id}/review`（公开投影：Disputes resolution/unresolved_reason、仲裁版本、judge_reviews `{role,order_seed,veto,rationale}` 脱敏、pending = L3/L4 未决/不充分 + 反证引用）；复验 = `POST /verify` 后 `POST /deliver {mode:execute}`；`/exports`、`/apply` 继承 A 认证/幂等/expected_version；apply 仅允许于揭盲终态，公开投影仅 plan_hash/HEAD/counts |
| `scripts/arena/web/static/app.js`、`index.html` | 评审三栏（原件/锚点/裁定）、证据页（待核实/反证）、交付页（版本/复验）；操作员改判留理由；位置可追溯不虚构坐标 |
| `tests/security/test_web_deep_review.py`、`tests/unit/test_contract_schemas.py`（M-4） | T09/T10 契约 + 权限回归；新实体 schema（§2）全部入 `schemas/` |

### BB04 导出（BB-T11）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/export.py` | MD/JSON 统一源 → Word(docx 最小写)/Excel(xlsx 最小写)/PDF(HTML+打印 PoC)；结论/金额/限定语一致；公式注入与路径安全；导出新文件、覆盖需确认；导出单文件 ≤ 源文档 3×（拟定）；选定路径 Mac 实测后锁定依赖 |
| `tests/unit/delivery/test_export.py`、`tests/fixtures/export/` | T11 同源一致性、中文可读/分页；负例：覆盖拒绝、公式注入拒绝 |

### BB05 Build Apply（BB-T12/T13）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/build_apply.py` | plan→preview→approve→apply→verify；approval 绑定 repo（绝对路径 + `git rev-parse --git-common-dir`）、target HEAD、计划 hash、结果 hash；审批 TTL 24h（拟定），payload 携带 `expires_at`；dirty/HEAD 变化拒绝；不自动 stash/reset/push/merge；幂等键 `apply:<run>:<step>:<plan_hash>`（P1-6）；**部分失败语义（P1-7）**：apply 前置写 `runs/<id>/apply/<plan_hash>/preimage/`（全部待改文件字节副本 + `git status --porcelain` + HEAD）；逐文件原子 tmp+rename 定序写 + 追加式 `applied.jsonl`；失败即停、不回滚尝试，发 `BUILD_APPLY_FAILED`（含已应用文件清单）；恢复证据 = preimage + applied 清单 + Winner 快照引用；默认 Winner；代码 Fusion 可选、用户选 hunk/单 Agent 重写、独立集成 worktree 复验，失败保留 Winner |
| `tests/integration/test_build_apply.py` | T12（dirty/HEAD 变/未批准→拒绝无修改；批准只应用精确计划；失败→preimage+清单+不停手）；T13（集成失败 → 不合并、保留 Winner/恢复证据。**RED 先证**（ImportError），非 ACCEPTANCE） |

### BB06 可选 PoC（BB-T14/T15）

- 隔离 Tier2 / 实验代码 Fusion：独立 worktree PoC + 负例 + 平台/授权证据；Tier2 仅隔离负例实测通过后标 `held_out_verified`，否则 Tier1 可信任务且风险阻断（M-9）；未启用标 `not_supported`。
- 真实 Document/Build 各 ≥1 场 Deep（BB-T15）——**真实 Deep 运行需预算授权记录，无记录记 BLOCKED 不自证**（ACCEPTANCE 标记）。

## 2. 契约与事件

实体 schema（B-a 一实体一 schema 惯例，`schemas/`）：ClaimGroup、Dispute、JudgeReview、Baseline、ApplyPlan/Approval、ExportRecord、`SupportCheck`/`SufficiencyCheck`（混合：check.schema layer 枚举扩 L3/L4 + support_status/sufficiency_status 字段）。

事件（events.py:43-65 `REQUIRES_IDEMPOTENCY`；遥测不感知该集合，新增 kind 需断言测试）：

| kind | key | visibility |
|---|---|---|
| BASELINE_FROZEN | `baseline-frozen:<run>` | private |
| DISPUTE_RECORDED | `dispute:<dispute_id>` | private |
| JUDGE_REVIEW_RECORDED | `judge-review:<run>:<role>:<order_seed>` | private |
| ARBITRATION_RECORDED | `arbitration:<run>:<version>` | private |
| DEEP_REVIEW_COMPLETED | `deep-completed:<run>` | private |
| DELIVERY_EXPORTED | `export:<delivery_id>:<version>:<format>` | public |
| BUILD_APPLY_PLANNED/APPROVED/APPLIED/VERIFIED | `apply:<run>:<step>:<plan_hash>` | public（plan/verify public；approve/apply private→揭盲后投影） |
| BUILD_APPLY_FAILED | `apply-failed:<run>:<plan_hash>` | private |
| APPLY_REJECTED | `apply-rejected:<run>:<plan_hash>:<reason>` | private |
| EXPORT_REFUSED | `export-refused:<delivery_id>:<version>:<format>:<reason>` | private |
| REVIEW_BUDGET_REACHED | `budget:<run>:<metric>:<cap>`（cap 入键避免授权续作后二次 REACHED 误 409） | private |

## 3. 阈值与来源（P1-8）

| 项 | 值 | 来源 |
|---|---|---|
| 沿用 B-a §7 全部（摘要 2MiB、read_range 64KiB/500 行、PDF 200 页/32MiB、manifest 2000 文件、XLSX zip caps、HTTP 1MiB/120s、ingest 300s、review 16/8） | — | 沿用 B-a §7（g0-closure P1-07 冻结） |
| DOCX zip caps（成员/单成员/总量/压缩比） | 同 XLSX caps | 沿用 B-a §7；单成员超限 → unsupported（不截断） |
| Top-K / 计划调用 / 上限 / wall-clock / 并发 | 5 / 11 / 12 / 1800s / 4 | spec 拟定可配置值——**PoC 校准后、运行前冻结** |
| 导出单文件 ≤ 源文档 3× | 3× | **本计划拟定（需 PoC 校准）** |
| apply 审批 TTL | 24h | **本计划拟定（需 PoC 校准）** |
| ClaimGroup 归并阈值 X（语句相似度）/ Y（anchor_overlap） | 0.6 / 0.5 | **本计划拟定（需 PoC 校准；默认 deterministic 模式生效）** |

## 4. RED 证据与提交顺序

每个 BB 先 RED（ImportError/AttributeError，命令+exit code+failing test names+HEAD 记录，BRE commit 先于 GREEN commit）再 GREEN；BB-T14/15 为验收/回归（ACCEPTANCE 标记，不自证 PASS）；BB-T13 同 T12 走 RED。

## 5. 授权状态与 Gate B-b 记录

- 真实 Deep 运行（BB-T15）、Office 导出渲染实测、Tier2/代码 Fusion：需预算/授权/实测记录；无记录 → 对应子项 **BLOCKED**。
- Gate B-b 预期 **PARTIAL**（BLOCKED 子项单列）；其余 BB-T01..T13 需全绿；PARTIAL→PASS 需用户授权记录 + 操作员核对（BA-T12 人工核对与 HTTP API 授权记录同时为 B-a/B-b 共同前置）。
- 证据目录：`docs/validation/phase-b-b/`（spec §46；沿用 phase-b-a/README.md 先例）。

## 6. 验收矩阵（BB-T01..T15）

| ID | RED 先证 | GREEN 断言 |
|---|---|---|
| BB-T01 | 无 docx reader/ingest 接线 | 章节/表格映射准确；错 locator → 明确失败；tracked 修订/`w:ins`/`w:del` → unsupported；1.0 锚点不宣称跨 1.1 稳定 |
| BB-T02 | 无 L3/L4 checks | 引用存在但不支持结论/缺反证 → 拒绝或未决；不因票数通过；推断依赖事实级证据 → L3≤partial；推断标事实 → rejected |
| BB-T03 | 无 ClaimGroup | 拆3/汇总1、重叠/不同期/金额多对多；阈值下 no-op 归并；mapping 行完整；不跨 trial 统计 |
| BB-T04 | 无 challenge | 少数正确由测试自算确定性 check 裁定；多数错误被否决 |
| BB-T05 | 无 panel/deep | 恰一次 BASELINE_FROZEN；全部 JudgeReview.baseline_hash 相等；裁判评修正后 candidate_hash；顺序 seed/匿名；锚点/权重非法拒绝 |
| BB-T06 | 无 budget | 超 Top-K/触顶 → 不超冻结预算、不无限重试、争议可见 |
| BB-T07 | 无版本化修订 | 修订/仲裁 → 新版本、原 hash 不变；无新增证据停止（CORRECTION_NO_NEW_EVIDENCE） |
| BB-T08 | 无篡改检测 | 篡改/提前揭盲 → 拒绝；未决不宣称最终 |
| BB-T09 | 无三栏页/无 review 投影 API | 原件/锚点/待核实/反证可追溯；改判留理由 |
| BB-T10 | 无复验触发 | 复验 = verify→deliver execute → 新 DeliveryVersion、旧审批失效、Run 不回退（R17）、默认盲态 |
| BB-T11 | 无 export | 同源 MD/JSON/Word/Excel/PDF 一致；中文/分页；拒绝覆盖/公式注入（实测子项无授权 BLOCKED） |
| BB-T12 | 无 apply | dirty/HEAD/未批准 → 拒绝无修改；批准只应用精确计划；失败 → preimage+applied 清单、不回滚（不停手，冻结语义） |
| BB-T13 | 无 apply（同 T12 RED） | 集成失败 → 不合并、保留 Winner/恢复证据 |
| BB-T14 | — | 可选 PoC 独立证据；未启用 not_supported；Tier2 held_out_verified 标注规则 |
| BB-T15 | ACCEPTANCE | 真实 Deep 双模式（待授权 BLOCKED 则单列） |

## 7. 流程门

1. 本 rev2 经复审确认 → BB01 RED→GREEN 逐任务。
2. 完成后独立 Gate B-b 审阅 → PARTIAL/PASS 按 §5。
3. 通过后进入 C（Windows 子项 BLOCKED 不降标）。
