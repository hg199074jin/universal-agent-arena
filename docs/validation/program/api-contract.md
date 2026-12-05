# Web API 最小契约（OpenAPI 子集，/api/v1 前缀；P1-09 冻结）

冻结前缀：所有路由 `/api/v1/*`。无 bootstrap 请求（/health、/session/exchange）之外需实例会话。
错误体统一 `{"error_code","message","retryable","request_id"}`；不返回 stack trace/绝对路径/provider 原始错误。

## 认证与会话

### POST /api/v1/session/exchange
- 请求：`{"code":"<≥128bit 随机 hex, 60s, 单次>", "landing_path":"<受控,校验后跳转>"}`（fragment 由客户端清除，服务端拒绝接收 fragment 形式）。
- 成功：200 `{"landing_path":...}` + Set-Cookie `arena-session-<instance_id>=<token>; HttpOnly; SameSite=Strict; Path=/`（HTTPS 时 Secure）。
- 401 `CODE_INVALID`（缺失/格式/实例不符）；409 `CODE_REPLAYED`（已消费）；403 `ORIGIN_DENIED`/`INSTANCE_MISMATCH`。
- code 原子消费（并发双消费恰一成功）；Cookie 名含 instance_id（端口不能隔离 Cookie）；会话绑定实例+授权 run 集；登出/重启即失效；TTL 3600s。

### POST /api/v1/session/logout
- 需 CSRF；204 撤销；401/403。

### CSRF
- 签发：会话建立时随响应返回 `csrf_token`；每个 mutation 携带 `X-CSRF-Token` 头并比对；mutation 额外校验 Origin/Host 严格同源；不匹配 403 CSRF_DENIED。

## Handle 注册（CLI 侧，Web 只消费引用）

- CLI：`arena doctor --register-input <abs_path> [--label]` → 输出 `input_handle`（受控持久引用，文件在授权 root 内、拒绝越界/符号链接；可撤销 `--revoke-input-handle`）。config_ref 同理（授权 config 文件引用）。
- Web 只接受 handle 引用；不接收任意 path string、不做 URL/相对路径解析、不默认遍历 HOME；handle 可达性由 CLI 注册时冻结。

## Runs

### POST /api/v1/runs
请求（二选一 task_text|task_handle；input_handle 必填；config_ref 可选；workspace_type Document|Build；quick bool；create_key UUID；expected_version=null）：
```json
{"task_text":"# Task\n...","input_handle":"ih_...","workspace_type":"Document","quick":false,"create_key":"..."}
```
成功 201 `{"run_id","version":1,"run_state":"QUEUED"}`；同 key 同请求 200 原结果；不同 payload 409 IDEMPOTENCY_CONFLICT。
422 MISSING_INPUT（缺 handle/task）/ DEEP_UNSUPPORTED（review_depth=Deep）/ INVALID_WORKSPACE；403 HANDLE_UNAUTHORIZED；503 SERVICE_UNAVAILABLE（锁忙）。

### GET /api/v1/runs?cursor=&limit=&status=
200 `{"items":[{...public status...}],"next_cursor":null|str,"index_state":"OK|INDEX_REBUILDING"}`；422 INVALID_CURSOR/LIMIT；重建中 200 明确 INDEX_REBUILDING 或 503 INDEX_BUSY（测试固定其一：本契约选 200+index_state）。

### GET /api/v1/runs/{run_id}
200 public status（run_state/legacy_state/blind_state/version/slots/degradation）；404 NOT_FOUND；409 STREAM_CORRUPT。

### GET /api/v1/runs/{run_id}/events （SSE）
`text/event-stream`；durable seq；`Last-Event-ID` 重放；遥测事件无业务 id；过旧→明确 resync snapshot（error event + 最新 snapshot）。
401/403/404；422 INVALID_CURSOR。

### POST /api/v1/runs/{run_id}/cancel
`{"expected_version":8,"key":"..."}` → 202 已记录取消意图；409 STATE_CONFLICT（终态/非法）。

