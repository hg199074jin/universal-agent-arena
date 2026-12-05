# Universal Agent Arena V3.0 · Phase R follow-up 总 Goal

用户批准继续当前 feat/arena-v3-program，不推倒重来、不扩大为 V4。外部复审基准 b70b215eab66e50140424a7c3b83b774cfface12（代码 5b570b7，随后仅报告提交）。本次外部结论 REQUIRE_FIXES；认可旧固定评分 P0 已关闭及已有实质修复，重新打开仍未完成的原必选任务。

先 fetch、核查本地 HEAD/worktree/未提交修改，保护既有成果。完整阅读 docs/implementation/phase-r-followup/ 全部文件、原 phase-r/ 50项矩阵及 ADR-R01–03、原架构和最新验收报告。优先读新增 09-owner-self-review.md、10-core-contracts.md、11-data-web-contracts.md、12-vertical-slices-and-golden-output.md（明确数据契约、事务参考逻辑、角色与预算、真实标准输出及实施切片）。09–12 对同一具体实现优先于03–08的建议描述，不降低原约束。冻结真实基线/RED、独立预审、台账。不要先写 PASS 报告，不靠增加测试数量完成任务。

严格限定五工作包：WP1 真实 Standard/Deep、独立基线、HTTP adapter、V2候选及实际仲裁；WP2 跨进程预算/权威 intent/CAS/授权/真实 Build binding；WP3 每试验完整评价、互斥 cohort、真实画像/统一导出、三臂质量比较；WP4 受控 Web Pack、证据点击定位/改判、Document 生成导出下载、Agent/历史；WP5 可复现浏览器操作、合成审计全链、Office/真实环境、最终独立终审。实际依赖先 WP2-a 再 WP1，严格按照 12 的 V0–V11 竖切片（每切片生产者、消费者、真实入口、业务结果一起交付；不新增工作包），并遵守02的门禁。覆盖 F-R01–16（F-R05 含预算子项05a）、S01–28 和原 R-T01–50 受影响回归。原 ADR 不改变：CLI Run 明确授权、Web Pack 受控导入、Web Document 写/导出、Build实际写 CLI-only。

每项先 RED 后 GREEN 或已有修复的实际负例复验，必须证明生产入口→真实调用→权威产物→下游消费→最终业务输出。独立 reviewer 必须用原要求和实际输出审查，禁止用 hash/函数存在/事件数/HTTP200/HTML字符串/AWAITING_JUDGE 代替。特别检查真实 Standard 请求、HTTP 请求前 intent、两个独立OS进程最后额度、修订V2真正进入后续裁判和报告、三臂TP/FP/FN、Web实际操作。缺真实模型不妨碍 local协议server及合成业务验证。

按 02 执行，创建 docs/validation/phase-r-followup/ 证据台账；原 Phase R/程序报告同步且保留历史。正常通过自动继续，不逐阶段等用户。相同问题两次失败换根因/实现策略，最多五轮实质整改，仍失败如实阻断依赖、继续独立项并最终停止，不能无限循环或降级。严禁把内部缺失/O2/O3/无生产调用者/浏览器脚本缺失归外部。

只使用已有明确授权的本地模型/订阅/预算；可用既有授权 Magpie HTTP 对合成资料真实 Probe，先完善适配器，未确认授权不调用；不新增 CLI 裁判、额外费用、模型硬编码、全局安装/配置或真实企业资料外传。不打印凭据。Windows、人工核对、真正缺模型授权/工具可 BLOCKED_EXTERNAL，工程必须完成；Tier2/实验Fusion可选未实现，高风险 fail-closed。

最后同一实际代码 SHA 全量回归、原矩阵及 S01–28 证据、独立终审；仅所有内部必选完成且0 P0/P1 才 Gate R CODE PASS，真实缺项 Gate F PARTIAL，原必选真实全过才 FULL PASS。没有完成就报告 FAIL/INCOMPLETE 与剩余缺口，不虚构 PASS。允许脱敏小提交/推送现有开发分支，禁止自动合并main/PR/部署/force push。完成可安全执行的全部任务后统一汇报并停止，等待用户决定。
