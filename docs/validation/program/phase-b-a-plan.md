# Phase B-a 文件级任务与验收计划（V2.0a）

依据：`docs/implementation/full-program/02-phase-b-a.md`、`GOAL.md`、Gate A 冻结契约（state-machines/api-contract/plan-task-details）。
状态：PLAN（待独立审阅后实施）。前置：Gate A PASS（commit 54a2839；全量 262 OK）。
范围：BA01–BA06；对应 BA-T01..BA-T13。不做 Deep/多裁判团/DOCX/Ocr/Office 导出/Apply。

## 0. 环境与依赖事实（不安装全局软件）

本机 Python 3.15.2 标准库可用；`openpyxl`、`pypdf`、`pdfplumber` **均未安装**，且无安装授权 → 不 pip 安装、不引入重型依赖。实现策略：

- CSV/TXT/MD/Git/Test：纯标准库。
- XLSX：`zipfile` + `xml.etree` 最小解析（sharedStrings、sheet cells、公式与 cached value 区分）；复杂特性（合并单元格样式、宏、外部链接）→ `coverage_limitations`，不伪造。
- 文本 PDF：最小标准库解析器仅支持未压缩或 Flate 压缩内容流中的字面量文本（Tj/TJ）；加密/扫描件/复杂 CID 字体 → `parse_status=unsupported` 或页级 `coverage_limitations`，**绝不伪造文本**。若评审要求完整 PDF，则该项标 BLOCKED（无授权依赖）并单独记录。
- 数值：`decimal.Decimal`；可复算条件/舍入/单位显式记录。

## 1. 文件级任务（BA01–BA06）

### BA01 证据导入 + 锚点（BA-T01/T02）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/__init__.py` | 包导出 |
| `scripts/arena/evidence/ingest.py` | `ingest_snapshot(input_manifest, run_dir) -> EvidenceSnapshot`：对冻结 snapshot 生成证据域；`manifest_summary()` 输出 file_id/relative_path/type/size/hash/page_count/sheets/columns/rows/parse_status/coverage_limitations；大文件按页/表/区间分块；同一 snapshot 对所有 Worker 复用；写 `runs/<id>/evidence/manifest-summary.json`（0600） |
| `scripts/arena/evidence/anchors.py` | `build_anchor_dictionary(snapshot) -> dict[anchor_id, Anchor]`；`render_readable_view()` 生成带 anchor 标记的分页视图；`anchor_id` 稳定（file_id+locator hash）；`resolve_anchor(anchor_id) -> Anchor`；`EvidenceRef` 构造/校验：`{anchor_id,input_snapshot_id,source_hash,extractor_version,locator,content_hash}`；V1 旧引用 → `locator={type:"legacy",raw:...}`, `verification=unverified` |
| `schemas/evidence.schema.json` | EvidenceRef / Anchor / manifest_summary 契约（版本化 v1） |
| `scripts/arena/runtime/events.py`（扩展） | 新事件 kind 常量：`INGEST_FROZEN`, `CHECK_COMPLETED`, `REVIEW_COMPLETED`, `DECISION_RECORDED`, `DELIVERY_VALIDATED`（envelope/幂等沿用） |
| `runner.py`（接入） | 输入冻结后（INPUT_FROZEN 前）生成 evidence snapshot 并 `INGEST_FROZEN`（幂等 key `ingest-frozen:<run>`）；fixture/输入 hash 变化 → 拒绝正式验收 |
| `tests/unit/evidence/test_ingest.py`、`test_anchors.py` | BA-T01/T02（见 §3） |

### BA02 证据核验与格式（BA-T03/T04/T05）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/formats.py` | 各格式 reader：`read_text/markdown`, `read_csv`, `read_xlsx`（标准库最小解析）, `read_pdf_text`（最小/不支持明确标记）, `read_git_ref`, `read_test_ref`；统一返回 `ParsedRange{locator,text_or_value,coverage_limitations}`；页/行/列/字节限额 |
| `scripts/arena/evidence/checks.py` | `check_existence(ref)`（L1：anchor/hash/range 存在）；`check_accuracy(ref, claim)`（L2：错页/错格/主体/期间/金额识别）；`check_decimal_sum/filter/unit/rounding`；`check_duplicate_records`（同金额≠重复支付，需主体/期间/凭证）；返回 `{status: verified/rejected/unresolved/unsupported, reasons, evidence_hash}` |
| `schemas/claim.schema.json` | Claim：id（run/attempt 内唯一）、kind=fact/inference/risk、主体/期间/金额/单位、evidence_ids、counter_evidence、limitations |
| `tests/unit/evidence/test_formats.py`、`test_checks.py` + fixtures | BA-T03/T04/T05 |

