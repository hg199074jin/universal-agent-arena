# 01 全仓发布审计（固定基线、不是只看补丁）

## 1. 审计证据边界
远程分支 2814b8ff1a81a373bf537570727d96fa62ac6fa3，最终运行代码 5708fa4；目录树完整、未截断，485 blobs。scripts/ 90 files（87 Python、3 HTML/CSS/JS；82 非空、8 空模块，合计 1291026 bytes）；远程读取非空运行源码并按模块筛查关键风险、追踪主要入口/消费者。26 schemas 全部读取并核对字段/枚举；tests/ 148 files，其中 123 非空 .py/.mjs 全部按 blob SHA 读取，检查 test 定义、断言、skip、类内重复测试名等；其余是空模块/fixture/配置文档。6 Pack manifests、配置样例及5份 Skill 文件读取核查。全485文件的 SHA/分类见 audit-inventory.json。不能把机械读取/筛查称为每一行已人工验证。独立执行环境 git ls-remote/clone 无法解析 github.com，因此本次没有独立完整运行项目，也没有动态复现每项。测试开发方记录 1002/0 fail/1 skip 不是本次独立执行结果。审计 findings 是固定源码路径支持的静态判断；每个必须在 Round1 先做实际 RED 验证（若否证则提供完整反证，不能仅口头否定）。全量文件级人工/Agent 联合检查、真机动态测试仍为 Round1 必做，Round2 对最终差异复审。新发现若不属于已列风险也要在 Round1 一并归类，禁止只关闭清单就宣布全仓 PASS。

## 2. 认可保留的成果
真实 HTTP 协议替身、ClaimSnapshot V2、结构化交付、真实 V1 原生 CLI 对照、三臂合成评分、Web 证据/Pack/交付、七页 Playwright 工程及 Office 产物均有实质代码和测试；无需推倒重来。原报告、历史证据和 P2 已修项保留。此次把跨模块重复风险归为11组而非继续新增产品模块。

## 3. 必须整改的具体源码证据
所有链接基线同一 SHA，可用 GitHub blob/2814b8ff1a81a373bf537570727d96fa62ac6fa3/<path>#Lx-Ly 查看；以下行号为当前源码，后续以函数定位。

