# Universal Agent Arena V3.0 Phase R 总 Goal

用户批准以一次本地 ZCode Goal 连续执行发布前联合整改（不是重做产品）。仓库 https://github.com/hg199074jin/universal-agent-arena ，分支 feat/arena-v3-program。外部源码审阅基准 5232758a19406cf03d2e00fe14523053d7b464b0。先 fetch、检查本地实际 HEAD/未提交修改/工作区；保留已完成成果，不回退。完整读取本目录 README、01–10 及 task-ledger.template.json，原冻结 V1.1/一二审/全周期交接包和当前源码、验收文档。当前建议 Gate F FAIL/REQUIRE_FIXES，先复现并确认问题。

用户发出本指令即采用本包三个项目级实施决议：ADR-R01 支持明确授权 CLI Run 的 Web 访问（不删授权门禁）；ADR-R02 保留安全受控 Web Pack 导入（未通过先硬禁用）；ADR-R03 Web Document 复核/生成/导出，Build 实际审批/Apply CLI-only 后端强制，Web 只读真实计划和结果。其他原冻结设计、权限、安全和验收不降低。

连续执行 R0→R1→R2→R3→R4→R5→R6，覆盖 R01–20、R-T01–50 和受影响原验收。R0 基线+独立预审+台账；首先使固定 Deep 评分正式路径 fail-closed。R1 权威事件/版本/幂等/Apply；R2 真正 Review/Deep、独立基线、HTTP、只读工具、挑战修订仲裁、实际预算；R3 黄金集映射、真实指标、三臂对照；R4 受控跨端/Pack/证据/交付/Agent七页；R5 浏览器/Office/真实模型/平台；R6 最终增量独立终审及全量回归、文档统一。

每项先 RED 后 GREEN，检查实际源码 diff、生产调用链和最终业务输出，不能仅测试函数/事件/状态/HTTP200。已修问题用实际证据关闭；未证实风险先专项复现。相同问题两次失败换独立根因分析，最多五轮实质整改；P0/P1 不降级，阻断相关依赖，继续独立任务。正常门禁通过自动推进，不等用户逐阶段确认。建立 docs/validation/phase-r/ 台账、进度、证据、评审与最终报告，持续小提交，恢复时查真实 intent/进程/Git，禁止重复未知请求。

使用现有已授权模型订阅及预算，不增加未经批准费用、不修改 Magpie 或全局配置、不写死模型、不外传真实企业资料、不装未经批准全局软件；测试替身只显式用于测试。Windows V3、真正人工、真实授权不足可 BLOCKED_EXTERNAL；HTTP/评审/映射/三臂/DOM/Office 工程缺失是 INCOMPLETE_INTERNAL，必须实现。Tier2 与实验代码 Fusion 可选未实现不阻断可信核心，不能声称严格隔离。

最终以实际冻结 SHA 审阅（包括旧 084fa83 后全部未审运行改动），真实全量测试和 20项整改证据。只有内部 P0/P1 全关闭才 Gate R CODE PASS；如仍有外部验收则 Gate F PARTIAL，完整 PASS 需原全部必选真实验收。最终只提交/推送脱敏独立开发分支，禁止自动 merge main/force push/PR/deploy，停止等待用户最终合并决定。无需重新发逐阶段指令。