### BA03 HTTP Adapter + Review 1+1（BA-T06/T07/T08）

| 文件 | 内容 |
|---|---|
| `scripts/arena/adapters/http_api.py` | OpenAI-compatible / Anthropic-compatible profile + 显式 Magpie endpoint；endpoint/model/provider 来自 config（不硬编码）；凭据仅 env 引用（`api_key_env`，不落盘不回显）；TLS/loopback 校验、超时/取消、输出限额、错误分类、能力探测；无 key/无授权 → `BLOCKED` + 明确降级（规则+人工/legacy），不静默 fallback；usage：real/estimated/unknown 三类 |
| `scripts/arena/adapters/base.py`（扩展） | `AdapterCapabilities.http_api`；只读工具 allowlist |
| `scripts/arena/review/__init__.py`、`rule.py`、`evidence.py` | Review 1+1：一个执行者 + Rule Judge + 独立 Evidence/Domain Judge；无排名；缺复核=未完成；操作员可见执行者身份、裁判上下文不含身份；工具 allowlist `get_manifest/get_anchor/read_range/get_check_result`，参数分页/大小限制、匿名投影；拒绝 shell/fs/network/write |
| `runner.py`/`review` CLI | `review` 阶段产出 `REVIEW_COMPLETED`；baseline 先冻结；rubric 校验权重/锚点/否决；重大确定性失败不可投票覆盖 |
| `tests/unit/review/test_rule.py`、`test_evidence.py`、`tests/security/test_http_adapter.py`、`tests/integration/test_review_flow.py` | BA-T06/T07/T08 |

### BA04 DeliveryVersion（BA-T09/T10）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/__init__.py`、`version.py` | DeliveryVersion 状态机（DRAFT→…→DELIVERED）+ `DECISION_RECORDED`；人工改判生成新版本，旧版 stale/审批失效；状态机校验复用 `runtime/state.py` |
| `scripts/arena/delivery/synthesis.py` | Winner / 简单 Document Fusion 仅含已裁定主张+来源证据；拒绝项不复活；新命题必须复验或标记 unresolved；MD/JSON 输出一致；默认盲态预览（不暴露身份） |
| `scripts/arena/delivery/validation.py` | 交付校验：结论↔scorecard/verdict 一致、未决保留、哈希/版本记录 |
| `schemas/delivery.schema.json` | DeliveryVersion 契约 |
| `tests/unit/delivery/test_version.py`、`test_synthesis.py` | BA-T09/T10 |

### BA05 Build Winner 独立后置验证（BA-T11）

| 文件 | 内容 |
|---|---|
| `scripts/arena/verification.py`（或 `workspaces/verification.py` 包） | Winner 默认；全部 Worker 清理后独立副本验证；夹具不分发给 Worker；仅标 `isolated_post_run`；不自动 Apply；未退出/清理不明/测试失败 → 不通过（eligible=false） |
| `runner.py`（Build 分支接入） | Build 模式在 finalize 前调用 post-run 验证；事件 `BUILD_POSTRUN_VERIFIED` |

### BA06 Web/CLI 集成 + 真实验收（BA-T12/T13）

| 文件 | 内容 |
|---|---|
| `scripts/arena/web/app.py` | GET `/api/v1/runs/{id}/evidence`、POST `/api/v1/runs/{id}/verify`（anchor/claim）、GET `/api/v1/artifacts/{id}/preview`、POST `/api/v1/runs/{id}/deliver`、POST `/api/v1/runs/{id}/decisions`；沿用认证/授权/防 CSRF/Origin/Host；明确 unsupported 格式；不开放任意路径 |
| `scripts/arena/web/static/*` | 评审页内嵌锚点/预览与最小人工结构化操作；不做七页 |
| `scripts/arena.py` | `verify --anchor/--claim`、`deliver`、`decision` CLI |
| `tests/security/test_web_evidence_api.py`、`tests/e2e/test_ba_acceptance.py` | BA-T12/T13；真实 Document Review + Build Winner 各一场（fake CLI 先行，真实 CLI 在授权下） |

