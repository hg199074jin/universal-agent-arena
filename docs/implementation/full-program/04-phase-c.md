# 04 Phase C / V2.5 智能任务与专业工作流

## 目标

在 B-a/B-b 质量链路已验证后实现完整六策略、动态升级、专业 Task Pack、预算/用量管理及 Agent 能力矩阵。不是新的 Runner、Magpie 网关、商业计费、可视化 DAG 大编辑器或长期评测。对应 M01/M06/M09/M08；按 §11–12/15 Gate C。

| ID | 任务（建议模块） | 验收 |
|---|---|---|
| C01 | strategy/{planner,dag,gate}；统一 plan，Direct/Review/Race/Debate/Team/Hybrid | C-T01–04 |
| C02 | runtime/usage、strategy/budget；能力探测、可控预算、动态升级 | C-T05–07 |
| C03 | task-packs/、strategy/taskpacks；schema、版本、导入、安全、首批六包 | C-T08–10 |
| C04 | Web 模板/Agent 管理、任务策略/成本、Skill/CLI入口 | C-T11/12 |

## 契约与实现

TaskSpec/ExecutionPlan={version,task_hash,input_hash,workspace_type,race_type,review_depth,strategy,nodes:[{node_id,role,task_ref,dependencies,agent_ref,acceptance_ref,budget}],risk,permissions,limits,selection_reason,policy_hash}。三个 V1 维度保持正交，Quick 仍是双选手预设，Deep 是评审深度，不替换策略字段。DAG 检查无环、依赖完成、可用能力、资源并发及子任务边界；Team 不同子任务不排名，Hybrid 只在同基准子赛马比较。Direct 只单执行与确定性验证；Review 1+1；Race 独立；Debate 复用 Deep；Team 分工集成；Hybrid 组合。所有策略用同一 Core、事件、冻结与资格门禁；不同策略的状态合法跳转须测试。

策略建议先规则+有限模型辅助，用户可覆盖；高风险/重要分歧/覆盖不足/确定性失败/不可验收触发升级，已有授权范围内才自动追加调用，越界确认。冻结计划与升级原因、预算、模型组合差异，替补不冒充等条件；失败传播/停止/无权限阻断。调用上限、token、时长、并发、费用来源/可控性分别记录；unknown 不等于0；订阅用量不是实际按次收费。无新网关或收费基础设施。

Task Pack：pack.yaml/manifest（id/version/min_core_version/workspace_type/roles/input-output schemas/rubric/evidence rules/assertions/permissions/acceptance refs/license/hash），task-template、worker-instructions、golden-cases 预留、output-templates。冻结包 hash；编辑新版本、不修改历史；外部 pack 默认无任意脚本/Shell/network，明确白名单+来源验证+授权。初始六包：企业资料问题识别、审计报告复核、合同风险、财务数据勾稽、代码需求实现、代码架构/安全评审；每包至少合成典型/反例 fixture、rubric与证据规则、输出模板，不硬编码未经核实法规或真实企业资料。不耦合外部审计仓库内部。Oracle 保留独立，不随提示词发给 Worker；严格隐藏仅 Tier2。

拟 API：GET /agents（capability/配置/观测及限制，私有敏感字段不透传）、GET/POST /packs（安全导入、版本）、POST /plans（预览冻结计划）、POST /runs 支持 plan_hash、POST /runs/{id}/escalate（版本/预算/授权）；错误遵循 A。Web 任务模板、Agent 管理、策略预览、可观测费用；不虚构计量。CLI/Skill/网页同一 plan 解析。实际 schema、命令、测试在预审冻结。

## 验收

| ID | Given/When/Then |
|---|---|
| C-T01 | 同一任务 CLI/Skill/Web→相同冻结 execution plan/policy hash（除明确动态元数据） |
| C-T02 | Direct/Review/Race/Debate→合法状态/角色/排名边界，缺必要复核不伪造 |
| C-T03 | Team/Hybrid 不同任务、循环 DAG、失败依赖→拒绝非法计划；仅同题子任务比较 |
| C-T04 | 依赖满足/不满足→正确调度、集成验收、失败传播，无第二 Runner |
| C-T05 | 重大分歧/证据不足→按授权升级、记录原因，超预算拒绝；已冻结候选不覆盖 |
| C-T06 | provider 失败/替补/不同模型/unknown usage→显式变化与降级，不静默 fallback |
| C-T07 | token/金额/时长/并发实际与估计→真实可控上限生效，未知口径告警，无虚构收费 |
| C-T08 | 任务包非法版本/rubric/权限/恶意脚本→拒绝或禁执行，hash 冻结 |
| C-T09 | 包升级→历史版本不变、可选择旧包、未知兼容版本明确阻断 |
| C-T10 | 六首批任务包合成典型+负例→规则/模板实际可执行、领域限制真实 |
| C-T11 | Agent/模板/策略 UI 与 CLI→功能闭环，配置不泄密、成本未知可见 |
| C-T12 | 六策略真实或合成独立验收，并至少实际业务类合成任务对比固定四选手；完整 A/B 回归，无 P0/P1 |

测试 fixture 版本与预审验收口径冻结；成本降低不能代替质量。真实模型/权限不足如实阻断对应声明。docs/validation/phase-c/；Gate C 通过后自动进入 D。
