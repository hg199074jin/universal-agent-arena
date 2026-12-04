# 05 R3 黄金集、指标与三臂评测

## R10 持久质量映射
相关 benchmark/{golden,track,metrics,backup}.py, evidence/groups.py, web/app.py, scripts/arena.py。
保留 Grok 认可的 golden 两步审批、版本、split、tombstone；真实人工身份需明确限制：TTY/会话仅操作渠道，不是抵御同账号 Agent 自动代签的强隔离。AI 建议默认 pending，用户明确核对确认后才能纳入真值。
- Oracle 固定 case_id/case_version/oracle_version/point_id，包含证据、粒度、允许拆分汇总、反例、FP 单位。不要用 case_id 代替 point_id。按 project/family/time 防泄漏；holdout 不给 Worker/裁判。可用合成预设真值做测试，不声称人工业务验收。
- Mapping 关联 track/version, trial, run, attempt, candidate, case/version, oracle/version, point_id 或 false_claim_id, claim_group_ids, match_type, status, refs, reason, reviewer/channel, rule_hash, mapping_version。一个真值可由多 claim 支持，一 claim 可匹配多个点；不确定 pending，拒绝不能简单挂任意 oracle 点。冻结规则后再评分。
- 持久追加 MAPPING_PROPOSED/CONFIRMED/REJECTED/SUPERSEDED（名称建议，预审对齐现有 event schema），绑定真值与实际冻结结果 hash；重复确认幂等，旧记录留存。删除/撤回/版本变化按 active projection 过滤，历史试验按冻结口径标 stale/removed，不能覆写真值。
- CLI/Web 提供待核对表：主张、原始资料/锚点、建议映射、原因、确认/拒绝/未决；人工确认操作与证据留痕。不能要求用户自己从头整理黄金集。
- 增加可执行合成映射 E2E，固定 point_id、多对多/错误主张/跨 case 同名/全部漏报/未完成/删除反例。R-T31–33。

## R11 真实数据聚合与口径
已见 web/app.py 956–1036 只有 status、无 candidate、mappings、track_events；metrics.py 62–95、188–232 存在 TP/FN 与混合趋势问题。必须重用统一 Core 聚合供 CLI/Web/export，不分别手工填输入。
建议 benchmark/aggregation.py（实际路径可调整）：
- 从权威 catalog + run/attempt events + 冻结 verdict/eligibility + usage + track/trial + golden/mappings 构建 canonical fact rows。Production 和 Controlled 互斥，不能同一 trial 同时充两 cohort；区分 run/attempt/trial 计数粒度，AWAITING_JUDGE 不算业务完整；失败/缺席/取消/timeout/crashed/missing 不被剔除，unknown 不算 completed。忽略 tombstone 或按冻结审计版本明确说明。
- 每事实记录关联 agent/profile/config_fingerprint/observed model/effort/CLI version、task_family、race_type、strategy/rule/pack/oracle/track version、实际运行及质量覆盖。保护盲态映射，只有已允许的历史身份可进操作者投影；不显示私密路径。
- 指标按每次完成评测及明确 cohort 粒度算，TP=已确认有效匹配∩该 oracle 点集合；FN=oracle−TP（完整评测才有 FN）；FP=事先冻结的错误主张单位去重，不将不同错误挤成一个点。未确认、不适用、部分映射单列；无真值 N/A；有真值未完成 pending；完整评测全部漏报 recall 0；空 oracle 按明确分母规则；TP 不得超出真值集合。跨 case/version/trial 使用复合标识，不把重复试验去重成一次。微平均/宏平均明确选择并显示分母。
- Evidence support：受支持主张/已核验主张，展示核验覆盖/全部主张；人工采纳≠导出。独有贡献按同场有效 point/ClaimGroup 去重，展示总数与分母；未决不算正确。胜率只正式可排名、同题同规则；平局、partial quorum、Review/Team/Direct 排除或分列，Hybrid 按同题子组。
- 趋势真实分桶：config_fingerprint+family+race_type+rule_version+track_version+week。缺少维度不可混排；时间格式错误明确拒绝/unknown。排行榜门控按可评价独立样本，不是启动次数；30 attempts 不能掩盖只有 1 个有效点。样本量、覆盖率、失败率、分母、成本未知比例同显；相同分数并列或冻结次序。无跨领域统一 ELO。成本未知不得记 0；Pareto 只可比且有实际/估计标签的数据；小样本不声称显著，模型和 CLI 同变只能评价组合。
- Web history/metrics、CLI history、export_report 使用统一聚合及 schema 版本；必须真正传 mappings, attempts, track_events 等。推荐只根据可比较场景/样本，冷启动无推荐。脱敏报告不泄露原身份/路径，保留 per-report 别名。
RED：Oracle={A}, confirmed A+B→B 不计TP；完整评测0命中→recall0；尚未核对→pending；两个 trial 同点不能合并；不同 race type 同周分桶；30启动1已评→不排名；实际持久事件→Web/CLI/export 相同指标；tombstone 后不计入。R-T34–37。

## R12 三臂对照
定位 tests/e2e/test_phase_d_acceptance.py 39–81 无条件 skip 与到达态对比。原 V1 baseline 建议 2a441d3，但它含阶段文档，先核实其确为旧核心代码且可执行，记录实际完整 SHA；若不适用从已冻结历史选择真实 V1，说明原因并独立确认，不能挑性能较弱基线。
- 建议 benchmark/{harness,baselines,comparison}.py + scripts/arena.py benchmark CLI 或现有 tracks 扩展，固定 plan/spec。Arm A 单 Agent Direct、Arm B 真实 V1 旧 CLI（独立 worktree，保持源码不变）、Arm C V3 完整产品。统一输入快照、task hash、oracle/rubric、预算及权限，记录实际不同调用资源；不强称成本相同。
- V1 runner adapter 按真实旧 CLI 输出读取，保留原 artifact/hash，版本化转换 normalized result，不把 V3 runner 伪称 V1。禁止为赢对照修改 V1 结果。
- synthetic harness 首先用真实三臂程序路径+测试专用 fake worker/judge，验证从创建到裁决、交付、映射、评分、保存完整输出。fake 不能证明真实模型优势。真实模型试验另设明确授权及配置。
- 环境探测、worktree SHA/依赖/CLI/预算缺失给结构化 BLOCKED；移除无条件 skip，已有条件满足后不改源码即可运行。单独测试 missing env 和三臂成功路径。试验失败也写 attempt/trial 终态，不删失败样本。
- 同一 frozen oracle，人工/合成 matcher 计算 TP/FP/FN、重大误报漏报、独有贡献、证据支持/覆盖、人审时间、耗时、用量/费用/unknown；按重复试验（建议≥3，预算内）配对差异与不确定性；报告实际结果，V3 退化也保留。不把到达 AWAITING_JUDGE 当质量终态。R-T38–40。
