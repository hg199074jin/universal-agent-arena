# Phase B-a 文件级任务与验收计划（V2.0a）— rev3（审阅复核修复后）

依据：`docs/implementation/full-program/02-phase-b-a.md`、spec §5.1/§7.1/§7.2、Gate A 冻结契约。
状态：PLAN rev4（rev3 已确认；blind_compromised/幂等键/BA01 prepared_hashes 修正后实施）。
前置：Gate A PASS（54a2839）；基线 `1cf3943` 全量 **262 tests OK**。
范围：BA01–BA06；BA-T01..BA-T13。不做 Deep/多裁判团/DOCX 复杂结构/OCR/Office 导出/Apply。

## 0. 环境与依赖事实

Python 3.15.2 标准库可用；`openpyxl`/`pypdf`/`pdfplumber` 未安装且无授权 → 不安装。ADR（decisions.md D16）记录：XLSX 用 zipfile+ElementTree 最小解析；文本 PDF 用最小 Flate 解析（Tj/TJ 字面量）；加密/扫描/CID 无 ToUnicode/ObjStm/xref-stream → `parse_status=unsupported` 或页级 `coverage_limitations`，绝不伪造文本；任何解析器变化递增 `extractor_version`。

## 1. 冻结实体与 Schema（P1-8）

新增 7 份文档型 schema（Python 校验为权威；文档 schema 不依赖 JSON-Schema `oneOf`/类型数组）：

| Schema | 必填字段 |
|---|---|
| `schemas/evidence-ref.schema.json` | `ref_id, anchor_id, artifact_id, input_snapshot_id, source_hash, locator_type, locator_payload, excerpt_or_value, extractor_version` |
| `schemas/anchor.schema.json` | `anchor_id, input_snapshot_id, source_hash, locator_type, locator_payload, content_hash, extractor_version, file_id` |
| `schemas/manifest-summary.schema.json` | `input_snapshot_id, files[{file_id,relative_path,type,size,sha256,page_count,sheets,columns,rows,parse_status,coverage_limitations}], extractor_version, limits` |
| `schemas/claim.schema.json` | `claim_id, statement, kind(fact/inference/risk), subject, period, amount(null), unit(null), evidence_ids, counter_evidence_ids, limitations, status` |
| `schemas/check.schema.json` | `check_id, claim_id, layer(L1/L2), rule_version, inputs_hash, expected, actual, status(verified/rejected/unresolved/unsupported), reason` |
| `schemas/decision.schema.json` | `decision_id, version, claim_id, decision_type, actor_type, reason, previous_id, source_hashes, timestamp` |
| `schemas/rubric.schema.json` | `rubric_id, version, dimensions[{id,weight}], veto_rules, anchors_monotonic, defaults(Document 30/25/20/15/10, Build 30/25/20/15/10)` |

Locator tagged union（locator_type + locator_payload）：
`text{path,line_start,line_end,char_start,char_end,section}`；
`csv{path,row_id,column_name,row_hash}`；
`xlsx{path,sheet,a1_range,cell_kind:raw|cached|formula}`；
`pdf{path,page(1-based),text_span,char_start,char_end}`（bbox 未验证不输出伪坐标）；
`git{commit,relative_path,line_start,line_end,diff_hunk}`；
`test{fixture_hash,argv_id,exit_code,stdout_hash}`（不嵌入绝对路径）；
`legacy{raw}` + `verification=unverified`（v1.0 worker-result 兼容，`judge_packet.verify_evidence` 保持 legacy adapter）。
Claim/check 关系可回查：decision→claim→check→evidence→artifact。

## 1A. 文件级任务（rev2 恢复，含 deltas）

