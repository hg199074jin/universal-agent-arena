# 04 R2 真实智能评审引擎（最高优先级）

原则：不改变 V1 核心赛马接口；Review/Deep 真实行为闭环。所有 AI 输出视为待验证建议，程序化检查不能冒充独立 AI。测试替身仅在显式注入测试环境；正常运行配置禁止 fallback fake。不可用明确 incomplete/blocked/人工降级。

## R04 P0 固定评分
定位 review/deep.py 117–145，runner.py 1293–1353。现有 scores={"accuracy": float(len(report.judges) * 10)} 按顺序生成分数并记录完成。先移除或 fail-closed，再开发其他链路。
- 正式 JudgeReview 只能从确定性 check、真实独立 adapter 响应或明确人工评审产生，标 score_source、request_id/check_ids、rubric_hash、baseline_hash、candidate hash、evidence_refs、实际模型/能力状态；无分数保持 null/未决。
- 验证评分范围/必选维度/否决/证据、解析失败不能自动给默认分。顺序 seed 用于呈现公平性而非分数。人工裁决与真实 AI 记录分开。
- DEEP_REVIEW_COMPLETED 只在必选实际阶段完成时记录；历史 mock 结果标未验证，不改旧事件 hash。
RED：交换裁判角色顺序、改变候选证据、缺 adapter、返回空/非法评分。相同证据不得由顺序直接决定分数；不同质量可被实际 rubric/证据区分。

## R05 独立 Baseline Pass
定位 review/baseline.py 40–63、review/deep.py 83–103。原基线只 hash 候选。新基线从 task/input snapshot/manifest summary/确定性 checks/冻结 pack/rubric 生成，候选进入裁判上下文前冻结。Worker 可以同时执行，但 baseline 调用必须物理/逻辑限制输入不含候选、身份、oracle；候选 hash 单独绑定 JudgeReview，不作为基线内容来源。
- 先确定性提取事实、数值核算、异常检查与覆盖；需要语义基线时最多一次授权 AI 只读调用。基线输出 schema 见 10。
- 独立 baseline hash 覆盖内容、task/input/rubric/config/extractor version；canonical JSON。基线复用需这些输入一致，而非候选一致。重建新版本注明接触候选限制，不覆盖旧基线。
- 资料不足保留 coverage_limitations/unresolved，不能从候选反推真值。所有裁判引用同一个基线；无有效基线时按冻结规则阻断必要 Deep 或明确人工降级。
RED：同 input/rubric 两组不同候选基线一致；候选注入/身份/holdout 不出现在 baseline request；实际 seeded 异常可被独立检查发现。

## R07 HTTP 适配器（先于 R06 接线）
相关 adapters/http_api.py 104–182, runtime/{events,usage,lifecycle}.py, review/{evidence,deep,budget}.py。
建议统一 JudgeAdapter.evaluate(request,evidence_tools,budget,context)；具体路径随真实现有接口，不创建第二 Runner。
- OpenAI-compatible/Anthropic-compatible 依据各协议适配（消息、tool calls/turns、认证、max output、usage），Magpie endpoint 明确可配。配置来源为冻结 run config，凭据仅安全引用；非 loopback 目标必须明确授权，TLS/redirect 策略避免向其他 host 传密钥；无 silent fallback。限制响应原始字节、解析深度、工具次数/返回大小。未授权、401、429、断线、超时、schema 错误分类且不自动重试未知请求。
- 只读工具 allowlist get_manifest/get_anchor/read_range/get_check_result，绑定 run snapshot、anchor/artifact/范围/分页、匿名数据；不向裁判暴露真实路径、Cookie、Worker identity、golden oracle、shell、通用文件/网络。工具声明与实现一致；实际校验参数、返回内容 hash；工具结果也计入预算。
- 请求前在权威锁内预留预算与 EXTERNAL_INTENT（operation_id、request_hash、stage、provider_ref、scope，不写凭据/敏感正文）；释放锁后发送；响应/确定失败写 EXTERNAL_RESULT（status、response hash、observed、usage）；不确定失败保留 UNKNOWN 与预算，不自动重发。普通 http-audit 仅辅助。重启 reconcile intent。
- requested/configured/observed 分开；实际响应 model/usage body 优先、可信 header 辅助；未知 observed 不拿 configured 填。Token 实际/估算/unknown 分开，货币费用必须有来源，订阅用量非实际货币。max_output_bytes 拒绝截断伪 JSON。真实模型调用不需要新增付费订阅。
测试本地协议兼容 HTTP Server 捕获请求（不是真实模型）：成功、tool loop、非法 tool、请求前 intent、断线后无重发、限流、错误 JSON、缺 observed、body usage/费用 unknown、配置预算不同于默认。真实已授权 Magpie probe 单独记录；未授权只阻断真实试验而非实现。

