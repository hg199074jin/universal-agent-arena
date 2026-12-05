# 10 已确定的 Core 实现契约与参考逻辑（WP2-a/WP1）

## 0. 现有函数 → 明确改动（按此表落地）
| 现有入口 | 应完成的改动 | 下游消费者 |
|---|---|---|
| runtime/events.py append/replay/_read_records/_write_event | 单次 OS 锁的事务 API、CAS、reserve intent | lifecycle、budget、HTTP、delivery、Web/CLI mutation |
| runtime/lifecycle.py transition_run/canonical_state | 状态检查与写入同事务，读取不写 manifest | runner/status/index |
| review/budget.py BudgetLedger.record/wall_reached + strategy/budget.py | 权威事件预留/结算投影，跨进程读取/写入 | worker launch、HTTP 每次请求、工具续轮、synthesis |
| adapters/http_api.py HttpApiAdapter.judge | 真协议、多轮工具、每请求 intent/result、真实 usage | HttpJudgeEvaluator |
| review/baseline.py freeze_baseline | 生成/冻结业务基线，候选隔离 | Standard/Deep |
| review/evidence.py run_review | deterministic Rule + 独立 evaluator | runner/freeze/decisions |
| review/deep.py run_deep_review/_consolidated_correction/_arbitrate_disputes | 真实版本、挑战/复验、裁判与裁决 | evaluators、delivery、Web |
| review/evaluators.py build_evidence_context/__call__ | 传指定 snapshot 和 rubric，禁止无过滤 workers glob | HTTP |
| delivery/version.py create_decision/create_delivery_version | 真实版本 CAS，主张/证据绑定 | delivery/synthesis、Web |
| delivery/synthesis.py _candidate_claims/build_delivery | 真实主张内容、Winner/Fusion语义、单一文档模型 | export、下载、preview |

## 1. 一套事务 API（解决嵌套锁、重复副作用）
现有 events.append 内部已经锁定，不直接在它外面套相同锁。保留原 public append 参数兼容性，新增 expected_version/事务入口；提取 locked helper，已有 torn-tail 恢复、完整行 fail-closed、幂等指纹/hash/fsync 一律保留。参考伪代码（非直接可运行补丁）：

```python
def transact(stream, *, key, request_hash, expected_version, authorize, decide):
    authorize()  # 权限先于查幂等缓存；在事务中复核会变化的权限
    with StreamWriteLock(stream):
        records = read_and_recover_locked(stream)  # 不调用 public replay/append
        old = find_operation(records, key)
        if old:
            require_same_scope_and_hash(old, request_hash)
            return existing_operation_result(old)  # 可能 pending/unknown，绝不重发
        seq = records[-1].seq if records else 0
        require_version(expected_version, seq)
        state = reduce(records)
        event = decide(state)  # 纯计算、检查权限/合法边、预算，不进行外部IO
        return append_locked(stream, records, event)  # durable fsync
```

实际 append_locked 应沿用 _make_event/_write_event 等现有实现；恢复事件本身也计入版本，必须返回实际新 seq。所有使用同一 run stream 的关键冲突操作必须经同一锁；跨 stream 必要时固定 global→run，禁止逆序和重入。原文件锁/ReadBoundary 语义保留；不能在锁内调用会再次获取相同 lock 的 helper。事务内部不得等待模型/进程。版本漂移409，坏类型422，未授权403，corrupt fail-closed。新写检查 seq；合法已完成相同幂等键应返回旧结果，即使当前 seq 已变化。key 绑定 scope/resource/operation/request hash，非空字符串不等于授权。
- 状态转换：transition_run 的 from-state、allowed transition、append 在同锁；manifest 更新只派生已提交 seq，旧生产者不能覆盖更新状态，读路径不写。
- 决策/交付：先从当前权威状态分配 decision/delivery version，并提交 intent/唯一 artifact ref；不可变文件写后 fsync，再提交完成事件，未完成 artifact 不进入可用 projection。崩溃可查 intent，不能重复分配或默认成功。尽量复用现有 RunContext/事件；旧 decisions.jsonl/index 为派生视图，不能形成第二事实源。
- 仅 hash 链不能防同账号恶意全量重写，不声称强防篡改。Tier1 本地信任模型不变。

