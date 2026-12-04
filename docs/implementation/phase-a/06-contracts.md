# 06 接口、事件与数据契约（Phase A 拟实施）

以下不是现有 API；是 A03–A05 的最小契约。实施预审须形成 schema 与 OpenAPI，接口调整仅能为解决经验证冲突，记录 ADR/兼容理由。不存在的未来端点返回明确不支持，不做空壳。

## 1. 配置

保留 config/agents.example.json 字段（agents.{claude,codex,agy,opencode}、max_concurrency、quick_workers、model_policy、model_override、permission_profile、timeouts.setup/agent/verification、max_turns/max_budget_usd、input_max_bytes/files、environment_policy/denylist/allowlist、bootstrap_argv、acceptance_argv、workspace_root、race_type/workspace_type/review_depth）。现有默认并发4，setup300/agent900/verification300秒，输入1GiB/2000文件，以源码为准，不擅自改默认。配置解析：--config / UI 已授权 config_ref > ARENA_CONFIG（新增环境名）> root/config/agents.local.json > 安全默认；显式配置错误不回退。model_expectations 默认 check-only，持久修复需单独显式授权（拟 --repair，默认 false），不得自动修改 Magpie。记录来源及脱敏 config fingerprint。

新增拟议运行配置：event_schema_version=1、index_schema_version=1、log_limit_bytes/result_limit_bytes/heartbeat_interval_seconds/lock_timeout_seconds/telemetry_retention（具体正数阈值由 A01/PoC 冻结、记录在示例配置，不能为通过负例临时修改），web 仅 loopback、port=0、session_ttl_seconds（由 PoC 冻结）、exchange_ttl_seconds=60。权限 profile 仍 restricted-unattended；不接受 YOLO。未知字段按兼容策略报错或显式告警，不能静默忽略权限字段；禁止 config 携带秘密明文。CLI/API 共享校验。

## 2. 权威事件 Envelope v1

示意（hash 非真实值；实际由程序计算）：
```json
{"schema_version":1,"stream_id":"run-123","run_id":"run-123","seq":1,"event_id":"uuid","idempotency_key":"create-uuid","prev_hash":null,"sha256":"<64 hex>","occurred_at":"2026-12-03T08:00:00Z","kind":"RUN_CREATED","public_slot":null,"attempt_id":null,"visibility":"private","payload":{"task_hash":"<sha256>","workspace_type":"Document","requested_workers":4}}
```
catalog stream_id=固定 catalog，run_id 可为关联 run 或 null；seq 各流独立从1递增；event_id 唯一；idempotency_key 对创建/mutation/外部 intent 必需；prev_hash 第一条 null，其余必须等于前条 sha256；visibility private/public（公共投影仍按盲态校验，不能直接透传）。payload 小对象或 artifact_ref={artifact_id,relative_path,sha256,size_bytes,media_type,schema_version}；路径相对已授权 root，不接受 URL/绝对路径。canonical JSON 采用 UTF-8、sort_keys=True、separators=(",",":"),ensure_ascii=False,allow_nan=False、无 BOM；计算时移除 sha256，包含 prev_hash 和所有其他字段；timestamp 统一 UTC；负零/浮点等跨语言细节由 Python 单写者和 golden hash fixture 冻结，避免 JS 另算权威 hash。每条以 LF 结束，hash 不含换行。事件解析拒绝重复键/未知不兼容 schema；原 bytes 不重写。

关键事件 payload：
| kind | 必需业务字段 |
|---|---|
| RUN_CREATED | task/input/acceptance/config 引用或冻结待完成标识、create_key、request_hash、strategy/race_type/workspace_type、请求槽数 |
| RUN_REGISTERED（catalog） | run_id、受控 relative_path、create_key、初始事件 hash |
| RUN_TOMBSTONED（catalog） | run_id、reason、关联注册 hash、清理意图 |
| INPUT_FROZEN | input_manifest_ref、task_hash、baseline/acceptance_hash |
| RUN_STATE_CHANGED | from,to,reason,expected_version |
| SLOT_ASSIGNED | public_slot、private_agent_ref（私有）、config_hash |
| ATTEMPT_CREATED / REPLAY_REQUESTED | attempt_id、slot、attempt_no、retry_of、基准 hash、config_hash |
| EXTERNAL_INTENT / EXTERNAL_RESULT | operation_id、kind、target、attempt、request_hash；结果状态/观察证据/PID token/unknown |
| WORKER_STARTED / WORKER_FINISHED / WORKER_TIMEOUT / ATTEMPT_CANCELLED | attempt_id、状态、进程身份引用（私有）、原因、退出码、cleanup_verified |
| RESULT_FROZEN | candidate artifact ref、eligible、reason codes、verification、快照 hash |
| VERDICT_FROZEN | packet/verdict/scorecard/blind-map hashes、version |
| REVEALED / BLIND_COMPROMISED | verdict_hash、reason、timestamp |
| DELIVERY_VERSION_CREATED / DELIVERY_SUPERSEDED（骨架） | delivery_id、version、decision_version、candidate_hash、supersedes |
| RECOVERY_RECORDED | affected seq、reason、备份损坏片段 ref、恢复边界 |
| 预算意图/结算（只保留扩展约束） | operation_id、预留/最终消耗、单位/source/unknown；不开发 Deep 预算 |

