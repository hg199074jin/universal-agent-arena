# 02 最终修改契约（逐组可执行；不重写项目）

本文补充原 V1.1/R01–16、Phase R 及 phase-r-followup/10–12。若现有接口同义，兼容原名称/调用方；下列是行为和数据约束，不要求创建同名新模块。实现者先在原 SHA 写可失败的真实负例，再实现；以实际生产路径、返回值、落盘产物、下一消费者为判据。

## A. RC01/02：外部操作与预算唯一事务（先做）
文件 runtime/events.py,tickets.py,review/budget.py,strategy/budget.py,runner.py,scheduler.py,adapters/http_api.py。
1. 用现有 StreamWriteLock 提取 append_locked/read_recover_locked，不在同一锁内调用公共 append/replay。一个 run 的权威流中冻结 BUDGET_PLAN（可复用已有事件/字段）与 plan_hash、deadline、caps、角色和 stage ID。首次 reserve 必须在该锁内从事件投影核算、检查剩余额度、查 operation_id、写一个 durable EXTERNAL_INTENT；它同时就是预留事实。释放锁后才允许真实 HTTP/Popen。ledger.json 变派生视图，可缓存但不能覆盖事件的实际计数；已存在 run 缺 ledger/坏 JSON 必须由流重建或 BLOCKED（不能清零）。独立 HTTP/CLI/逻辑/工具/观测 token/turn/cost 口径保留，严谨区分已发送/未知/确认未发送。
2. operation_id = run_id + frozen_node_id + role/attempt + round_index；request_hash 绑定真实 canonical payload+provider endpoint profile/model/工具上下文摘要，不含 secret。重复相同 key 不再发，即使 unsettled；不同 request_hash 同 key 409/显式冲突。两个进程同 ID 只有一个 new ticket，另一个 replay。不能靠只改 http_api.py 的 if 而让 ticket 原子性继续有缺口。
参考逻辑：
```python
with StreamWriteLock(run_stream):
    state = read_and_recover_locked(run_stream)
    old = find_intent(state, operation_id)
    if old:
        require_same_request(old, request_hash)
        return ExistingTicket(old, result_or_unknown(state, old))
    require_frozen_plan(state, plan_hash)
    require_deadline_and_budget(state, reserved)
    append_locked(..., kind="EXTERNAL_INTENT", payload={...,"reserved":reserved})
    return NewTicket(...)
# outside lock
if ticket.is_replay: return cached_verified_or_blocked_unknown(ticket)
send_once(timeout=min(config_timeout, remaining_wall_seconds))
```
已完成的 result 只有绑定完整 hash 的业务/协议产物才可复用。响应失败、未知、进程崩溃必须真实记录；未知保留 reservation，只有可靠证明确实未发才可追加解除预留事件。append result 同 key 内容变化拒绝，不重复结算。旧 ledger 迁移只读，不能凭猜测补费用；无法证明余量的旧活动 run 禁止继续外部调用。
3. Frozen caps 不被 Standard、Deep 或策略重建扩大；以实际 deadline 限制网络、工具、spawn、wait。HTTP socket timeout 不保证整体 wall（慢速流需按总期限退出）；已发请求未知不重试，重定向/越权/超长/非法 JSON 停止。区分 transport success 与 business validated；工具结果受控长度，续轮计 API/tool 但不重复 logical。禁止缺 usage 时填0；可见字段 null/status unknown；成本仅真实记录。
4. RED/GREEN：直接走生产 adapter+真实 loopback server，预存同 ID intent 无 result→0新增请求；用 barrier 两 OS 进程争同 ID/最后一额度→1真实发送；中间 kill -9 后恢复仍保留预算；损坏/删除派生账本而事件已用11→恢复11或拒绝；修改 config cap/deadline 不影响旧 run；HTTP 超过剩余 wall 退出且 result unknown；4 worker Deep 的每个真实请求与 intent/result 一一对应。不得仅测 reserve helper。