## R06 Review 1+1
相关 review/evidence.py 28–116, rule.py, rubric.py, runner.py。使用真实 run config 而非 default_config；程序化 rule/evidence 校验仍保留，明示 deterministic。检查实际 findings[].evidence_refs 等 schema 路径及冻结结果，不只顶层空列表；排除 ineligible/未冻结候选，缺数据不能视为完整无错误。
- Review：一个执行者→候选冻结→确定性 Rule→独立 Evidence/Domain（真实 adapter / 受控工具）→主张级支持/充分性、反证、修订建议→冻结裁决→交付。Rule 否决不能被模型票数覆盖。
- 记录独立上下文、rubric/baseline/candidate/evidence hash、实际来源、不可用原因；operator 可见单执行者，judge 仍盲态。no rank。真实模型不可用时 Rule+人工/legacy，可审阅但不得标完整 Review 自动完成。
- 必选独立复核未完成，freeze/交付必须遵从原 R11a 门禁；不能仅写 review.completed=True 或允许空引用通过。
RED：真实冻结候选含嵌套 refs；正确引用但不支持结论；缺反证、错金额；配置 max_judge_requests/tool_rounds=小值；无授权；无复核不能完成，非排名策略不生成排名。

## R08 真实 Deep / 挑战 / 修订 / 仲裁
相关 review/{deep,challenge,panel,arbitration}.py, evidence/groups.py, delivery/synthesis.py, runner.py。现有 challenge 只有编号，new_refs 恒空，arbitrate 默认 adjudicated；不能继续用事件数量当业务完成。
- 检查 Deep 入口覆盖原冻结允许策略（Review/Debate、Race+Deep 等按实际设计核对），不混淆 review_depth 与 strategy；CLI/Skill/Web 统一。先确定性核验和主张多对多聚类（主体/期间/金额/单位/锚点交集，再有限语义），不同表达不自动构成争议；Top-K 按重大性/矛盾/覆盖。
- 两个独立挑战者每人一次批量处理 Top-K，各自看匿名候选及共享基线，不看对方意见；每条 challenge 有 claim、反证 refs、理由、建议、未决原因。非真实调用不能写伪挑战。实际反证再走 L1/L2 及支持性检查。
- 一次集中修正：新实质性主张需新增有效证据并重新核验；允许撤回错误或降低确定性，不为撤回强制制造新 refs。原冻结版本不可改，修订版本绑定旧 hash/new hash；证据不足保留 unresolved。
- 裁判团 roles/独立上下文/rubric/seed 按预算；Rule 结果程序化，Evidence/Domain、Red Team、Chief 真实 adapter/授权人工。记录每角色实际输出及证据。必要角色缺失时 incomplete，不用固定分替补。Chief 仲裁输出 accepted/rejected/amended/unresolved 与理由；无证据不能直接 adjudicated。多数错误、少数正确必须保留证据支持的少数意见。
- 盲态合成只使用已裁定主张；新命题复验，拒绝项不得复活；未解决争议在成果显式限定。独立判断和交付 state machine 遵循原规范。Build 严格区分 postrun 验收，不能用 AI 分数覆盖测试失败。
RED：多数错误/少数真实、同一金额不同期、反证正确、新证据修正、撤回无新证据、工具非法、模型缺失、裁判冲突、预先揭盲、候选篡改；检查实际业务最终输出。

## R09 预算与异常停止
相关 review/budget.py, strategy/budget.py, runner.py, runtime/usage.py。沿用冻结默认 Top-K5、2挑战者、1修正、11计划/12上限逻辑调用、1800s、并发4；以实际 run config 为准。逻辑调用/API requests/CLI invocations/tool rounds/token/cost/wall 分开，不将程序记录数量当真实调用数。Worker、baseline、挑战、修正、裁判、synthesis 纳入冻结预算；实际可控上限前置预留，保留必要终审/交付额度。共享持久账本跨进程原子，不能每阶段新建独立 ledger 重置额度；unknown intent 不释放。并发、超时、取消、429 无无限循环，预算耗尽报告未决/阻断；不能通过预算耗尽跳过必要复核再完成。
RED：两并发抢最后额度、tool loop 超限、低预算不能启动完整策略、未知请求、真实 wall timeout、配置小于默认、保留终审额度；assert 实际 server 请求数/进程数/事件，而非仅 ledger 自增。R-T15–30。