高频 telemetry：独立 payload {run_id,slot,attempt_id,kind,observed_at,local_seq?,summary}；非权威、不逐条 fsync、无 durable seq，不能作为清理或授权依据。摘要/最终用量才进主链；public summary 过滤身份/路径/secret。读端只到短锁确认的完整提交边界。

## 3. 状态与资格

Run: CREATED→PREFLIGHT→INPUT_FROZEN→QUEUED→RUNNING→CANDIDATES_FROZEN→VERIFYING→JUDGING→VERDICT_FROZEN→COMPLETED；任一合法活跃态按错误条件进入 BLOCKED/FAILED/CANCELLED/INTERRUPTED；终态不重开。V1 公共 status AWAITING_JUDGE 作为兼容视图映射，不强行改变旧消费者字段；新接口提供 run_state 与 legacy_state。A 不运行 CHALLENGING、Review 等未实现策略。
Attempt: PENDING→STARTING→RUNNING→SUCCEEDED/FAILED/BLOCKED/TIMEOUT/CANCELLED/INTERRUPTED；MISSING 等原 adapter 状态保留 reason/legacy_status。终态不可覆盖，replay 创建新 attempt，slot 稳定；冻结后不可替换。资格函数返回 {eligible:boolean,reasons:[code],verification:"PASSED|NOT_VERIFIED|..."}，Build 不通过独立验收非 verified winner。Race quorum: 0 FAILED_NO_VALID_CANDIDATE、1 DEGRADED_SINGLE_CANDIDATE、>=2 可比较、缺席另标 PARTIAL_QUORUM。
DeliveryVersion（骨架）：DRAFT→SYNTHESIZING（可跳过）→VALIDATING→READY→AWAITING_APPROVAL（按需）→DELIVERED，BLOCKED/FAILED/CANCELLED；旧版 stale/superseded 是追加事件，不改 Run。BlindState SEALED→REVEALED/COMPROMISED，不可逆；只有 verdict 冻结和 hash 校验允许 reveal。A 仅现有裁决/揭盲实际流程，后续策略扩展不实现。
expected_version 指对应权威流 last_seq（不是 DB 行版本），同 mutation idempotency_key 相同 payload 返回已提交结果、不同 payload 409；并发冲突请求读取新状态后由用户决定重试，不能盲重试取消/付费动作。

## 4. SQLite 派生表（初始最小；不建未来全量实体）

| 表 | 主键/字段（类型建议） | 来源 |
|---|---|---|
| index_meta | key TEXT PK,value TEXT；index_schema_version | projector |
| checkpoints | stream_id TEXT PK,last_seq INTEGER,last_hash TEXT | 权威流投影 |
| runs | run_id TEXT PK,relative_path TEXT,run_state TEXT,legacy_state TEXT,blind_state TEXT,task_summary TEXT,workspace_type TEXT,created_at TEXT,last_seq INTEGER,quorum TEXT,legacy INTEGER | catalog+run events，脱敏 |
| slots | (run_id,slot_id) PK,current_attempt_id TEXT,public_status TEXT,eligible INTEGER NULL | public events |
| attempts | attempt_id TEXT PK,run_id,slot_id,attempt_no INTEGER,retry_of TEXT NULL,status TEXT,cleanup_verified INTEGER NULL,started_at/ended_at TEXT,reason_code TEXT | run events |
| artifacts_index | artifact_id TEXT PK,run_id,attempt_id NULL,kind,sha256,size_bytes,visibility,relative_path（仅服务内部） | artifact refs |
| verdicts | run_id/version PK,verdict_hash,scorecard_hash,packet_hash,state | frozen events |
| delivery_versions | run_id/delivery_id/version PK,state,decision_version,artifact_hash（仅状态骨架或按需投影） | delivery event fixtures |
| tombstones | run_id TEXT PK,event_seq INTEGER,reason_code TEXT | catalog |

唯一 (run_id,slot_id,attempt_no)，外键按投影可行性启用；投影更新+checkpoint 同事务。敏感字段不进公开索引；真实身份不需要在 SQLite 存储，私有 mapping 由 Core 控制。缺失值 NULL 不造 0。index_schema_version 不符关闭连接、丢弃重建；DB/WAL/SHM 非备份真源。legacy 不生成虚假事件、仅单独只读展示。

## 5. Web API（JSON，/api/v1）

所有非 bootstrap 请求需实例会话；mutation 同源+CSRF+expected_version/idempotency（创建无 run 版本，使用 create_key）；只接受已授权 input_handle/config_ref/内部 artifact id。REST 响应建议：
```json
{"run_id":"run-123","run_state":"RUNNING","legacy_state":"RUNNING","blind_state":"SEALED","version":8,"slots":[{"slot":"A","state":"RUNNING","elapsed_seconds":12,"eligible":null}],"degradation":null}
```
错误统一 {"error_code":"STATE_CONFLICT","message":"当前状态不允许重跑","retryable":false,"request_id":"uuid"}；不返回 stack trace/绝对路径/provider 原始错误。