### BA01 证据导入 + 锚点（BA-T01/T02）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/__init__.py` | 包导出 |
| `scripts/arena/evidence/ingest.py` | `ingest_snapshot(run, input_manifest) -> EvidenceSnapshot`：从冻结 prepared 副本读取（不重走 source_root）；写 `runs/<id>/evidence/{manifest-summary.json,anchors.json,view/}`（0600）；`manifest_summary()` 逐文件字段；证据总时长/页/文件数限额；`INGEST_FROZEN`（key `ingest-frozen:<run>`，public，counts+hashes only） |
| `scripts/arena/evidence/anchors.py` | `build_anchor_dictionary`、`render_readable_view`、`resolve_anchor(anchor_id)->Anchor|None`、`make_evidence_ref`、`anchor_id` 派生（file_id+locator canonical hash）；V1 legacy locator 适配 |
| `scripts/arena/evidence/workspace_evidence.py` | `place_evidence(workspace, snapshot)`：Document 复制到 `<workspace>/evidence/`（copy-only）**并刷新 `PreparedWorkspace.prepared_hashes`（含 evidence/ 与 EVIDENCE.md），否则 `_verify_prepared` 会在 freeze 失败**；Build 复制到 worktree `<worktree>/evidence/` 并写 `EVIDENCE.md`；零 git 元数据写入 |
| `runner.py`（接入） | 输入冻结后、INPUT_FROZEN 前调用 ingest+place；证据 hash 写入 INPUT_FROZEN payload（`evidence_snapshot_hash`） |
| `tests/unit/evidence/test_ingest.py`、`test_anchors.py`、`tests/integration/test_evidence_placement.py` | BA-T01/T02；Build 证据排除/无 git 写入/`ls-files` 断言 |

### BA02 格式解析与检查（BA-T03/T04/T05）

| 文件 | 内容 |
|---|---|
| `scripts/arena/evidence/formats.py` | `read_text/markdown/csv/xlsx/pdf_text/git_ref/test_ref`；统一 `ParsedRange`；zip/解压/页/行限额；XLSX cached/formula 区分；PDF 最小 Flate 解析，不支持→unsupported |
| `scripts/arena/evidence/checks.py` | `check_existence(L1)`、`check_accuracy(L2)`、`check_decimal`（合计/过滤/单位/舍入）、`check_duplicates`；返回 Check 实体（check_id/layer/rule_version/inputs_hash/expected/actual/status/reason） |
| `schemas/{evidence-ref,anchor,manifest-summary,claim,check}.schema.json` | §1 冻结实体 |
| `tests/unit/evidence/test_formats.py`、`test_checks.py`、`tests/fixtures/evidence/gen_fixtures.py` | 确定性生成器（源码脚本，不存二进制）；负例：错页/格/主体/期间/金额、同名、变更、公式缓存、扫描/加密 PDF、合并单元格、缺页 |

### BA03 HTTP Adapter + Review 1+1（BA-T06/T07/T08）

| 文件 | 内容 |
|---|---|
| `scripts/arena/adapters/http_api.py` | OpenAI/Anthropic-compatible profile + 显式 endpoint；`http_api.*` 来自 config；纯 env 凭据；INTENT/RESULT 无重试；能力探测；usage real/estimated/unknown；judge-only |
| `scripts/arena/adapters/base.py`（扩展） | `build_workspace_env` 无条件剥离 `api_key_env`/`endpoint_env`；`Capability` 增 http_api 标志 |
| `scripts/arena/review/__init__.py`、`rule.py`、`evidence.py` | Rule Judge + 独立 Evidence/Domain Judge；只读工具 allowlist；`REVIEW_COMPLETED`（key `review-completed:<run>:<attempt>`，private）；`review.max_judge_requests`/`max_tool_rounds` 预算，超限 → REVIEW_INCOMPLETE |
| `schemas/rubric.schema.json`、`scripts/arena/review/rubric.py` | 权重和=100、单调、defaults 30/25/20/15/10、veto 规则 |
| `tests/unit/review/test_rule.py`、`test_evidence.py`、`test_rubric.py`、`tests/security/test_http_adapter.py`、`tests/integration/test_review_flow.py` | BA-T06/T07/T08；canary key（env 参数注入） |

### BA04 DeliveryVersion / Decision（BA-T09/T10）

| 文件 | 内容 |
|---|---|
| `scripts/arena/delivery/__init__.py`、`version.py` | DeliveryVersion 状态机 + `DELIVERY_VERSION_CREATED/SUPERSEDED`、`DECISION_RECORDED`（public；key `decision:<decision_id>`）；approval 旧版失效 |
| `scripts/arena/delivery/synthesis.py` | Winner/Fusion 仅已裁定主张；拒绝项不复活；新命题复验/标 unresolved；MD/JSON 一致；盲态预览；`blind_compromised` 仅记录 `not_strictly_blind` 事实，仍可从匿名投影交付；仅当无法产出匿名投影时拒绝合成 |
| `scripts/arena/delivery/validation.py` | decision→claim→check→evidence→artifact 可回查；结构/hash/一致性；unresolved 报告不阻断 |
| `schemas/decision.schema.json`、`schemas/delivery.schema.json` | §1 + Delivery 字段 |
| `tests/unit/delivery/test_version.py`、`test_synthesis.py` | BA-T09/T10；版本冲突 409；旧审批失效 |