### RC01 P0 — 已有 intent 无 result 时 HTTP 重发
adapters/http_api.py:254–268 只在 ticket.is_replay AND ticket.settled 时拒绝；runtime/tickets.py:114–140 明确会返回 is_replay=True,settled=False。首次请求可能已送达，恢复再次 _send，违反未知不得重发。tickets.py:114–171 的 replay→ledger.record→append 为分离操作；两个进程同 operation_id 无共同原子决策，可能重复预留/调用或冲突后留下账目差异。现有 test_followup_s11_external_tickets 的 replay 用例偏已结算态；新增 adapter 真实 server + 未结算/并发/崩溃测试。
### RC02 P1 — 账本不是真正可恢复的唯一预算权威
review/budget.py:85–121 捕获 OSError/JSONDecodeError 直接 return，新进程可能仍为0；缺失、损坏、非法数不能当零。tickets.py:142–171 账本与 intent 两步持久化；中断导致孤立预留，重启无法确定。strategy/budget.py:35–45、runner.py:1287、1669–1754 各阶段重新构造 ledger，并可能采用不同 caps；http_api.py:181–195 固定 timeout，未消费真实剩余 wall；总 usage 默认 0 容易误读 unknown。独立冻结预算 plan/cap、恢复和真实请求次数/金额状态，详02。原 10 核心契约已有明确规定，不是新需求。
### RC03 P1 — 状态 CAS、快照/交付不变性和跨进程事务
runtime/lifecycle.py:70–82 先读 canonical_state 再读 expected_version，存在状态来自旧 seq 而 CAS 使用新 seq 的窗口；events.py:354–405 在确认幂等/CAS 前截 torn tail，提前返回或冲突可能未提交 RECOVERY_RECORDED。review/claims.py:69–81、469–485、490–536 固定文件 os.replace，可重复覆盖 V2，读取只验证文件自带 hash、未证明事件中冻结的 hash；baseline.py:915–956 亦未全面绑定读侧。delivery/version.py:182–267 省略 snapshot 时绑定当前；先写 decisions.jsonl 再 append event，事件不含完整内容 hash；307–359 在新版本完成前 supersede，版本文件/事件分别落盘；web/app.py:866–896、2507–2518 进程内锁+先检查 run seq，传 core 的却是另一个 base_version，无法证明跨进程一致。delivery/export.py:84–108 只看 superseded 文件及 READY/hash。要核实人工改判后旧成果是否必然不可继续当现行版、download/CLI 同样门禁；若已满足提供真实负例。禁止加第二权威源，复用现有事件流。
### RC04 P0 — Build approval 未绑定实际执行内容，路径和实际仓库边界不足
delivery/build_apply.py:81–109 创建 plan_hash，但 126–159 执行只比较 approval.plan_hash==plan.plan_hash，不重算 hash；CLI scripts/arena.py:975–997 从可改写 plan.json 读取。因此批准 A 后修改 patches/files 但不改 plan_hash，可以绕过内容审批。157–202 仅检查 '..'/absolute，不排除 .git、symlink/junction 父目录、路径规范别名或临时文件覆盖；65–78 忽略 git subprocess returncode；preimage-index.files 记的是新内容 hash 而非旧内容。CLI 934–1008 未和 Web 一样统一检查 registered Build/revealed terminal、冻结 binding、实际 source repo。winner_binding.py:84–103、186–196 只读文本并拒绝删除；apply 193–195 拒绝新建文件。普通代码开发常新增/删除文件，必须支持明确审批后的常规文本 add/modify/delete；二进制/特殊模式如不支持应明确 BLOCKED 并可输出实际 diff，不得空计划。现有 test_build_apply/test_winner_binding 未覆盖改内容保留 hash、父 symlink、.git、真实 add/delete。
### RC05 P1 — 受限会话可能越权/全局 Oracle 泄漏
web/app.py:2550–2564 scoped_run 无有效 manifest 时仅“不授予 run”，却没有把会话标成只读/无权限；Session 默认 scoped_readonly=False（web/auth.py:65,116–123），instance writes 574–583 可进入。CLI create_server 的 scoped_run 参数及 startup 必须先验证 catalog/受控路径；无效或已删除/未注册 run 必须拒绝而非降为 full。web/app.py:973–976 的 GET golden-case oracle 仅检查 _session，scoped 会话亦可读；1756 scope 为空即 None，aggregation.py:1345–1348、1530–1547 全局 oracle 总数可能混入 scoped 结果。全接口矩阵测试，不仅写接口。web/app.py:352 以原 session_token 作持久化幂等键也是敏感数据治理项；用独立非秘密 session namespace/hash。保持 loopback/Tier1，不虚称 OS sandbox。
### RC06 P1 — Excel/PDF 尚未接入实际证据链，解析上限先读后判
evidence/ingest.py:50–59 仅识别 CSV/MD/DOCX，其余 text；317–329 明写 XLSX/PDF deferred。独立 formats.py 存在读取器不等于生产 ingest/anchors/tools/前端已接线；review/tools.py:413–519 实际 read_range 仅 text/csv/docx/git，Excel/PDF 不可用作完整新证据。用户首要工作是真实 Excel/PDF 财务审计，不能标支持但只有独立 parser 测试。formats.py:55–56 全文件 read_bytes 后判 limit；242–255 与 docx.py:39–52 先 archive.read 再校验解压大小；formats.py:415–430 用压缩 bytes 计数后无上限 zlib.decompress，PDF 解压后内存未界定。ingest.py:291–330 大量文件 hashing/解析中期限检查滞后。使用预判+流式限额、实际结构化 ingest→anchor→L1–4→Web 原件。扫描件/加密/无法解析的复杂 PDF 明确 unsupported，不假定位；不得承诺 OCR。
### RC07 P1 — L1/L2 存在准确性冒充 L3/L4 支持充分
review/claims.py:116–161、395–420 新主张摘录存在就可能 ACCEPTED；evidence/claims.py:54–75、113–126 本身也把“有可解析证据且无反证”当 supported/sufficient；没有 statement 与证据之间的专业关系。review/evidence.py:344–403、595–607 主要核对 anchor 存在与原候选 L2 状态，支持 refs 无必然相关性；review/deep.py Chief 决定 refs 在集合/理由非空仍非充分。delivery/synthesis.py:310–373 接受 decision + evidence_refs 可能把未实质支持的结论送入正文。真实摘录逐字相同但 claim 是错误的例子必须拒绝或未决；无反证不等于事实成立。仅修正状态标签/增加 L3 Check 对象不算通过。
### RC08 P1 — 独立基线过度适配付款案例，正常/非财务任务可能永远 incomplete
review/baseline.py:703–746 从合同、付款、审批规则提取，not facts→incomplete；runner._freeze_shared_baseline 1833–1839 未传可选独立 evaluator；judge_packet.py freeze 要求 complete。没有合同/发票、确无异常的普通制度/代码任务不应被误阻断。当前审计样本提取是有价值的规则实现，不删除；将其置于领域插件层，补真正通用的输入/要求/覆盖基线及 Build 验收证据。“没有发现问题”是有效业务输出，不等于缺资料。
### RC09 P1 — Deep 角色与实际计划/Skill 不一致
review/panel.py:13–19 固定 rule,evidence_domain,red_team,chief；deep.py:157–290 另计 analysis、两 challenger、correction、四 judge 和额外 Chief；runner.py:1652–1755 先 Standard AI 后 Deep，四 worker 路径可能达到14逻辑调用且默认 11/12 下无法完整结束。test_s26_full_chain.py 当前单 worker。strategy/gate.py:15–21、48–55 Team/Hybrid 接受 Deep 但 freeze 仅 review/debate 需要 Deep，是否生产消费对应子任务评审计划未被六策略测试充分证明。Skill workflow step2 示例 Deep 未显式 --strategy，默认 race+Deep 在 planner.py:48–53 非法。保留原六策略区别，不把 Team 冒充 Race。按实际角色 plan 唯一执行，冻结预算并保证实际闭环。
### RC10 P1 — 评测对象和完整评价不一致
comparison.py:435–590 读取 workers 原始归档，synthetic scorecard 以 finding count 选 winner，非最终业务交付；622–687 只把已知 oracle/false claim 的精确文本匹配计入，未匹配主张未作为 pending/完整主张覆盖，空 findings worker 可能无评价。spec_from_dict 135–139 明确只支持 synthetic，不能声称真实三臂模型测评已交付。mappings.py:36–49 完整 key 但 _mapping_id 309–348 漏 oracle_version/claim_group_ids/规则及其它版本字段；aggregation.py:385–404 折回6项 key，可能串 case/rule/版本；446–475 空 oracle 与无 oracle 混淆，部分评价 precision 仍可能输出。必须用真实最终 delivery 比较 V3 的修正成果，分离 worker/discovery/delivery；未知主张 pending，明确已确认空 oracle（0点）与缺真值。真实模式需要已授权配置/人工审核，不能把合成 matcher 改名为真实。可用人工导入实际三臂的冻结结果绑定，避免另造调度器。
### RC11 P1 — 备份未覆盖 V3 新权威数据
benchmark/backup.py:171–206 仅复制 data_root 的 golden/tracks 三类流与两目录；benchmark/mappings.py:62–78 新 mappings/events.jsonl、evaluations/events.jsonl 在 root 自己的流目录。完整恢复不应丢失评价、贡献画像、历史和 comparison 结果。backup 复制 stream 后从源重新 hash，运行中变化可导致备份不可复验；restore 282–295 直接复制/删除，需预检全部 manifest、禁止额外/未签名文件、分阶段发布和异常恢复。区分 benchmark-only 备份与完整 Arena 工作区备份；原用户承诺的 benchmark 权威数据和安装回滚必须不丢，run 资料是否单独备份须在说明中如实注明。新 schema 兼容、不重写历史事件。
 
