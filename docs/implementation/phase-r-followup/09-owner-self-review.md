# 09 技术负责人自审与实施口径修订（必须先读）

本次自审锚点 7895c1e3f500b2bcabfb145370240b0525838de5，运行代码仍是 5b570b7/b70b215 审核版本。用户指出反复评审失败不仅是实现问题，也是任务书设计责任。本文件与 10–12 是原五工作包的细化、消歧和参考执行步骤，不增加产品功能、不新增第六个工作包、不代替原50+28验收。它们不是已运行的代码或测试结果。

## A. 设计方责任与整改
| 交接缺点 | 修订 |
|---|---|
| 只要求“真实闭环”，没有指定实际生产者、存储、消费者 | 10 列每个关键对象唯一生产入口、读取方式、绑定及最小字段 |
| 事件已有内部锁，笼统要求外层再锁可能自死锁 | 10 明确拆 append_locked 与 public append，单次锁事务；禁止嵌套公共 replay/append |
| 角色数、11/12预算、工具续轮混淆 | 10 固定默认计划及独立计数器，程序 Rule 不调用模型，角色按风险选，不强制所有AI角色 |
| baseline 样例只有 hash，可能缺输入解析与核算 | 10/12 给实际输入、计算过程、证据引用和禁止读取候选的契约 |
| 修正记录、新候选、最终报告未明确同一版本 | 10 定义 ClaimSnapshot 和 Revision/Decision/Delivery 的单一引用链 |
| 指标公式明确但 evaluation 主键/完成条件未锁定 | 11 定义 trial/arm/candidate/attempt/版本复合键，错误主张与错误匹配分开 |
| UI 写“完整三栏”，缺具体操作/请求状态和 API 形状 | 11 定义最小请求/返回契约、各页面按钮和失败路径 |
| 前一版先做整个工作包才进行产品验收 | 12 改成可独立运行的竖切片：真实入口、产物、消费、测试同时落地；每个切片先写明确验收 |
| 大量历史文档相互覆盖、层级歧义 | 本页明确优先关系；冲突登记而不是任选低标准 |

## B. 文档优先关系
1. 用户明确授权、项目安全边界及已冻结 V1.1/R01–16。
2. 原 Phase R 的 ADR-R01–03、50项验收；本次 09–12 对具体实施消歧（不降低原标准）。对同一具体实现，本包 09–12 优先于 03–08 中“建议/可调整”的字段与步骤。
3. 本包 01–08、28项验收以及历史阶段契约；历史源码/测试为当前事实，不自动替代规范。历史报告不是需求。
4. 如发现真实不可兼容的约束，写一份最小 ADR，说明现有证据、两个方案、风险和保留的验收，不得自行删功能或加权限。安全、预算、真实费用、新外传授权冲突不能自行扩大；独立任务继续。
下文接口名称是**本轮确定的目标契约**，不是声称当前仓库已有这些函数。优先直接改已有文件；命名可兼容旧调用，但不得改变语义、可验证结果和门禁。替代实现须有逐项等价映射和测试；不新增第二 Runner/第二事件权威/第二指标口径。代码片段是参考逻辑，不是经过运行的补丁。

## C. 自审新增的具体源码证据（归入原发现，不扩大范围）
均可从 7895c1e 的实际源码复核。
- F-R14/F-R05a：runtime/events.py append(317–390) 在内部 with locks.StreamWriteLock(stream)，replay 也使用 ReadBoundary。不能外层获取同一 OS 锁再调用 public append/replay。应提取无锁内部读/校验/append helper，只在单事务入口持一次伴生锁；所有写者共享它。lifecycle.transition_run(57–73) 先 canonical_state 后 append，须同事务检查状态。锁不能跨模型网络或子进程等待。
- F-R04/F-R12：delivery/synthesis.py _candidate_claims(32–46) 只 glob worker result 查 claim_id；build_delivery(60–105) 主要渲染 decision.reason/ID，而不是实际 statement、证据、金额和建议；winner/fusion 主要标签不同。修改不能止于在 UI 增加 execute 按钮。先统一合法候选 ID、修订版本、裁决和实际报告内容，再导出。
- F-R06/F-R08：benchmark/mappings.py _mapping_id(64–77) 只有 track_ref/trial/point_id/false_claim_id；propose_mapping(80–125) payload 有 run/attempt/candidate 却未入 ID。同 trial 两个候选命中同一 point，可能冲突或覆盖；必须 RED 证明两者均保留。旧 mapping 缺完整关联不得猜测，标 LEGACY_UNVERIFIED，保留原事件。
- F-R03：http_api.py 47–74 provider 未识别时默认为 openai；104–149 OpenAI 将 messages 再 JSON 字符串包装，Anthropic 仍 Bearer；max_output_bytes 读取正好上限而非 max+1；urlopen 后才 audit。真实协议、本地 server、intent 先于发出均需实改。
- F-R02：baseline.py 40–92 同一 run 候选 hash 不同直接拒绝，说明 baseline 与候选仍绑定；移出 baseline 的候选 guard，改由 ClaimSnapshot/JudgeReview 负责候选完整性。旧记录不覆写。
- F-R09：comparison.py 52–74 默认 /bin/true、77–122 V1 使用当前 v3_wait，125–182 三臂返回运行态；不得仅改注释/条件 skip。

## D. 开发及审核方式改变
不要再一次性把 16 项交给不同 Agent 写完才集成。按 12 的竖切片顺序，每切片包含生产者和消费者及可运行负例，由独立 reviewer 先读验收再看代码；通过后才开放依赖。审核人员对每个 S 项都必须写出“输入→输出实际值”，只验证函数、代码行、角色名、测试数的 review 不具备放行效力。完成一项报告一项，全部状态统一汇总；无需要逐阶段询问用户。没有真实外部条件的情况下，继续合成工程和独立工作，但不得称真实验收通过。