### BA05 Build 后置验证（BA-T11）

| 文件 | 内容 |
|---|---|
| `scripts/arena/verification.py` | 复用 `workspaces.verify_candidate`，不建第二 Runner；清理谓词（PID+start token、进程树消失）；`acceptance_fixture_dir` 仅在验证副本注入；逐候选验证；`BUILD_POSTRUN_VERIFIED`（key `postrun:<attempt>`，private；`isolated_post_run=true`、fixture hash、argv_id、exit_code、stdout hash）；winner 交付含获胜快照、Diff、独立测试结果 |
| `runner.py`（Build 分支） | finalize 前逐候选调用；cleanup 不明/测试失败 → FAILED（reason 区分 cleanup_uncertain / acceptance_failed）；禁止自动 Apply |
| `tests/integration/test_build_postrun.py` | BA-T11：未退出、清理不明、测试失败、夹具泄漏、注入时序 |

### BA06 Web/CLI 集成（BA-T12/T13）

| 文件 | 内容 |
|---|---|
| `scripts/arena/web/app.py` | §6 端点；沿用认证/授权/CSRF；legacy run evidence 200 legacy_unverified；unsupported 200 |
| `scripts/arena/web/static/*` | 评审页内嵌锚点/预览与最小结构化操作（执行者身份仅操作员可见） |
| `scripts/arena.py` | `verify --anchor/--claim`（保留 `--slot/--finding`）、`deliver`、`decision` |
| `tests/security/test_web_evidence_api.py`、`tests/e2e/test_ba_acceptance.py` | BA-T12（人工核对项单独标记）/T13（回归） |

### 新增事件（kind / idempotency key / visibility）

| kind | key | visibility |
|---|---|---|
| INGEST_FROZEN | `ingest-frozen:<run>` | public（仅 counts/hashes） |
| CHECK_COMPLETED | `check-completed:<check_id>`（check_id 由 claim+layer+rule_version+inputs_hash 派生，复查生成新 id） | private |
| REVIEW_COMPLETED | `review-completed:<run>:<attempt>` | private |
| DECISION_RECORDED | `decision:<decision_id>` | public |
| DELIVERY_VERSION_CREATED | `delivery-created:<delivery_id>:<version>` | public |
| DELIVERY_VERSION_SUPERSEDED | `delivery-superseded:<delivery_id>:<version>` | public |
| DELIVERY_VALIDATED | `delivery-validated:<delivery_id>:<version>` | public |
| BUILD_POSTRUN_VERIFIED | `postrun:<attempt_id>` | private（揭盲后公开投影） |

`REQUIRES_IDEMPOTENCY` 必须包含以上全部 kind；新增 kind 不进入遥测流。

## 2. 锚点消费协议（P1-1）

- Document：`runs/<run>/evidence/`（manifest-summary.json、anchors.json、view/）；**仅复制**进每个 worker workspace 的 `evidence/`（不做只读链接），**不计入候选产物**（新增 `RUNNER_OWNED_FILES`/排除规则；`freeze_workspace` 忽略）；`prepared_hashes` 刷新以覆盖 evidence/EVIDENCE.md（否则 freeze 校验失败，集成测试显式断言）。
- Build：worktree 根 `evidence/` **仅复制**（copy-only）；**零 git 元数据写入**（不写 `.git/info/exclude`——链接 worktree 的 info/exclude 指向用户源仓库）；由 Runner 侧 `_copy_tree(exclude={"evidence"})` + `ls-files --others` 过滤，不依赖 git 忽略；`RUNNER_OWNED_FILES` 冲突检查扩展到目录（当前仅 `is_file()`）；验证后断言 `git ls-files evidence/` 为空且 Worker 未篡改（hash 校验）；symlink 一律拒绝（不做只读链接）。
- 指导文件：`EVIDENCE.md`（Runner 写入 workspace，独立于 `TASK.md`，不改变冻结 task hash）：说明摘要/锚点/分页读取与引用格式；Worker 引用 `anchor_id + excerpt_or_value`。
- 引用格式：worker-result `schema_version` 仍 1.0（兼容）；`locator` 允许 `"anchor:<anchor_id>"`（legacy 字段承载），`evidence_refs` 新增可选 `anchor_id`；新 2.0 schema 在 B-b 引入。解析器 `parse_worker_result` 解析 `anchor:` 前缀 → `resolve_anchor` → 命中则 verified 候选，否则 unresolved；不模糊匹配自动通过。
- 锚点稳定性：同一 `input_snapshot_id + extractor_version` 内稳定；跨版本重新生成并映射，不宣称跨快照稳定。字典/视图冻结并 hash 记录（`INGEST_FROZEN` payload）。
- 分页读取工具（Judge/评审）：`get_manifest/get_anchor/read_range/get_check_result`，返回字节/token 限额，记录覆盖/截断。