## 4. 全仓各模块检查要求
| 模块 | 本次静态结论 | Round1/2 必验 |
|---|---|---|
| adapters/config/preflight | CLI 四适配存在；预算/HTTP见 RC01/02；配置不硬编码 | 能力探测、返回码、缺授权、模型事实、时间限制、env/秘密 |
| workspaces/process/scheduler/verification | 有隔离工作区与独立测试；Build 写入见 RC04 | POSIX/Win 进程树、取消/重试、临时目录、输入 hash、清理未知、同基准 |
| runtime/storage | 事件 hash/锁/SQLite投影已有；RC01–03 | torn tail/完整坏行/并发 CAS/rebuild/注册/tombstone/崩溃 |
| evidence/review | 可用基础能力；RC06–09 | 实际文件→证据→裁决→报告，少数正确/无异常/真实反证 |
| delivery | Office真实生成；RC03/04/07 | 内容 hash/改判/重复/旧版/导出/下载/Build 独立验证 |
| strategy/taskpacks | 六策略及安全导入存在；RC09 | 实际计划与执行一致、六pack、恶意输入、oracle不入worker |
| benchmark | 合成三臂、评价完成记录存在；RC05/10/11 | 实际交付、分母、scope/恢复、人工真值 |
| web/Skill/CLI | 七页浏览器实测证据；RC03/05/06/09 | 全路由授权、跨面相同资源、真正 DOM 交互、错误反馈 |
| tests/schemas/pack | 全代码机械筛查、26 schema、6 manifest | 全文件级独立复审、schema契约回归、反证/测试质量；不得减断言或跳过 |
| 安装/发布 | 有临时 HOME 测试 | 真实 Mac clean install→upgrade→rollback→再启动；同 SHA 实际模型链 |

上述表的“存在/有证据”不是该模块已经独立动态 PASS。Round1 独立全仓审查仍是必验。发现其他真实 P0/P1 归入最近工作包，冻结 Round1 清单；P2 仅修影响首发可用性/正确性的项，其余登记。此处不以假想所有缺陷已穷尽替代最终审核。