## B. RC03：事件和不可变产物发布（与A共用事务）
1. runtime/lifecycle.transition_run 在同一个 authoritative snapshot/lock 获取 state+seq、校验边、append；不能分别读取后 CAS。事件回放检查完整 hash 链，先验证完整行，再备份 torn tail 并记录 RECOVERY_RECORDED，再处理幂等/CAS；即使本 mutation 冲突或 replay，恢复本身仍有独立 durable 证据。只读不修改、不恢复、不覆盖 manifest；projection 仅更新到已提交 seq。
2. baseline/ClaimSnapshot/裁决/DeliveryVersion：原子临时文件 fsync→发布不可变内容→权威完成事件，事件中存 artifact path/hash/version/parent hash；同版本同 hash 幂等、不同 hash 拒绝；读侧查冻结事件再读/验证 hash；文件内部自算 hash 不足以证明已冻结。崩溃留下 orphan 不可被消费，恢复命令显式列出；历史缺字段兼容只读，不隐式升级旧运行。
3. decision mutation 的 expected_run_seq、claim_id、snapshot_sha256、base_decision_version、reason、idempotency_key 统一进入 core 事务，严格类型，权限先于幂等。decision 事件含完整内容或不可变 artifact/hash；原 decisions.jsonl 与 .versions 可作为 projection，不是第二 authority。两个不同 claim 的并发同 seq 写仅一个成功（另409）；合法同 key 请求重复返回原结果而不重复分配。Web/CLI 全部走相同入口。preview 纯读不分配版本/不生成 READY。execute 绑定实际 claim/evidence/decision set hash 与 strategy，完整 validated 后才 READY。旧版可保留审计轨迹但新决策/撤回后旧版不再可作为当前成果 export/download；新生成失败时不自动抹掉上一份已完成成果，显示 stale 或失败原因。导出记录绑定具体 delivery hash，文件下载校验当前权限/hash及适用 stale policy。
4. RED/GREEN：state+seq 竞态；两个独立 Web 实例+CLI 同 seq；相同 mutation 重试；write artifact 后 kill、append 前失败；手工重写 snapshot 并重算内部 hash，仍被事件绑定拒绝；V1/V2 同版本不同内容拒绝；交付中途失败不产 READY；改判后通过 CLI/API/旧下载链接均不误标当前版。torn tail+幂等重试仍有恢复事件；完整行损坏不截除。单元测试、实际进程和 API 合作验证。

## C. RC04：Build approval 与真实 apply（P0先修）
1. plan_apply 生成 canonical Plan v2：run_id、冻结 verdict/winner_binding hash、repo_realpath、git_common_dir、target_head、source_base_head、operations:[{op,path,old_sha256,old_mode,new_sha256,new_mode,artifact_ref}], plan_hash=SHA256(不含自身 hash 的规范结构)。approved_record 绑定 plan_hash、result_hash/operation set、repo/HEAD、审批人/来源、过期时间。Approve/Apply/Verify 都从冻结事件/产物读取，不信任未验证 plan.json；每次重算完整 hash，patches 实际 bytes hash 核对；无效、缺字段、不同 target repo/HEAD/source 或未揭盲/非 Build/未注册/未独立验证均拒绝。手工 operator plan 如果原功能保留，必须显式独立来源及相同 approval/hash，不能伪装 winner 或绕过 Build 门禁。CLI 与 Web plan/preview/verify 共用同一个 validator；Web approve/apply 后端继续403。
2. 用安全统一路径 helper，拒绝空/绝对/盘符/UNC/..、NUL、.git 任意大小写、路径冲突、symlink/junction/reparse/special file、解析后逃逸、existing parent symlink；对新文件校验最近存在父目录。用 git status/rev-parse 的 returncode/准确结果验证真实 clean HEAD；不信任 subprocess 空输出。先生成完整 preimage（实际旧 bytes/hash/mode，新增标 absent）及操作列表，所有文件预检通过后才进入写阶段。使用受控每 repo 锁、同目录唯一临时文件、安全权限/字节替换，避免固定 .arena-tmp 踩已有文件。立即写前再次校验 HEAD/dirty 和目标 preimage；不能声称阻止非 Arena 进程的任意竞争，发现变化停止。
3. 从冻结 winner 的独立验收 worktree/归档和真实 git diff metadata 取得操作，不靠字符串正则解析复杂路径。常规文本 modify/add/delete（rename 可用 delete+add）必须支持；不支持 binary、submodule、symlink、特殊 mode 时在 plan 阶段明确 BLOCKED、输出真实差异供人工处理，绝不空计划/部分成功。实际 preimage hash 是旧内容，不是新内容。保持失败后不自动回滚：记录实际已写、未写、失败原因、人工恢复指引；verify 从真实文件/存在性/模式/HEAD+接受命令复验，不只看日志。
4. RED：批准 A 后修改 plan patches 但保留旧 hash→0文件变化；恶意 path(.git/config、symlink parent、../、不同 repo、错误 HEAD)→0文件变化；未揭盲/非 Build/未知 run 拒绝；CLI/Web计划同 hash；真实新增/删除/修改后 independently compare diff+验收测试；故障中断保留准确 preimage 和恢复证据。跨平台 path 名/Unicode/空格负例，Windows 实机不足则不认证 Windows。