## 2. 预算和外部调用状态机
EXTERNAL_INTENT payload 最小字段：operation_id、stage、kind(api/cli)、logical_call_id、request_sha256、authorized_scope_ref、reserved（logical/api/cli/tool）、deadline_utc、config_fingerprint。EXTERNAL_RESULT：operation_id、request_sha256、status(success/known_failure/unknown)、response_artifact_hash（无则 null）、observed_model、usage、error_class。事件命名沿用现有；密钥/未脱敏正文不写事件。请求前单一 durable intent 同时表示 reserve（不能产生已扣账但无 intent 的孤立状态），结果一次结算；未知继续占用，已证实未发送才允许释放。保留原 append idempotency keys。
```python
ticket = reserve_and_append_intent(run, request_hash, stage, counters, scope)
if ticket.is_replay: return existing_or_unknown(ticket)  # 禁止 resend
try:
    response = transport.send(request, timeout=min(config_timeout, remaining_wall))
except AmbiguousTransportError:
    settle(ticket, status="unknown")   # 无可用响应也必须留证
    raise
else:
    settle(ticket, status=actual_transport_status, usage=observed_usage,
           response_hash=actual_hash)
    return validate_business_response(response)  # 协议成功≠业务成功
```
若响应收到但持久化失败，调用链中止，保留 intent 待核查，不得吞异常后返回成功。日志文件只辅助。每 request（含工具续轮） reserve API；每 Worker 实际启动前 reserve CLI 和逻辑任务；一个模型角色的续轮不重复计逻辑任务，另计 api_requests/tool_rounds。Rule/解析/数值核验不计模型调用。原 finalize 只汇总实际事件，不再为 worker 事后重复扣逻辑额度。共享预算从权威事件重建，禁止在多个 BudgetLedger 构造时重置。单 run 的计划和 caps 冻结；实际货币费用未知不是 0，严格货币上限无法保证则阻断。
### 默认计划的确切解释（原 V1.1 §8–9）
| 阶段 | 默认逻辑模型任务 | 说明 |
|---|---:|---|
| 4 Worker | 4 | 少于4则按实际策略 |
| 独立 Baseline | 1 | 先程序提取；确定性足够则省下模型调用，不虚构 |
| 批量质疑 | 2 | 各独立一次，实际无重大争议可按计划跳过并记录依据 |
| 集中修正 | 1 | 无需修正可省，不能伪造修正 |
| Evidence/Domain + Chief | 2 | 默认两次独立 AI 调用，Rule 是程序；Red Team 功能由独立挑战承担，不冒充额外独立评分角色；其他角色按风险与已冻结预算选择 |
| 匿名合成 | 1 | 合法确定性生成可少一次模型，但必须产出实际内容；若原策略要求 AI Fusion 则真实执行 |
| 合计计划/预留 | 11 + 1 | 第12次用于明确批准的必要仲裁/可安全重试，不是任意追加；无未知重发 |
原规范非每场全员必选。Standard Review 默认 1 Worker + Rule 程序 + 1 独立 Evidence/Domain；不排榜、不默认走 Deep。Deep 的角色计划需在启动前展示。逻辑 12 不等于实际 API/CLI/turns/token 同一个 cap；现有独立 cap 不放宽，工具续轮每次计对应上限，必要时选择更短计划或 BLOCKED，绝不省略必要门禁。原 1800s/并发4默认保留。保留不同模型家族可配置、不写死模型；同模型 fresh context 不能声称跨家族独立。配置无法证明实际独立性标 unverified。