## 3. Review 与策略（P1-2）

- 配置新增 `strategy: race|review`（默认 race）；`review` 仅 Document/Build 均可用，单执行者 + Rule Judge + 独立 Evidence/Domain Judge；`review_depth` 仍 Standard（Deep 拒绝）。
- 状态机增量（写入 state-machines.md，ADR D17）：Run `CANDIDATES_FROZEN→VERIFYING` 后 `REVIEW_COMPLETED` 为 **freeze 前置**（R11a：JUDGING→VERDICT_FROZEN）；`freeze_verdict` 增加 R11 前置：`review_required(strategy, quorum)` 未完成 → 409 `REVIEW_INCOMPLETE`（"缺复核=未完成"）。Race 模式不受影响。
- quorum 词表：Review 策略下单一执行者不允许以 `DEGRADED_SINGLE_CANDIDATE` 充数；要求 ≥1 执行者 + 完整 Rule/Evidence 复核，否则 `REVIEW_INCOMPLETE`（不进入冻结）。
- 盲审事实（公开投影）：`operator_identity_visible: true`（操作员可见执行者身份）、`judge_identity_sealed: true`（裁判上下文不含身份/路径/Cookie）；`judge_independence_unverified` 如实记录（无法运行时证明时）。
- Rubric：`rubric_id/version`、维度权重和=100、有限值、锚点单调；默认权重 Document/Build 均 30/25/20/15/10；freeze 绑定 rubric/baseline/check 的 hash（`VERDICT_FROZEN` payload 增 `rubric_hash`, `baseline_hash`, `checks_hash`）。baseline 由模板改为冻结哈希文件。
- 重大确定性失败不可投票覆盖：veto 命中 → 冻结拒绝（409 `DETERMINISTIC_FAILURE`）。

## 4. HTTP Adapter（P1-5 + P0-1）

- `config.http_api{endpoint_env,api_key_env,model,provider,timeout_seconds,max_output_bytes,allow_external_egress}`；endpoint/model/provider 均来自 config，不硬编码；凭据**仅**从 env 读取。
- **P0-1**：`build_workspace_env` 无条件剥离 `http_api.api_key_env`/`endpoint_env`（无论 environment_policy/denylist），并加入 `config.environment_denylist` 默认值；BA-T07 canary：worker/acceptance/bootstrap env 与 stdout 均不含 canary key；adapter 不记录 env/headers/URL 查询串；URL 禁止 userinfo。
- endpoint 默认仅 loopback；外部 endpoint 需 `allow_external_egress=true` 且仅当输入已授权（未授权 → `BLOCKED/EXTERNAL_EGRESS_UNAUTHORIZED`）。
- 每个请求包 `EXTERNAL_INTENT`/`EXTERNAL_RESULT`（无自动重试）；能力探测（JSON/tool-calling）失败 → 明确降级（rule+human/legacy），不静默换 provider；usage 三分类 real/estimated/unknown；禁止把消费级 CLI 订阅当 API 凭据。
- B-a 角色：Judge-only（只读工具）；Worker 侧 HTTP adapter 不在 B-a 启用。

## 5. Build 后置验证（P1-6）

- 复用既有 `workspaces.verify_candidate`（独立副本 + `acceptance_argv`），不建第二 Runner；扩展：全部 worker 清理谓词（PID+start token，进程树消失）→ 才允许验证；未退出/清理不明/验收失败 → `verification_status=FAILED`，`eligible=false`。
- 逐候选验证（judge 前），非 Winner-only；Winner 判定仍按评审结果；不自动 Apply。
- 夹具机制：`acceptance_fixture_dir` 仅复制进验证副本（验证时注入），Worker 工作区与快照永远不含；`BUILD_POSTRUN_VERIFIED` 记录 `isolated_post_run=true`、fixture hash、argv_id、exit_code、stdout hash。
- Build 交付内容：获胜快照、Diff、独立后置测试结果（含 fixture hash/argv_id/exit_code/stdout hash），不自动 Apply。
- BA-T11 负例：Worker 仍存活 → 拒绝；清理不明 → 拒绝；夹具泄漏到 worker 视图 → 检测失败；注入时序（清理前不存在/清理后仅验证副本存在）。