## D. RC05：Web capability 明确且 deny-by-default
1. create_server/ArenaApp startup 验证 scoped_run 格式、catalog 注册、目录与真实权威流一致；无效直接拒绝启动或换票，不能生成 full session。session mode 明确 FULL_OPERATOR/SCOPED_READ_ONLY（保留现有 run grants），无效/空 scoped 永远 none，不通过 run_ids truthiness 推断全权。所有 route 用统一 authz(action,resource)；GET 也需要资源授权。仅 full operator / 显式 evaluator scope 可 read Oracle，scope 不含真值则403；oracle/holdout 不进 worker/judge。历史 aggregation 的 scope 限制到 authorized run/trial + 对应 oracle case/version，不能泄露其它案例数、内容、身份、路径、费用等全局统计。
2. 幂等 namespace 只持久化非 secret ID/hash，不能保存 session bearer 原值；保留 HttpOnly、SameSite Strict、Origin/Host/CSRF、一次性 code 原子消费/实例校验/过期撤销、no-store 与无第三方请求。可按批准 scope 展示 CLI run，不因创建来源授予全盘读写；有权限才可 Document execute/export，Build apply 继续 CLI-only。
3. route inventory 自动生成并实际请求：每个 GET/POST 用 full, scoped-A, scoped-B, unauth, wrong Origin/CSRF, stale cookie, empty/invalid scoped, revoked/deleted run。A 请求 B artifacts/metrics/oracle/exports/pack/create 等必须403/404且无副作用；合法 A 读正常；历史仅 A，不可获 B 数量。Web 仍仅 loopback；不得新增账号/租户体系。

## E. RC06：实际文档证据和解析防护
1. ingest._detect_type 对 .xlsx/.pdf/CSV/MD/DOCX/text/git 明确分类，不支持二进制标 unsupported；复用现有 formats/docx/parser 接口，实际接入 ingest、anchor_dictionary、review/tools.read_range、Web preview、verify；同一 frozen file hash/locator/content hash，不能凭 worker 自报或回读可变源。xlsx：sheet/cell/range、原值/公式/缓存分离、行列 bounds、金额 Decimal、缺缓存不自行推算；PDF：采用项目隔离依赖可用的真实页级 text parser（如 pypdf），没有可靠页定位标 document-level 或 unsupported，不能把全文复制成每页。扫描/加密/损坏明确不足，提示补件，不做 OCR 新需求。DOCX 段/表保留。
2. bytes 限制在 open/read 前检查 stat；限长流式读取最多 cap+1，压缩档先检查 ZipInfo size/ratio/count/总量，再 bounded stream，不以 archive.read 后判；PDF 对输入、解压、页数、总输出、CPU/总 wall 设限制，不能 zlib.decompress 无界；解析不受控则用有资源/超时的隔离子进程并清理，超限不产生部分“已核验”锚点。CSV 流式行数/字段长度，hash 阶段与递归遍历也有预算；真实大表可按明确范围分块，覆盖限制写入 manifest 和结论。不能为了 cap 假装已查完整表。
3. 测试：非财务纯文本、正常合同、中文 DOCX、实际 openpyxl 生成 XLSX（含公式/不同 sheet/真实金额 6000、5835），实际多页 PDF（第二页唯一金额/中文摘录），走生产 start→真实 anchors→tool→L1/2→L3/4→Web定位→导出解析。大压缩比/超限 archive、PDF 恶意/损坏/加密、CSV 超长/多行、文件被改/跨 run 均拒绝或明确 unsupported，测试需证明读取在 cap 处停止而非读完才返回。Office/PDF 输出格式边界继续诚实说明，不新增桌面排版工程。