### POST /api/v1/runs/{run_id}/slots/{slot}/cancel
同上；404 UNKNOWN_SLOT；409 FROZEN_SLOT/CONFLICT。

### POST /api/v1/runs/{run_id}/slots/{slot}/replay
`{"expected_version","key"}` → 202 `{"attempt_id","version"}`；409 ATTEMPT_ACTIVE/FROZEN_RUN/CONFIG_MISMATCH；422 INVALID_SLOT。

### GET /api/v1/runs/{run_id}/candidates?slot=
匿名冻结候选安全投影（文本/Diff/证据索引/真实评分或 null）；未冻结→200 明确 pending 或 409 PENDING_VERDICT（契约选 200+pending=true）；揭盲后才含身份映射。私有 artifact 禁止访问。

### GET /api/v1/runs/{run_id}/verdict
200 裁决/scorecard 安全视图或 `{"pending":true}`；404/409。

### POST /api/v1/runs/{run_id}/freeze
`{"expected_version","key","verdict_artifact_ref","scorecard_artifact_ref"}` → 200/202；409 INCOMPLETE/HASH/VERSION；422 INVALID_SCHEMA。
（无受控上传机制时仅 CLI 冻结；Web 明确 API 未开放，不实现任意本机文件上传。）

### POST /api/v1/runs/{run_id}/reveal
→ 200 合法揭盲投影；409 REVEAL_UNFROZEN/HASH_MISMATCH；403 UNAUTHORIZED_RUN。

### GET /api/v1/artifacts/{artifact_id}/preview
仅已授权候选投影；有界 range/text/diff；200；403/404/413 SIZE_LIMIT。

## 静态边界

web 仅 loopback（--host 默认 127.0.0.1，非 loopback 拒绝；port=0 自动分配输出授权打开方式）；CSP no-store/no-referrer、无第三方资源、无任意读取/命令接口；盲审 UI 不读私有 metadata/原始路径。

## Phase B-a 端点（D17 冻结）

| 端点 | 请求 | 成功 | 错误 |
|---|---|---|---|
| GET `/api/v1/runs/{run_id}/evidence?cursor=&limit=` | — | 200 `{items[{anchor_id,artifact_id,file_id,locator_type,parse_status,coverage_limitations}],next_cursor,extractor_version}`；legacy run 无 ingest → 200 `{items:[],legacy_unverified:true}` | 401 NO_SESSION / 403 RUN_UNAUTHORIZED / 404 / 409 STREAM_CORRUPT |
| POST `/api/v1/runs/{run_id}/verify` | `{expected_version,key,claim_id?,ref_id?,anchor_id?,excerpt?}` | 200 `{results[{check_id,status,reason}]}`（可从 INPUT_FROZEN 起运行，供 Evidence Judge 的 get_check_result 使用；anchor 不匹配 → 200 status=unresolved） | 409 STATE_CONFLICT；422 INVALID_SCHEMA；403；404 UNKNOWN_REF（claim/ref ID 不存在） |
| GET `/api/v1/artifacts/{artifact_id}/preview?range=&format=text\|diff\|json` | — | 200 有界内容；unsupported → 200 `{unsupported:true}` | 404 / 413 SIZE_LIMIT 403 RUN_UNAUTHORIZED（跨会话未授权 run）； |
| POST `/api/v1/runs/{run_id}/deliver` | `{expected_version,key,mode:plan\|preview\|execute,delivery_strategy:winner\|fusion}` | plan/preview → 200（不写版本）；execute → 202 `{delivery_id,version,state,preview_ref}` | 409 STATE_CONFLICT（非 VERDICT_FROZEN/COMPLETED）；422 UNSUPPORTED_FORMAT；blind_compromised 仅记录 not_strictly_blind，不阻断匿名投影交付 409 STATE_CONFLICT；422 INVALID_DELIVERY_ID（delivery_id 非简单名）； |
| POST `/api/v1/runs/{run_id}/decisions` | `{expected_version,key,claim_id,decision_type,reason,base_version}` | 201 `{decision_id,version}`（不改 Run 状态） | 409 VERSION_CONFLICT/BASE_SUPERSEDED；422 |

