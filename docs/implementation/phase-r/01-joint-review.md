# 01 联合独立审核：结论、源码证据和裁定

审阅锚点：5232758a19406cf03d2e00fe14523053d7b464b0。ChatGPT 已读取四份交付文档、backlog、API 契约、原冻结设计及关键源码；未全仓逐行审阅、未独立复跑自报的 631 项测试。Grok 意见由用户转述，本包保留其认可项与不同建议，不宣称已独立验证其全部结论。所有锚点均是旧审核 SHA 下的证据；当前开发先重新定位、复现、核验是否已修，不能照抄行号强行打补丁。

## 证据台账

| ID | 事实/来源 | 源码位置（相对 scripts/arena/） | 裁定及任务 |
|---|---|---|---|
| J01 | ChatGPT：正式 Deep 使用 scores={"accuracy": float(len(report.judges) * 10)}；Runner 调用并记录完成 | review/deep.py 117–145；runner.py 1293–1353 | 确认 P0；R04 |
| J02 | 挑战只创建两个编号；集中修正 new_refs 恒空；默认仲裁 adjudicated | review/challenge.py 13–20；review/deep.py 233–247；review/arbitration.py 70–99 | 确认实现缺失 P1；R08 |
| J03 | 基线为 candidate_hash 及其哈希，没有专业检查内容；从候选后才冻结 | review/baseline.py 40–63；review/deep.py 83–103 | P1；R05 |
| J04 | Review 调 default_config；只运行程序化 Rule/Evidence；引用检查只遍历顶层 evidence_refs；未见 HTTP 接线 | review/evidence.py 28–116；runner.py 1293–1314 | P1；R06–07；嵌套 findings 证据需复现 |
| J05 | HTTP 请求后才写普通 audit；header-only usage；configured 当 model；无结构化裁判协议 | adapters/http_api.py 104–182 | P1；R07/R09 |
| J06 | Web 指标输入无 mappings、track_events；attempt 只有 status；全局 confirmed 点不按 case 版本/tombstone | web/app.py 956–1036 | P1；R10–11 |
| J07 | TP 未与 Oracle 交集；无映射提前 no_truth；趋势按候选+周合并多类型并声称不合并 | benchmark/metrics.py 62–95,188–232 | P1；R11 |
| J08 | V1 测试无条件 skip；Direct/Hybrid 只比 AWAITING_JUDGE 和 cost_status | tests/e2e/test_phase_d_acceptance.py 39–81 | P1；R12 |
| J09 | Session.run_ids；issue_code 只存时间；exchange 未授目标；Web create_run grant；history 列表全索引 | web/auth.py 53–138；web/app.py 104–112,222,428–435,1526–1544 | R16 解释偏差/授权接线 P1；R13/R02 |
| J10 | Pack 导入只要求 source_ref/authorization_ref 非空；黑名单；失败可能遗留目录 | taskpacks/loader.py 58–85,100–154；web/app.py 913–953 | P1 安全设计/待负例复现；R14 |
| J11 | 前端写 CLI-only，后端 deliver execute/export/approve/apply 可达；Web plan 空 files/patches | web/static/app.js 451–486；web/app.py 522–548,610–618,1193–1264,1444–1484 | 确认不一致 P1；R03/R16 |
| J12 | expected_version 缺失可跳过，先检查后调用；重放 create_key 返回已有 run_id 无授权检查 | web/app.py 58–62,104–112,628–639 | P1；R02，实际并发副作用须 RED |
| J13 | 证据中心只显示 SSE；预览按全局 file_id 搜索，可能多授权 Run 歧义 | web/static/app.js 414–449；web/app.py 1389–1442 | P1；R15 |
| J14 | Agent/Pack 基本目录，历史 JSON；未证明真实画像/导入及交付交互 | web/static/app.js 324–365,488–542 | P1 产品缺口；R17 |
| J15 | load_run 直接读 manifest，恢复直接写；是否违反事件权威须复核完整调用链 | runner.py 335–347,545–553 | 专项验证，未证实数据损坏；R01 |
| J16 | 历史三页 DOM 脚本临时，新增四页协议 smoke；Mac Office/真实 Deep/HTTP 在 final-report §3 遗漏 | docs/validation/program/browser-smoke/README.md, final-report.md, gate-matrix.md | P1 测试工程/披露；R18–20 |
| J17 | 最终评审 @084fa83；后续 M07/P2 @018d9d8、main 同步 @3a5e045、审核 HEAD @5232758 | final-report §1/2/7, D45–47 | P1 最新代码补审；R20 |
| J18 | Grok：events hash chain、torn-tail、幂等；projection 原子重建；delivery_id、导出/Apply 保护；SSE 命名事件及 packs 目录 | runtime/events.py,storage/projection.py,delivery/{version,export,build_apply}.py,web/static/app.js | 正面成果保留，相关负例回归，不凭转述宣告新实现全 PASS |

直接源码链接统一格式：https://github.com/hg199074jin/universal-agent-arena/blob/5232758a19406cf03d2e00fe14523053d7b464b0/scripts/arena/...
例如 [Deep](https://github.com/hg199074jin/universal-agent-arena/blob/5232758a19406cf03d2e00fe14523053d7b464b0/scripts/arena/review/deep.py#L117-L145)、[Web 指标](https://github.com/hg199074jin/universal-agent-arena/blob/5232758a19406cf03d2e00fe14523053d7b464b0/scripts/arena/web/app.py#L956-L1036)、[V1 跳过](https://github.com/hg199074jin/universal-agent-arena/blob/5232758a19406cf03d2e00fe14523053d7b464b0/tests/e2e/test_phase_d_acceptance.py#L79-L81)。

## 三个设计决议（发出总 Goal 即采用本口径）

ADR-R01：支持 CLI/Skill Run 经明确本地授权进入 Web。保留白名单、实例隔离、盲审和写权限，不直接删除 403。Grok 建议先保持拒绝；本方案选择补授权机制，符合 R16“其他授权 run”，不是普遍放开文件访问。
ADR-R02：保留受控 Pack 导入，而非彻底移除。安全未通过前硬禁用；当前 JSON 文件映射不是 ZIP，不增加无关解压器。
ADR-R03：Document 复核、execute、export 及下载允许 Web；Build 真实目标仓库审批/应用 CLI-only，Web 可只读计划/预览/结果；后端强制限制，不仅隐藏按钮。原 /freeze CLI-only 保留（如另有安全冻结规范，不无故扩权）。

## 对交付矩阵的统一裁定

1 跨模块集成 PARTIAL（真实评审/指标接线不足）；2 全量自动化报告暂认可待复跑；3 P2 修复待最新差异复审；4 Web PARTIAL；5 基础性能证据认可不等同生产负载；6 安全负例已有，补新增接口；7 数据恢复有基础，需生产权威验证；8 CLI/Skill/Web 完整端到端不认可；9 Mac fake 进程/协议通过≠真实模型/DOM/Office 全通过，Windows V3 外部阻断；10 三臂框架与质量映射内部缺失；11 最新代码终审未覆盖；12 文档存在，clean install 实测与可复现工程不足待验证。

Grok 总体 PARTIAL 建议不能覆盖 J01–J08 已证实的内部缺口。不要推断作者蓄意造假；以实际行为与声明差异为准。P0 固定评分立即使路径 fail-closed，避免用户误用。现有历史结果保留并标 legacy/unverified，不能批量重写事实。