| 方法/路径 | 请求 | 成功 | 关键异常 |
|---|---|---|---|
| POST /session/exchange | code（fragment 已清除） | 200/204，实例 Cookie，受控 landing_path | 401 invalid/expired；409 replay；403 origin/instance |
| POST /session/logout | CSRF | 204 撤销 | 401/403 |
| POST /runs | task_text 或 task_handle（二选一）、input_handle、config_ref optional、workspace_type Document/Build、quick bool、create_key | 201 {run_id,version,run_state}; 同键同请求 200 原结果 | 422 缺输入/Deep/非法路径；409 key冲突；403 未授权；503 不可用 |
| GET /runs?cursor=...&limit=... | 有界分页、状态过滤 | 200 {items,next_cursor,index_state} | 422 无效游标/limit；503 索引重建无法查询（或200明确 rebuilding） |
| GET /runs/{id} | id | 200 public status | 404 不存在/无可见性；409 CORRUPT |
| GET /runs/{id}/events | Last-Event-ID 可选 | 200 text/event-stream，durable seq；telemetry 无业务 id | 401/403/404；422 invalid cursor；过旧时明确 resync snapshot |
| POST /runs/{id}/cancel | expected_version,key | 202 已记录取消意图 | 409 非法状态；503 锁忙 |
| POST /runs/{id}/slots/{slot}/cancel | 同上 | 202 | 404 unknown slot；409 frozen/冲突 |
| POST /runs/{id}/slots/{slot}/replay | 同上（A 不换模型） | 202 {attempt_id,version} | 409 active/frozen/config mismatch；422 其他非法 |
| GET /runs/{id}/candidates | slot 或分页可选 | 200 匿名冻结候选/合法揭盲后投影、safe diff/text、证据索引、真实评分或 null | 409 尚未冻结可返回明确 pending；404 无权 |
| GET /runs/{id}/verdict | 无 | 200 裁决/scorecard 安全视图或 pending | 404/409 |
| POST /runs/{id}/freeze | expected_version,key、受控 verdict/scorecard artifact references | 200/202 冻结记录 | 409 未完成/哈希/版本；422 invalid schema |
| POST /runs/{id}/reveal | expected_version,key | 200 合法揭盲投影 | 409 未冻结/hash不符；403 越权 |
| GET /artifacts/{id}/preview（仅授权的候选投影） | 有界 range/text/diff | 200 安全文本 | 403/404/413 超限；私有 artifact 禁止 |

freeze 可继续由现有 CLI 完成；Web 若没有可靠的受控 verdict 上传/引用机制，仅通过 CLI 事件展示并明确 API 未开放，不实现任意本机文件上传或强制 UI 裁判。预审冻结这一最小范围，T21/T26 仍必过。原 verify CLI 保持。授权 input_handle 由本地 CLI/受控选择器注册真实根路径并持久引用；Web 不能通过任意 path string/相对路径穿越或 URL 自动下载。没有安全目录选择器时 CLI 注册 handle 后页面选用，仍能创建任务，不默认读取 HOME。返回 400 JSON 格式无效、401 无会话、403 权限/Origin、404 不存在、409 状态/幂等冲突、413 体积、422 语义输入、429 频率限制（若实现）、503 锁/索引/服务暂不可用；响应码与 reason code 在测试中固定。

SSE 事件示例：
```text
id: 8
event: public_state
data: {"seq":8,"run_id":"run-123","slot":"A","state":"RUNNING"}

event: telemetry
data: {"slot":"A","kind":"TOOL_CALLED","summary":"读取授权资料"}
```
telemetry 不发送会覆盖 durable cursor 的 id；客户端只以 seq 去重业务事件，重连同步最新 snapshot。无真实进度百分比，时间源实际记录。HTTP cookie 实例区分（端口不能隔离 Cookie），code 至少128bit随机、60秒、单次、原子消费，landing 目标只校验/跳转、不缩窄会话。HttpOnly; SameSite=Strict; Path=/，HTTPS 时 Secure。Host/Origin 严格、同源、CSRF、no-store/no-referrer/CSP、无第三方资源、禁止公网绑定。盲态 UI 也不允许读取私有 metadata 或 worker 原始路径。

## 6. CLI 兼容与扩展

既有参数与成功/失败语义保留，输出增加可选字段不删除旧字段；预检错误仍 exit 2；新增命令建议 success 0、输入/配置/非法状态 2、运行故障非零（实际 exit code 在预审冻结，历史命令不无故改变）。web --root --host --port；doctor 默认诊断、--rebuild-index 明确重建；cancel RUN_ID --slot D（省略仍整场取消）；replay RUN_ID --slot D；preflight --repair 显式授权（兼容旧命令但不默认修改全局）。所有命令共享 Core；日志/诊断不输出 secret。具体命令示例在 04，尚未实现。