- 认证/授权/CSRF/Origin/Host 与 Gate A 完全一致；`expected_version` = run stream last_seq。
- `/decisions` 可在 Run 终态后追加（R17 约束 Run 状态，Decision 为独立追加记录）；旧审批随新版本失效，旧物保留。
- 未支持格式在 evidence/manifest 明确 `parse_status=unsupported`，不伪造 404。
- `/deliver` 的 plan/preview 只产出预览计划，不创建 DeliveryVersion；execute 才创建。请求字段为 `delivery_strategy`（避免与 run `strategy` 混淆）。`decision_type` 枚举：accept / reject / amend / override。
- Artifact 预览：evidence 条目的 `artifact_id` 指向源文件冻结 artifact（B-a 内 `artifact_id` 与 anchor 所在源 artifact 一致），使 `/artifacts/{id}/preview` 可达。

## B-b 端点（2026-12-03 冻结）

| 端点 | 请求 | 成功 | 错误 |
|---|---|---|---|
| GET `/api/v1/runs/{id}/review` | — | 200 `{disputes[{group_ids,positions,materiality,resolution,unresolved_reason}],arbitration_versions,judge_reviews[{role,order_seed,veto,rationale}](脱敏),pending[{claim_id,kind(L3/L4),refs}]}` | 401/403/404 |
| POST `/api/v1/runs/{id}/exports` | `{expected_version,key,delivery_id,version,format:word\|excel\|pdf}` | 202 `{export_id,format,path}` | 409 STATE_CONFLICT；422 UNSUPPORTED_FORMAT；404 NOT_FOUND（指定版本缺失）；422 INVALID_DELIVERY_ID；422 INVALID_VERSION；409 STREAM_CORRUPT（版本文件损坏）；EXPORT_REFUSED(overwrite/formula) private |
| POST `/api/v1/runs/{id}/apply` | `{expected_version,key,mode:plan\|preview\|approve\|apply\|verify,plan_hash(approve/apply/verify),approve:{reason}(approve only)}` | plan/preview 200（preview 不写，与 /deliver 一致）；approve 202（审批绑定 repo+HEAD+plan_hash+result_hash+expires_at）；apply 202；verify 200 | 409 STATE_CONFLICT(dirty/head/unapproved/apply-failed)；422 INVALID_SCHEMA；幂等键 `apply:<run>:<step>:<plan_hash>` |
- apply 仅允许揭盲终态；公开投影仅 plan_hash/HEAD/counts；approve/apply private→揭盲后投影。
- **B-b 修订**：`review_depth=Deep` 不再 422 DEEP_UNSUPPORTED（Deep 在 strategy=review 下启用；web/app.py 行同步改 api-contract.md:33 表述）。
- 复验触发：POST /verify 后 POST /deliver {mode:execute} → 新 DeliveryVersion，旧审批失效，Run 不回退。

## Phase C 端点（V2.5）

- `POST /api/v1/plans`：冻结执行计划预览（0560）；体 `{task_text,input_hash,workspace_type,strategy,review_depth,permissions,limits}`；201 `{plan_hash,policy_hash}`；持久化 `<root>/plans/<plan_hash>.json`（0600）；非法矩阵 422 INVALID_PLAN；`POST /runs` 传 `plan_hash`：缺失 404 PLAN_NOT_FOUND，不匹配 409 PLAN_MISMATCH。
- `GET /api/v1/packs`：内置+运行时包（安全字段）；`POST /api/v1/packs`：`{pack_id,version,source_ref,authorization_ref,pack_bytes_base64}`；201；zip-slip/可执行扩展名 422 PACK_IMPORT_REFUSED；外部包须 source+授权。
- `GET /api/v1/agents`：安全能力视图（不透传命令/凭据/私有路径）；session 校验（不按 run 授权）。
- `POST /api/v1/runs/{id}/escalate`：版本化升级；版本化升级；409 STATE_CONFLICT（终态）/ ESCALATION_REFUSED；budget_delta 须 authorization_ref。
- 所有突变端点继承 A 的 session/Origin/CSRF/版本断言。

