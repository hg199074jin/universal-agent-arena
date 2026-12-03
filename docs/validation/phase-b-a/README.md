# Phase B-a 验收与整改报告（V2.0a，2026-12-03）

分支 `feat/arena-v3-program`。计划：`docs/validation/program/phase-b-a-plan.md`（rev4）。

## 初始实施（BA01–BA06）

| BA | GREEN commit | 证据 |
|---|---|---|
| BA01 证据导入/锚点/放置 | 55a3873（RED 1edae75） | 12 tests；prepared-copy-only 导入；copy-only 放置；INGEST_FROZEN public |
| BA02 格式读取/检查 | 1f458d3（RED 0c276f2） | 35 tests；XLSX/PDF 上限与诚实 unsupported；负例 fixtures |
| BA03 HTTP Adapter + Review 1+1 | b92b9fc | 21 tests；canary 泄密扫描；R11a freeze 守卫 |
| BA04 Delivery/Decision | e845879 | 11 tests；版本冲突/替代语义 |
| BA05 Build 后置验证 | 71a77c7 | 4 tests；清理门禁与夹具隔离 |
| BA06 Web/CLI | 1f3de97 | evidence API + CLI e2e |

## 独立 Gate B-a 审阅（第一次）

magpie-reviewer 结论 **FAIL（暂记 PARTIAL）**，P1×5：

| P1 | 内容 | 状态 |
|---|---|---|
| P1-1 | Build ≥2 worker 导入时 linked-worktree `.git` **文件**导致跨根分歧（默认 4 agent 直接失败） | 已修复（6eab2dd + 回归测试） |
| P1-2 | Rule Judge 把锚点/文件数当作 judge 请求（>16 锚点文档假性 REVIEW_INCOMPLETE）；CSV 存在即误判 duplicate_payment_evidence → 假 DETERMINISTIC_FAILURE | 已修复（请求=3+checks；duplicate 需 rejected check） |
| P1-3 | 后置验证 FAILED/TIMEOUT 被 finalize_results 的 eligibility 重算覆盖（eligible 仍是 true） | 已修复（worker_eligible 增 postrun_verification 参数；TIMEOUT 标记） |
| P1-4 | supersede/validate/DELIVERY_VALIDATED 无调用方；二次交付被"已存在"拒绝 | 已修复（版本自增+自动 supersede 旧版、v<N>.md/json 不可变文件、validate 落盘、DELIVERY_VALIDATED） |
| P1-5 | worker-result.schema.json additionalProperties:false 拒绝 evidence_refs[].anchor_id | 已修复（1.0 兼容新增可选 anchor_id/input_snapshot_id） |

另修 gating P2：REQUIRES_IDEMPOTENCY 补 DECISION_RECORDED/BUILD_POSTRUN_VERIFIED/CHECK_COMPLETED；view 0600+2MiB 上限；
PDF 页上限生效、`/Type/Page` 不再匹配 Pages、文档级文本明确标注页级限制、CID 非 UTF-8 字面量跳过不产 mojibake；
XLSXcached cell_kind；csv row_id 与 ingest 对齐（1 基数据行）；fixture_hash 绑定内容；plan/preview 不再伪造 preview_ref；
Build L1 校验根改为冻结 worker 快照；web/CLI verify 记录 Check 并支持 claim_id；preview CSV 走 view；未知 run 404；
review 页内嵌锚点/复核/交付计划/裁定 UI；tautology 断言修复（源码行号逐条）。

## 补充回归测试（审阅要求 (a)–(e)）

- (a) `tests/integration/test_build_run.py`：2 worker Build 运行达 AWAITING_JUDGE，INGEST_FROZEN + BUILD_POSTRUN_VERIFIED（private）
- (b) `tests/unit/test_ba_remediation.py`：40 锚点大文档 review 完成（无假 DETERMINISTIC_FAILURE）；check 记录后 Evidence Judge 识别真 duplicate
- (c) postrun FAILED/TIMEOUT → eligible=false + reasons（最终删改）
- (d) 二次 build_delivery → v2、SUPERSEDED 事件、SUPERSEDED 文件、2×DELIVERY_VALIDATED、v<N> 文件不可变
- (e) validate_worker_result 接受 evidence_refs[].anchor_id（1.0 兼容）

## 残留（不阻塞 Gate B-a，按 D18）

- BA-T06 真实授权 HTTP API：BLOCKED（无授权记录）；DTO 上 judge-only adapter 已实现但无真实调用。
- BA-T12：自动化部分（CLI/Web E2E）完成；**操作员独立人工核对未完成 → 不自证 PASS**。
- Windows 子项：BLOCKED（无环境，D06）。
- BA03/BA04/BA05/BA06 无独立 RED commit（偏差 D20；BA01/02 有 RED）。
- 计划 §8 的本目录报告此前缺失，现补齐。

## 测试

全量 `PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`：340 → 343（第一次修复）→ **360+（整改后）**。
审查模型为独立 reviewer 模型（magpie-reviewer），与主开发模型分离（见 gate-matrix 记录）。