## 3. HTTP 适配器具体实现
现有 HttpApiAdapter.judge(messages,run_dir)->Envelope 接口兼容；可增加 evaluation_context/allowed_tools/ledger 等关键字，不通过全局变量。配置仍用 endpoint_env/api_key_env/provider/model/timeout_seconds/max_output_bytes/allow_external_egress。拒绝未知 provider、无授权、非法 URL；endpoint 指定已授权 API base（含 /v1 时不要再拼一次），允许明确配置完整 endpoint，解析后固定 scheme/host/path，拒绝自动跳转向别的 host；外部 HTTPS，loopback HTTP 也须明确现有调用许可。不记录 secret。
OpenAI body: {"model":配置模型,"messages":[{"role":"system","content":"...指令..."},{"role":"user","content":"...匿名任务JSON..."}],"tools":[...合法schema...]}，不能把整个 messages 再包成 user 字符串；Bearer。解析 choices[0].message.content 或 tool_calls，assistant tool_calls 与 role=tool/tool_call_id 回送，再调用（计入 API/tool预算）。
Anthropic body: {"model":配置模型,"max_tokens":批准上限,"system":"...","messages":[...],"tools":[...]}，x-api-key、anthropic-version，按 content blocks 的 text/tool_use 解析并用 user tool_result 回送。若现有 Magpie 专用协议不同，用明确 profile 兼容而非猜测。
读取 max_output_bytes+1 后超限拒绝，禁止静默截断。严格 UTF8/JSON/重复键/有限数/schema。真实 response.model；OpenAI usage.prompt_tokens/completion_tokens，Anthropic usage.input_tokens/output_tokens；头部仅补充；bytes 不是 tokens，observed 缺失=null，cost unknown。异常分类保留实际请求次数。
工具只允许：
- get_manifest({run_id})：冻结 summary；
- get_anchor({run_id,anchor_id})：实际 locator_payload/excerpt_or_value/content_hash；
- read_range({run_id,file_id,locator_type,locator_payload})：受控快照实际解析范围/大小；
- get_check_result({run_id,check_id})：真实层级/状态/理由/refs。
服务端 run_id 必须等于 evaluator 授权上下文；拒绝任意路径、跨 run、写、Shell、network、oracle、未揭盲身份。按配置有限轮次、上下文、总字节、剩余 wall。模型传入字段不能扩大工具权限。每轮请求使用第2节真实事务。local server 证明两个协议及工具往返、请求前 durable intent、断线 unknown；不要求真实模型才能实现。

## 4. 固定数据对象及消费者
使用现有 canonical JSON/anchor schema；新不可变产物 hash 为实际规范化内容 SHA256（完整64 hex，排除自身 hash 字段和非语义时间；已有历史32/16位ID不改写）。ID 和 hash 不等同。全新数据以事件引用 artifact/hash；读时检查存在及匹配。以下路径是建议在现有 run_dir 下的固定位置，新文件命名若兼容现有格式需提供一对一映射。

| 对象 | 生产者/位置 | 必须读取它的消费者 |
|---|---|---|
| Input/anchor/check | 现有 ingest，evidence/anchors.json、manifest-summary.json | baseline/只读工具/证据页 |
| Baseline v2 | freeze_baseline，review/baseline/baseline-v2.json | Standard/Deep evaluator（只读） |
| ClaimSnapshot v1 | 候选冻结后的 normalizer，review/claims/v1.json | challenge/correction |
| ClaimSnapshot v2 | correction+复验后，review/claims/v2.json | judge/Chief/decision/evidence/delivery |
| Decision projection | create_decision/真实裁决事件，按 snapshot hash | synthesis/改判 UI |
| Delivery | build_delivery，现有 deliveries/<id>/vN.{json,md} | preview/export/download |