## 2. 契约与阈值

- EvidenceRef 字段冻结如上；`source_hash` 变化 → stale，拒绝 verified。
- Locator tagged union：`text{path,page,line_start,line_end}`、`csv{path,row,col}`、`xlsx{path,sheet,cell}`、`pdf{path,page,char_start,char_end}`、`git{repo,commit,path,line_start,line_end}`、`test{cmd,cwd,exit_code}`、`legacy{raw}`。
- 限额（新增，Phase B-a 冻结）：证据单文件摘要 ≤ 2MiB；read_range ≤ 64KiB/页或 500 行；PDF 页 ≤ 200（超出 coverage_limitations）；evidence manifest ≤ 5000 files；HTTP 输出 ≤ schema maxBytes。
- 配置新增（本地 config，不写死模型）：`http_api{endpoint_env,api_key_env,model,provider,timeout_seconds,max_output_bytes}`、`review{judges:[rule|evidence],rubric_path}`、`evidence{max_files,max_bytes}`。
- 事件新增（全部沿用 envelope/幂等/可见性规则）：INGEST_FROZEN、CHECK_COMPLETED、REVIEW_COMPLETED、DECISION_RECORDED、DELIVERY_VALIDATED、BUILD_POSTRUN_VERIFIED。

## 3. RED → GREEN 测试矩阵（BA-T01..T13）

| ID | RED 先证（当前应失败/缺失） | GREEN 断言 |
|---|---|---|
| BA-T01 | 现无 ingest/manifest_summary → 导入即报缺 | V1 结果导入保持原 hash；legacy=unverified；未知字段不伪造 |
| BA-T02 | 无 anchor 字典/分页限额 | 多文件/大表同包同 anchor；分页限额；截断/覆盖标记；歧义 anchor 不自动通过 |
| BA-T03 | 无格式 reader | MD/CSV/XLSX/文本PDF/Git/Test 各正确引用：原件 hash+位置+值可追溯 |
| BA-T04 | 无负例校验 | 错页/格/主体/期间/金额、同名文件、原件变更、公式缓存、扫描件 → fail/unresolved/unsupported，不误判通过 |
| BA-T05 | 无数值复核 | Decimal 合计/过滤/单位/舍入/重复记录可独立复算；同金额不直接判重复支付 |
| BA-T06 | 无 HTTP adapter | 真实授权/模拟错误/无 key/模型不一致/未知 usage → 不泄密、不静默换 provider、明确降级 |
| BA-T07 | 无只读工具 | 恶意参数/路径/shell/写入被拒；候选身份与操作员 Cookie 不进 Judge 上下文 |
| BA-T08 | 无 Review 1+1 | 独立复核真实证据、无排名；缺复核未完成；裁判匿名；Race 门禁无回归 |
| BA-T09 | 无 delivery | Winner/Fusion 新命题/被拒项复验或剔除；MD/JSON 一致；盲态可预览 |
| BA-T10 | 无版本/改判 | 人工改判/过期版本 → 新 Decision/DeliveryVersion；旧产物保留、旧审批失效 |
| BA-T11 | 无 Build 后置验证 | Worker 未退出/清理不明/测试失败不得通过；成功仅标 isolated_post_run；禁止自动 Apply |
| BA-T12 | 无真实 B-a 验收 | 真实 Document Review + Build Winner 各一场；独立核对关键结论/model/usage/测试证据 |
| BA-T13 | — | A 全量回归（262）+ 旧 CLI/Skill + Web 锚点预览与权限；无当前阶段 P0/P1 |

## 4. 验收与流程门

- 每任务先写 RED 测试并记录失败（RED 证据），再实现 GREEN；单元+集成+故障注入+真实平台不得互相替代。
- 实施完成后 Gate B-a 独立审阅：要求 BA-T01..T13 全绿或合法 BLOCKED（无授权依赖的真实限制），无 P0/P1；通过后按 D10 自动进入 B-b。
- 不降低阈值：限额/状态机/权限沿用 Gate A 冻结值；不修改真值或删除失败样本；不安装全局软件、不改 Magpie、不写死模型 ID。
- 交付物：`docs/validation/phase-b-a/` 验收报告 + 证据索引更新 + 本计划状态更新。
