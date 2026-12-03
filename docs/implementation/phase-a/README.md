# Phase A / V1.5 开发交接包（执行入口）

版本 1.0 · 2026-12-03 · 设计基准 aae0176969b91b9778ddb328f7f714abd4064587

本目录把已经二审放行的产品设计转换为一次 Goal 可执行的工程任务书。仅 Phase A；不重新设计 V2—V3，不提前实现 B-a/B-b/C/D。所有新增接口为拟实施契约，尚未实现；已有命令单独标注。技术阈值若无实测基础则在预审中冻结，不能事后调低。当前仓库历史记录称 119 项测试通过，须本机重跑。

## 阅读顺序和权威性

1. [正式冻结规范 V1.1](../../superpowers/specs/2026-12-03-universal-agent-arena-v2-v3-product-architecture.md)
2. [一审 R01–R12](../../reviews/2026-12-03-v2-v3-architecture-review-resolution.md)
3. [二审 R13–R16](../../reviews/2026-12-03-phase-a-preflight-addendum.md)
4. 本目录 01–10；最后执行 [Goal 指令](GOAL.md)。

若执行细节与冻结规范/二审冲突，冻结规范及二审优先；二审对旧文字明确修正的条款优先。任务包是实现细化，不授权改变 ADR；发现确凿冲突记录最小差异、升级裁定。不要重复做整份产品设计。不要把文档中的未实现命令当作现有功能。

| 文档 | 作用 |
|---|---|
| [01 任务说明](01-task-brief.md) | 背景、范围、优先级、完成定义、交付 |
| [02 验收标准](02-acceptance.md) | 可勾选测试 ID、Given/When/Then、Gate |
| [03 技术设计](03-implementation-design.md) | 模块地图、调用链、伪代码、ADR |
| [04 环境与运行](04-environment.md) | 双平台命令、配置、构建 |
| [05 代码与仓库约定](05-engineering-conventions.md) | 规范、提交、依赖 |
| [06 接口与数据契约](06-contracts.md) | API、事件、配置、索引、安全 |
| [07 测试与自测](07-testing.md) | 自动化、人工、CI、证据 |
| [08 评审与沟通](08-review-and-communication.md) | 自主执行、升级、独立复核 |
| [09 里程碑与任务拆解](09-milestones.md) | A01–A06、PR、依赖、交付 |
| [10 参考实现、安全与发布](10-reference-safety-release.md) | 现有源码、FAQ、术语、回滚 |
| [GOAL](GOAL.md) | 一次性执行指令 |

## 一次 Goal 的执行约定

在独立分支及 clean worktree 内，先基线→独立预审→最小 PoC→正式开发→自测/独立复核→Gate A→交付。每通过一个内部门禁自动继续，无需逐项等待用户。只有架构偏离、额外权限/依赖授权、真实数据传输、不可恢复风险或无法完成必需验收才升级；独立工作可继续，不假造结果。Phase A 完成即停止；无用户确认不得 merge main、部署、覆盖资料或改全局设置。用户本次交接意图为提高一次性效率；文档交付本身不表示已运行 ZCode。

所有阶段状态与证据写入开发分支 docs/validation/phase-a/；不把真实 run、凭据、私有路径上传。使用合成 fixture 与可公开的脱敏报告。可恢复的进度见 08/09。正式 Gate A 不得把计划、mock 或代码存在当作实机通过。