## 6. Web/CLI 契约（P1-3，冻结进 api-contract.md）

| 端点 | 请求 | 成功 | 错误 |
|---|---|---|---|
| GET `/api/v1/runs/{id}/evidence?cursor=&limit=` | — | 200 `{items[{anchor_id,artifact_id,file_id,locator_type,parse_status,coverage_limitations}],next_cursor,extractor_version}`；legacy → 200 `{items:[],legacy_unverified:true}` | 401/403 RUN_UNAUTHORIZED/404/409 STREAM_CORRUPT |
| POST `/api/v1/runs/{id}/verify` | `{expected_version,key,claim_id?,ref_id?,anchor_id?,excerpt?}` | 200 `{results[...]}`（INPUT_FROZEN 起可用；anchor 不匹配→200 unresolved） | 409 STATE_CONFLICT；422 INVALID_SCHEMA；403；404 UNKNOWN_REF |
| GET `/api/v1/artifacts/{artifact_id}/preview?range=&format=text\|diff\|json` | — | 200 有界内容 | 404；413 SIZE_LIMIT |
| POST `/api/v1/runs/{id}/deliver` | `{expected_version,key,mode:plan\|preview\|execute,delivery_strategy:winner\|fusion}` | plan/preview 200（不写版本）；execute 202 `{delivery_id,version,state,preview_ref}` | 409 STATE_CONFLICT（非 VERDICT_FROZEN/COMPLETED）/BLIND_COMPROMISED；422 UNSUPPORTED_FORMAT |
| POST `/api/v1/runs/{id}/decisions` | `{expected_version,key,claim_id,decision_type,reason,base_version}` | 201 `{decision_id,version}`；不改 Run 状态 | 409 VERSION_CONFLICT/BASE_SUPERSEDED；422 |

- 授权/CSRF/Origin/Host 全部沿用 Gate A；`expected_version` 仍为 run stream last_seq；`/decisions` 允许在 Run 终态后追加（R17 只约束 Run 状态，Decision 为独立追加记录）；`supersedes` 旧审批失效（新 Decision/新 DeliveryVersion，旧物保留）。
- 未支持格式：200 + `parse_status=unsupported`（evidence/manifest 明确），不伪造 404；preview 对 unsupported 返回 200 `{unsupported:true}`。
- decision_type 枚举 accept/reject/amend/override；`delivery_strategy` 避免与 run `strategy` 混淆；evidence `artifact_id` 指向源文件冻结 artifact。
- Web 仅评审页内嵌锚点/预览 + 最小结构化操作；CLI `verify --anchor/--claim`（保留旧 `--slot/--finding`）、`deliver`、`decision`。

## 7. 数值阈值（P1-4 冻结）

| 项 | 值 |
|---|---|
| 证据单文件摘要 | ≤ 2 MiB |
| read_range | ≤ 64 KiB **且** ≤ 500 行（先命中者为准） |
| PDF 页数/文件 | ≤ 200 页；超出记 coverage_limitations |
| evidence manifest 文件数 | ≤ `input_max_files=2000`（沿用 g0-closure；不复用旧的 5000） |
| XLSX zip | 成员 ≤ 2000、单成员解压 ≤ 32 MiB、总解压 ≤ 128 MiB、压缩比 ≤ 100:1 |
| PDF 流解压 | 单流 ≤ 32 MiB、总 ≤ 128 MiB |
| HTTP 输出 | `http_api.max_output_bytes=1 MiB`（默认）；schema `maxBytes` 独立 |
| HTTP 超时 | `timeout_seconds=120`（默认，正数） |
| evidence ingest | 总时长 ≤ 300s；超时 → parse_status=unsupported(coverage) |
| review 预算 | `review.max_judge_requests=16`、`review.max_tool_rounds=8`；超限 → REVIEW_INCOMPLETE(budget)，不重试 |
| config 路由 | 新字段通过 `config.py` 白名单（未知键拒绝）、`config.schema.json`、`config/agents.example.json` 三处同步 |