## F. RC07：专业判断是真实 gate，不能由引用/人工点击代替
1. 保留原 L1 existence/source hash、L2 excerpt exact/content hash。增加明确 L3 support_status 与 L4 sufficiency_status，绑定 claim_id+snapshot hash+statement hash+rubric+实际 refs/checks，分别存权威 Check/Decision。确定性规则（金额/日期/同发票/总计）可直接证伪；复杂语义由独立 Evidence/Domain evaluator 按证据及反证给出理由、限度和检查，证据不足时 unresolved；模型意见是可复核的专业判断，不宣称客观绝对真理。新 claim 初始 PROPOSED，L1/2通过仅 evidence_verified（可作为字段，不必改冻结 status enum）；L3 supported + L4 sufficient 且无 veto 才能 accepted；未知/矛盾/缺范围不能按已接受事实。
2. Standard 初始 verdict 的逐 claim 结果应被 snapshot/decision/Delivery 真实消费；Deep 修正候选 V2 新主张必须重新评审，不能仅复制原支持性。Chief 每个 dispute 对应 claim_ids、snapshot hash、真正相关 refs、理由、支持性和充分性，撤回/否决不能被总分或“accept”复活。人工改判提供实质理由/新增有效证据并走复验，新 decision version，不能把原 unresolved 变成无证据事实。少数正确保留。报告的事实/推断/风险/限制四类分开，拒绝或撤回仅在 review log，不能正文误报。
3. 固定反证：P004/C03/INV003 单次3800，原文逐字真实但声称重复付款；L1/2通过而 L3/L4失败；C04没有提供审批材料不能写“从未审批”；6000−5835=165，明确计算/合同/实际付款锚点，错误金额166不得通过；少数正确与多数错误；V2新增合理主张仅在后续真实 evaluator 消费后接受；decision/交付/Office 不得出现错误事实。使用额外独立变体数据（名称/金额/结构不同），禁止针对 C01/C05 硬编码。
 
## G. RC08/09：通用基线和唯一角色计划
1. baseline v2 保留字段兼容，提取独立通用层：真实 task 内容/验收条件、输入 inventory+hash/格式覆盖、事实/待核查命题、适用 rubric/规则、未知和检查计划；领域层使用现有 Task Pack/规则，财务提取器是可选专业组件。已核实正常事实、零异常、代码验收要求均为有效基线；没有“已查出异常”不是 incomplete；真正无输入/无覆盖/必要专业核验失败才阻断。确定性不足时最多1独立输入-only baseline AI 请求（不得读候选/oracle），proposed 不能假装 verified。冻结前/后 hash 绑定、复用不能读错版本。Build 基线从冻结 spec、HEAD、独立验收命令和结果得出，不要求合同/付款。
2. 一次冻结 plan：唯一 stage/node role、依赖、candidate group、实际 adapter、预留 logical/API/CLI/tool/时间、是否必需及终止条件。所有执行者消费同一 plan；Rule 是确定性程序，analysis/解析/算术不是 AI 调用；Deep default 4 workers + baseline最多1 + 两挑战者各1 + correction最多1 + Evidence/Domain一次 + Chief一次 + synthesis最多1 = 最多11逻辑，另1预留有显式必要性及安全权限；工具续轮独立计 API，不能再扣 logical。不要先执行一套 Standard AI 再跑重复四评委；必要的确定性 L1/2 先完成，Evidence/Domain 对修正后的快照逐 claim 专业核验、Chief 仲裁，不缺失原必须职责。实际需要额外角色则规划时减少可选步骤或阻断/显式新授权，不能自动增 cap。匿名裁判不同角色 fresh context、无身份/Oracle；模型家族不能证明则不假称。
3. 六策略：Direct 单worker/确定性；Review 1+1 不排榜；Race Standard 多worker；Debate Deep 多worker（用户四 Agent 深度赛马入口就是 Debate）；Team 有实际子任务依赖、集成验收、无全局排名；Hybrid 仅同 task/baseline group 比较、实际依赖/集成，不能把子任务结果拼作统一排名。Team/Hybrid Deep 既然 UI/CLI 接受，必须实际消费必要 review stage/同组裁决，或在 preflight 根据被冻结兼容规则明确拒绝该具体无可执行计划的组合，不得静默降级为 Standard。原六策略产品承诺保留。统一 CLI/Web/Skill 策略选择、plan_hash、真实执行、freeze 条件；Skill Deep 示例明确 --strategy debate/review；旧 CLI 兼容，但错误组合可操作地报错。
4. RED/GREEN：纯制度/普通合同无异常/代码安全/Build Deep 都完成有内容基线；四真实 fake CLI+真实 loopback Judge 的 Debate 完整运行，在原预算内到 freeze/reveal/delivery，调用日志、role、refs、真实产物齐全；任何必要角色失效→INCOMPLETE不能 freeze；六策略各实际行为、Quick/部分 quorum/同组限制/Team 集成失败；真实授权模型的 Mac probe 见04。原 S26 单 worker 继续保留并增加四worker与非财务变体。
 
