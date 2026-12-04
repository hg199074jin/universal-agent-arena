# 09 R20 最终终审与发布交接

## 真实证据
原终审 @084fa83 后 M07/P2 与 main 同步均修改运行代码。新终审以最终实际冻结 SHA 为准，独立 review 全部 R 改动及此前未覆盖增量、跨模块调用链，必要时追查旧代码，不用重审无关 119 提交。对事件源/HTTP/安全/Apply/指标作专项负例。独立 reviewer 新上下文读源码、测试、业务结果和原始证据；主开发自评不替代独立审阅。若可用不同家族模型则实际记录，不夸大。每轮结论含 HEAD、命令、fixture hash、发现优先级、修复 commit、复验结果；最后一个代码改动后再冻 SHA 并补审/回归。

## 文档同步
更新原 docs/validation/program/{final-report,gate-matrix,decisions,release,backlog,progress,evidence-index,traceability,api-contract,state-machines}.md、task-ledger.json、README、docs/usage.md、skills/universal-agent-arena/SKILL.md，另 phase-r/ 全部证据。历史门禁保留，不改当时事实；新决议引用 ADR-R01–03，明确授权执行时间/范围。修正 R16 解释、CLI-only 前后端一致、Mac fake vs 真模型/DOM/Office、V1 skip、M07 真实聚合、Tier2 可选。报告不使用“631 全过”，原 Ran 631 skipped2 仅 629 未报告失败/错误；新实际结果按 runner 原文。原 final-report §3 单列 BA-T06、BA-T12、BB-T15、Office、DOM、V1、人工、费用、Windows，补无源码修改即可执行的真实命令；未知费用不是必须造 actual。

## 最终状态
- IMPLEMENTED ≠ PASS；PASS_AUTOMATED ≠ PASS_REAL_ENV。
- INCOMPLETE_INTERNAL：功能、接线、测试工程缺失；不是外部阻断。
- BLOCKED_EXTERNAL：实现和可执行验收工程完成，仅缺真实环境/授权/人工真值；具体证据。
- NOT_IMPLEMENTED_OPTIONAL：Tier2、实验代码 Fusion、原可选扩展，未验证不声称支持；高风险 fail-closed。
- Gate R CODE PASS：R01–20 全部必要实现/测试、R-T01–50 内部项、原受影响门禁回归、最新独立 review 0 P0/P1。若缺真实项 Gate F PARTIAL — EXTERNAL ACCEPTANCE PENDING。
- Gate F FULL PASS：原 Gate A/B-a/B-b/C/D/F 必选真实项实际验证，不因 Phase R 降标准。证据不够不宣布正式 V3 全面交付。

## 交付
1. 联合审核台账及 R01–20 关闭证据（未复现/已修也提供实际证据）。
2. 最新源码、commit、RED/GREEN、自动化全量、独立终审与问题分级。
3. 真实评审/三臂合成及实际业务对照（按实际授权），人工待核对清单。
4. 七页 DOM、Office、HTTP、真实模型及平台矩阵；每项实测或明确 BLOCKED。
5. install/upgrade/rollback 可执行指南（干净环境和临时 HOME 模拟区分），保留权威数据，旧版独立目录不误写新 schema。
6. 合并建议及外部补验收步骤；不自动合并 main、PR、deploy、force push 或商业化。

## 最终报告表
| Task | code | automated | real env | SHA | evidence | reviewer | blocker |
|---|---|---|---|---|---|---|---|
| Rxx | TODO | NOT_RUN | NOT_RUN | — | — | — | — |

每个失败/skip/未决具体列出；可选项单列。最终总结当前支持范围、P0/P1/P2、用户只需做的必要事项。Mac 长期开机不代表会话永续；从台账恢复。所有可安全完成任务结束后停止，不继续下一个产品版本。
