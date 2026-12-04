# 07 WP5 · 业务操作验收与最终交付

## A. 必须存在仓库内可复现浏览器工程（F-R13）
原 r18-dom-runbook 只能证明真实 Chromium 模板/路由可达，不是完整测试工程。保留该证据，不重复声称未做；补真正脚本。
建议 tests/browser/ 下 README、隔离依赖及版本、fixture generator、start/stop server helper、test_workbench_flow（可拆七页）、安全/窄屏/重连测试。可使用已有 Playwright Python/Node 或明确项目隔离工具；不要求全局安装。若无本地 browser binding，脚本/依赖/运行及 cleanup 仍须完整提交，缺真实执行才 BLOCKED_EXTERNAL；MCP 手工截图可补但不替代可重复脚本。
- 自动生成临时 root、合成 Document/Build、真实有效 fake worker/judge、真实 HTTP server 与一次性交换码、随机 loopback port、浏览器 profile，检查 ready，finally 清理 server/worker/浏览器。无 Cookie/密钥/真实 runs 入库。
- 端到端：Pack preview/confirm→选版本创建任务→候选冻结/评审（原 CLI-only freeze 可由脚本合法 CLI 执行）→授权 CLI Run 打开→点击问题显示原件/金额/L1–4/反证→人工改判→生成 Document→选择版本导出下载→解析实际文件→Agent/History 真实统计。测试合法 read/write scope 与未授权、退出/刷新、跨实例、SSE断线重连/路由切换旧连接关闭、中文375px/键盘、空/错误/加载。不要只断言 DOM 元素存在；检查实际 HTTP 请求/文件内容/事件/业务结果。
- 实际可执行命令由实现者验证后写入 README，不把建议命令写成已实跑。保存脱敏截图/DOM/网络断言和实际 exit code；测试数不是通过依据。S25。

## B. 统一合成业务案例（S26）
复用原 ../phase-r/10-fixtures-and-contracts.md：
C01 同票 P001/P002 实际重复支付5000；P003 另一合同正常5000（不能只按金额误报）；C05 合同上限5835、实付6000差额165；C04 仅提供资料中未见审批，不能直接断言未审批。
独立预设 oracle O1重复、O2超合同、O3资料不足风险；错误 FP-X1 正常同金额误报、FP-X2 确定未审批。输入/真值分开，Worker/裁判不见私有 oracle。不同候选安排多数错误/少数正确；修正撤回错误 X、新增真实 Y，再核验支持性；V2裁判请求及最终报告真实消费 V2。跨格式生成真正文档（非伪扩展名），保留 hash/原始摘录。可增加合同/代码小夹具，不扩展真实企业用例规模。
必须出具一次完整可复现 demo：合成真实 Worker 路径→基线→Standard/Deep 协议真实 local server→证据/修正/裁决→真实 Document 交付→独立合成 oracle 评分→三臂报告→浏览器查看/操作。模拟模型只证明执行/协议/评价链，不能证明模型能力提升；三臂真实 V1 是否执行单列。独立 reviewer 用输入/输出重算5000及165、TP/FP/FN，确认 P003、未审批断言未复活。Build 单独真实临时 repo 计划和独立验收。任何缺少必要产物的 demo 不算通过。

## C. 真实模型与 Office（S27）
- 真实 HTTP Probe 不是唯一未决项。先通过 WP1/2 的本地协议测试、预算、安全，再用已有授权的 Magpie/HTTP 配置试合成资料。用户发 GOAL 仅在已有明确授权额度/模型/endpoint/数据范围内执行；若用户另行明确授权现有订阅内真实 probe，可执行，不新增付费或扩大真实企业资料外传。不得把 loopback 自动当本地模型/无上游外传。
- 保留 env 配置 endpoint_env/api_key_env，实际检查 env 存在性（不打印值），provider/profile/实际 endpoint path/模型能力与可用额度；不修改 Magpie 路由、不硬编码模型、不新增 CLI 裁判 Adapter。额外 egress、付费、未知授权需用户明确批准。只读工具范围固定，记录 actual observed model/usage/cost unknown、request/response hash/预算、真实结果。真实模型不可用=BLOCKED_EXTERNAL，不能替代内部工程。
- 独立列 BA-T06 HTTP、BA-T12 Document Review/Build Winner、BB-T15 Document/Build Deep、D/F三臂、人工核对，不合并成“费用未知”。未知货币成本可以与真实功能通过并存。
- Office 渲染不需要真实企业文件。用合成中文长表/长段/多页/金额测试实际 Word/Excel/PDF：生成、独立解析、内容一致、字体/分页/可打开/实际渲染；优先本机已有工具，项目隔离依赖，若无真实渲染环境才 BLOCKED。实际文件生成不能当 render verified。保留 render_status。准备可执行命令与实际样例。
- Windows 同一最终 V3 SHA 真机 Document/Build/Web、锁/ACL/进程树/恢复/安装回滚；Mac 真实与 fake 分开。只有无真机/授权/人工等真实条件才外部。V1 worktree 先尝试本地历史安全创建；工具/授权不足记具体原因。人工待核对表要已生成，不能把人工工作转嫁为“用户先搭框架”。Tier2/Fusion 实验依旧可选，不能声称严格隔离。

## D. 最终独立验收（S28）
- 以实际最终代码 SHA 为准，检查所有 F-R01–16/F-R05a 和原 R01–20/R-T01–50，逐项证据链接；最终 reviewer 不只看本轮末次补丁，也核对旧未完成项及所有生产路径。实际全量 suite + compileall + node --check（可用）+ git diff --check；准确 Ran/skip/error/fail，记录所有 skip 原因。不得以新增测试数作为成果目标。
- 更新 docs/validation/phase-r/ 的台账/最终报告/未决、原 docs/validation/program/ 的门禁/进度/API契约/证据、README/usage/SKILL，历史报告不可改写原事实。注明旧 5b570b7 自报 CODE PASS 被外部复审重新打开；最终 PASS 若成立以新证据为准。code/automated/real_env 三字段一致。
- 最终报告：每 WP 实际可演示功能、F-R闭环证据、未完成/原因、内部 P0/P1、最新代码 SHA、报告 commit、测试实际数、真实环境矩阵、用户只需执行的必要补验命令。允许 FAIL/INCOMPLETE 如实结束，禁止为了合并改口径。
- 仅内部全部必选通过才 Gate R CODE PASS；原 Gate F 必选真实未完成=PARTIAL；完整 PASS 需所有原门禁。最终不自动 merge main、PR/deploy/force push。