## H. RC10/11：评测与备份（无需新产品模块）
1. 复用 evaluation_key 全部字段 cohort/track_id/version/trial/arm/case_id/version/oracle_version/run_id/attempt_id/candidate_id/rule_hash（再绑定评价对象层级与实际 artifact hash）；mapping_id 包括完整 key + point/false id + canonical sorted group ids；版本追加不覆盖历史。聚合、completion、profile、export、Web 使用同一 full key。case/point ID 跨版本不得混淆。真实无 oracle=not available；已人工确认空 oracle=0真值，FP按已评错误主张、recall null；未完成覆盖不产正式 precision/recall（可另列已评子集及标签）。每个实际 claim 必须 reviewed/confirmed false/mapped/pending；无关误报不在既定 false list 也必须待核，不能 silently drop；零 findings 仍可作为真实评测单元。独立 scorer 不读作者身份、不得把 Worker 输出当最终交付。
2. 三臂使用同 task/input/冻结 rules/case/预算，V1 固定原生 CLI，Direct 与 V3 完整策略路径。分别绑定 worker_raw、arena_discovery、final_delivery 三层输出，不混合。合成 fixture scorer 可以 exact match，但标 synthetic，unknown remains pending；真正 final_delivery 读取已冻结/已交付内容及 hash（V1 无新 delivery schema 时用原生冻结 verdict/result 明确兼容映射）。V3 新增/撤回后的质量变化必须反映在 final 层。真实 mode：不强制自动发起昂贵跑分，提供明确配置下的真实三臂 run 及人工复核导入路径，验证原生来源/相同基准/冻结成果；不能把 synthetic=true 参数改为 false 冒充。没有真实人类 oracle 则“未评测真实模型能力”，不阻断工具功能。原 V1工作树与三臂结果实测保留。
3. 备份设计：明确 benchmark authority 与 run root 范围。列出所有权威目录/流（golden/tracks/catalog/oracle-viewed/mappings/evaluations/实际 comparison、trial link/引用 artifact 及必要运行引用）；采集同一稳定快照或拒绝 active writer，复制后按目标 bytes 计算 manifest SHA256/size/type/relativepath、记录 scope/schema/stream seq/hash；临时 staging fsync→原子发布；不复制 secret/config/无关缓存。restore 先验证 manifest 及全部实际文件集合、hash、路径/symlink、流 replay、所有引用及目标分叉/tombstone，不能复制未列入 manifest 的文件，临时恢复→校验→原子切换/可恢复事务；禁止覆盖有分叉的新事实。run root 全量备份可单独明确入口或版本化用户目录复制说明，不能声称 benchmark backup 已保全部资料。升级/回滚保留 V3 事件与数据，旧 core 不写新 schema。
4. RED/GREEN：同 trial/candidate 不同 oracle/case/rule/attempt/scope，绝不合并；同点多主张按 oracle 去重而保留独立证据；partial/unknown/空 oracle 预期不同；未匹配假事实 pending；原始 TP1 FP1，修正最终 TP2 FP0（oracle 2），分别 Precision .5/1、Recall .5/1；真实 V1 arm 从 pinned SHA 运行；backup→fresh root→聚合/profile/trends/scorecard 相同，mappings/evaluations 不丢，分叉/缺流/未列文件/中断/损坏拒绝；旧版本只读。 