## Phase D（黄金集 / Track / 指标 / 报告）

- `POST /api/v1/golden-cases`：propose（pending）；`POST /api/v1/golden-cases/{id}/confirm`：两步人工确认（会话/CSRF/Origin；actor 通道推导，请求体 actor_type 不被信任；reason/redaction/authorization/oracle_reviewed_hash 绑定；409 GOLDEN_PENDING / 409 SPLIT_LEAK_RISK / 422 GOLDEN_ENTRY_REFUSED / 422 GOLDEN_REFERENCED）。
- `GET /api/v1/golden-cases/{id}/oracle`：已确认案例与 PENDING 提案的 oracle 文本均可读（人工核对前预览）；会话授权；ORACLE_VIEWED 审计（每次唯一键）；tombstoned 404。
- `POST /api/v1/golden-cases/{id}/tombstone`：authorization_ref + reason；空/未知版本或未确认提案 → 422 GOLDEN_TOMBSTONE_REFUSED；被 Track 引用 → 409 GOLDEN_REFERENCED。
- Track/Trial 创建目前为 Python 模块入口（`arena.benchmark.track`；CLI `arena tracks` 仅只读列表）：冻结 case_refs/rubric/acceptance/trial_policy；split=dev|holdout|cross_project；holdout 禁入 dev Track；trial case 须在 Track 内；seed 偏离 → frozen_comparable=False；失败保留。Web 侧只读列表后续补充（保持最小面）。
- `GET /api/v1/history/metrics`：cohort 分列快照（metric_definition_version、legacy V1 隔离、未知如实）。
- 备份/恢复/报告导出：CLI-only（`arena backup` / `arena tracks` / `arena history`），不开放 Web 命令接口。

## Phase R follow-up additions（V9/V10/V11，2026-12-05）

以下端点沿用同一 `/api/v1`、会话/Origin/CSRF/run 授权语义；错误体与状态码不变。
实际形状以 `scripts/arena/web/app.py` 与对应测试为准。

- `GET /runs/{run_id}/claims`：只读 ClaimSnapshot 投影（claim/status/statement/amount/
  evidence_refs/checks/counter_evidence/snapshot_id/hash）；无快照不投影 worker 原始主张。
- `POST /runs/{run_id}/decisions`：`expected_version`、`claim_id`、`decision_type`、
  `reason`、`idempotency_key`、`expected_snapshot_sha256`、`base_version`；同 key 重放
  返回原记录，新 key 需当前版本；201。
- `POST /runs/{run_id}/deliver`：`mode=preview|execute`、`delivery_strategy=winner|fusion`、
  `expected_version`；preview 不分配版本，execute 生成 READY 版本（201），旧版本
  SUPERSEDED；DRAFT/未验证不导出。
- `GET /runs/{run_id}/deliveries`：版本/导出清单；逐版本重新校验 artifact hash，
  标记 READY/SUPERSEDED/TAMPERED 及可导出性。
- `POST /runs/{run_id}/exports`：`format=word|excel|pdf|markdown|json`、`expected_version`、
  可选 `version`；只导出 READY 且哈希匹配的版本，201 + `download_url`；旧/篡改/冲突
  409/422。
- `GET /runs/{run_id}/exports/{export_id}`：授权后下载；发送前校验记录 sha256。
- `GET /agents`：`requested/configured/observed`、配置来源/错误、验证状态、能力/限制；
  不返回命令/凭据/私有路径。
- `POST /plans`：计划预览（与 CLI 同 plan_hash/policy_hash）；`GET /packs`：pack 目录；
  `POST /packs/preview|confirm`（若启用 Web 导入）：预览/确认/原子注册。
- `GET /history/metrics`：production/track cohort 聚合、画像/趋势/排名/样本溯源；
  scope 过滤仍生效。

浏览器验收：`tests/browser/` 的 Playwright 1.65.1 流程覆盖上述页面操作、真实下载解析、
SSE 关闭、权限/跨实例/375px/清理；S26 另用同一 run 从交付页导出 PDF。