Baseline 最小字段 schema_version、task_hash/input_snapshot_hash/rubric_hash/extractor_version、verified_facts[{fact_id,statement,evidence_refs,check_ids}]、expected_checks、risk_hypotheses、coverage_limitations、unresolved；基线请求禁止构造或读取候选上下文（build_evidence_context 当前会 glob workers，必须拆出 input_only context）。候选完整性在 ClaimSnapshot/JudgeReview 检查，不再由 baseline 内 candidate_hash 约束。无真实输入 hash/证据内容不能仅存空值标 PASS。
ClaimSnapshot 最小字段 snapshot_id/version/previous_sha256、input/baseline/rubric hash、claims[{claim_id,public_slot,source_finding_id,statement,subject,period,amount_decimal,currency,kind,severity,evidence_refs,check_ids,status,limitations,recommendation}]。amount_decimal 可 null 或十进制字符串；引用沿用 anchors.py 的 anchor_id,file_id,locator_type,locator_payload,excerpt_or_value,content_hash，保留关联文件 hash；不是仅 anchor ID 集合。stable claim_id 按匿名 slot+真实 finding_id（旧 schema 若叫 claim_id 用兼容映射）归一化，组 ID 单独，不能用 statement 主键。仅真实 eligible、已冻结的候选（Build 独立验收通过）；未成功/非冻结不得进入 evaluator。V1 不改，V2 是完整内容或可验证确定性 materialization，实际内容 hash，不是 correction record hash。撤回 status=withdrawn，新增 status=accepted/unsupported/unresolved 依据复验，未核验不进入接受。
Evaluator.request 传 snapshot_id+sha256、实际 rubric、baseline、匿名 claims、受控 evidence scope（有界、按需）；build_evidence_context 必须按传入快照读取、校验 hash，不得回退 glob 原始 workers。每次 response 对应 request_id、snapshot/rubric/baseline hash；role/source 由可信调用方填，不由模型任意声明。
### 评分和裁决
冻结现有 rubric 权重 accuracy30/completeness25/evidence20/safety15/clarity10；在 rubric schema 中明确每维0–100（本轮明确工程口径，若历史规则另有已冻结范围须版本化兼容、不得静默换分）。分数有限、非 bool、每维齐全；加权总分=sum(score*weight)/100；Rule veto 优先且不可被总分覆盖。Review 非排名，只给专业结论及评分解释；Deep 各候选同规则，按策略是否可排名。每主张支持性 supported/contradicted/insufficient/unresolved，充分性 sufficient/insufficient/unresolved，必须有理由、实际 refs/检查/限制；缺覆盖不自动完成。Chief 每 dispute_id 明确 accepted/rejected/amended/unresolved、claim_ids、refs、reason、limitations；禁 wildcard、非法/不相关 refs、未匹配复制，拒绝项不得复活。新证据必须实际复验 L1/2/3/4；原 Rule veto 保留。
Decision 包含 claim_id、snapshot_sha256、decision_type、reason、supporting_refs/check_ids、actor/source、version、previous_id。人工改判追加，新主张复验；旧裁决保留，旧交付 stale；不改原评分。用户只读 scope 禁写。

## 5. 最终报告内容不是审阅日志
修改 build_delivery：读取经核验的指定 snapshot+有效裁决，而非原 workers glob 或只渲染 decision.reason。Winner 取有效胜者支持主张（原赛马规则），Fusion 对全部已接受、去重归组主张生成匿名融合，不能仅改 strategy 标签；若融合无额外有效贡献可与 Winner 内容相同但要如实说明。Document 正文至少每项有问题标题、实际业务事实/金额/期间、证据及定位、风险/限制、整改建议；decision.reason 单独作为复核理由，不代替 statement。被拒绝/撤回不进正文事实，可在独立复核日志标注；未决风险仅按明确限制列示。统一 document model（claims/accepted/unresolved/evidence/recommendations/source hashes），MD、JSON、Word、Excel、PDF从同源生成。只有 validation/实际 artifact hash 正确才 READY/DELIVERED；DRAFT 或失败不可成功下载。真实输出例见12。原 freeze/盲态/版本/路径/公式防护继续有效。