## 8. 文件清单（补充 P2-4）

`config.py`、`schemas/config.schema.json`、`config/agents.example.json`、`schemas/worker-result.schema.json`（1.0 兼容说明）、`scripts/arena/judge_packet.py`（legacy adapter 保持）、各新目录 `tests/__init__.py`、`tests/e2e/test_ba_acceptance.py`（真实 E2E opt-in）、`docs/validation/phase-b-a/` 报告。

## 9. RED 证据与提交顺序（P2-5）

- 每个 BA 先提交 RED：命令、exit code、失败测试名、HEAD；RED commit 先于 GREEN commit。
- BA-T01 非 tautology：断言 V1 run 目录（manifest/events 字节）导入前后逐字节相同。
- BA-T12（真实 Document Review + Build Winner，**独立人工核对**）与 BA-T13（全量回归）为验收/回归，不是 RED→GREEN；标 ACCEPTANCE。
- canary 测试使用 `env=` 参数注入合成 key，不读真实环境。

## 10. 授权状态与 Gate B-a 记录（P1-7）

- 当前无任何 HTTP API 授权记录 → BA-T06 的"真实授权 API"子用例 **BLOCKED**；真实 Review 使用 rule+human/legacy，标注 `active_judge_unverified`。
- BA-T12 需用户**独立人工核对**关键结论/model/usage/测试证据；在用户完成前保持"待人工核对"，不得自证 PASS。
- 因此若实施期仍未获授权：Gate B-a 记录 **PARTIAL**（HTTP 真实 API 子项 BLOCKED；Windows 子项按 D06 BLOCKED），不得宣告 PASS；其余 BA-T01..T11/T13 需全绿。

## 11. 验收矩阵（BA-T01..T13）

| ID | RED 先证 | GREEN 断言 |
|---|---|---|
| BA-T01 | 无 ingest → ImportError | V1 目录字节不变；legacy=unverified；未知字段不伪造 |
| BA-T02 | 无 anchors | 多文件/大表同快照同包；分页/截断标记；歧义 anchor 不通过 |
| BA-T03 | 无 formats | MD/CSV/XLSX/文本PDF/Git/Test 引用可追溯（hash/位置/值） |
| BA-T04 | 无负例校验 | 错页/格/主体/期间/金额、同名文件、原件变更、公式缓存、扫描件 → fail/unresolved/unsupported |
| BA-T05 | 无数值复核 | Decimal 合计/过滤/单位/舍入/重复记录可独立复算；同金额≠重复支付 |
| BA-T06 | 无 http adapter | 授权/模拟错误/无 key/模型不一致/未知 usage → 不泄密、不静默换 provider、明确降级（真实 API 子项 BLOCKED） |
| BA-T07 | 无只读工具 | 恶意参数/路径/shell/写入拒绝；身份/Cookie 不进 judge；canary key 不出现在 worker env/stdout |
| BA-T08 | 无 review | Rule+Evidence 独立复核真实证据、无排名；缺复核 REVIEW_INCOMPLETE；操作员可见身份不破坏裁判匿名；确定性失败不可投票覆盖；Race 门禁无回归 |
| BA-T09 | 无 delivery | Winner/Fusion 仅已裁定主张；被拒项不复活；新命题复验/剔除；MD/JSON 一致；盲态预览 |
| BA-T10 | 无版本/改判 | 改判/旧版 → 新 Decision/DeliveryVersion；旧物保留、旧审批失效；409 VERSION_CONFLICT |
| BA-T11 | 无后置验证 | 未退出/清理不明/测试失败不得通过；仅 isolated_post_run；禁止 Apply；夹具不分发、注入时序负例 |
| BA-T12 | ACCEPTANCE | 真实 Document Review + Build Winner 各一场；**待用户独立人工核对**（不自证） |
| BA-T13 | ACCEPTANCE | A 全量 262 回归 + 旧 CLI/Skill + Web 锚点/权限；无阶段 P0/P1 |

## 12. 流程门

1. 本 rev2 经复审确认 → 开始 BA01（RED commit → GREEN commit），逐任务更新 ledger。
2. 全任务完成后独立 Gate B-a 审阅（code+evidence；人工核对项单列）；PARTIAL/PASS 按 §10 规则。
3. 通过后按 D10 自动进入 B-b；Windows 子项按 D06 BLOCKED；不降低阈值、不删失败样本、不装全局软件。
