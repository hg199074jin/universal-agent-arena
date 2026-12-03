# Universal Agent Arena V1.5—V3.0 全周期开发交接包

2026-12-03 · 总 Goal v1.0 · 设计基线 aae0176969b91b9778ddb328f7f714abd4064587
Phase A 详细交接包基准 a865995ed3fc76ba6d91a9daacdfcc895c55d687。

用户批准的执行方式变更：在长期开机的本地 Mac 上，使用一次 Goal 连续实现全部五阶段，最终集中审阅。**不改变产品设计、验收标准、权限及数据安全。** 不保证客户端会话永不终止；用 Git 与本地进度档案支持恢复。Windows 真机验收须真实环境，不能因为 Mac 常开而声称 Windows 通过。

## 权威文档和入口

- [冻结设计 V1.1](../../superpowers/specs/2026-12-03-universal-agent-arena-v2-v3-product-architecture.md)
- [一审 R01–R12](../../reviews/2026-12-03-v2-v3-architecture-review-resolution.md)、[二审 R13–R16](../../reviews/2026-12-03-phase-a-preflight-addendum.md)
- [Phase A 完整交接包](../phase-a/README.md)：保留原 01–10 的需求、契约、验收与 23 项任务。
- [总 Goal](GOAL.md)：本次唯一执行入口。
- [全周期管理](01-program-control.md)：门禁、续跑、权限、问题分级、Windows 阻断。
- [B-a/V2.0a](02-phase-b-a.md)、[B-b/V2.0b](03-phase-b-b.md)、[C/V2.5](04-phase-c.md)、[D/V3.0](05-phase-d.md)：后续阶段任务、设计、契约、验收。
- [最终集成与交付](06-final-integration.md)：全链路验收、集中修复、质量对照及发布。

解释规则：冻结正文/二审决定技术与安全要求；本总 Goal 仅覆盖旧 Phase A GOAL.md、README、实施管理文档中的「A 完成即停止、每阶段等用户批准」这一调度边界。每阶段范围内不得提前实现依赖它的未来模块；阶段通过后允许继续下一阶段。若实际证据要求改变核心 ADR，须单独获批。不得引用总 Goal 放宽原门禁。后续阶段文档为执行细化，不是已实现接口；预审冻结 schema/测试及兼容策略。Phase A 的旧 GOAL.md 不是第二个需执行的任务。

| 顺序 | 版本 | 核心价值 | 内部门禁 |
|---|---|---|---|
| 1 | V1.5 | 三页工作台及可靠底座 | Gate A |
| 2 | V2.0a | Review、轻量证据、只读裁判、基础交付 | Gate B-a |
| 3 | V2.0b | Deep、裁判团、复杂证据、人工复核及审批交付 | Gate B-b |
| 4 | V2.5 | 六策略、任务包、预算与能力管理 | Gate C |
| 5 | V3.0 | 黄金集、Track、画像与推荐 | Gate D |
| 6 | 最终整合 | 全链路回归、P2 集中修复、真实产品有效性 | Gate F（新增总验收，不替代前五门禁） |

不建设收费、账户、订阅、商业计费、云端基础设施。真实运行用量和费用可观测性属于既定功能，不等于商业计费。
