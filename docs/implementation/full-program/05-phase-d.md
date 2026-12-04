# 05 Phase D / V3.0 个人 Agent 评测实验室

## 目标

在生产执行与质量链路稳定后，把人工复核、黄金集、Track、重复试验、能力画像与推荐连成长期资产。对应 M07/M10；不做全网排行榜、训练模型、收费、共享私有数据。保留 Production Race 与 Controlled Benchmark 区别。以人工冻结真值和实际证据为准，不用 AI 自评替代。

| ID | 任务（建议路径） | 验收 |
|---|---|---|
| D01 | benchmark/{golden,oracle,feedback}；人工回流、脱敏、版本/分割 | D-T01–03 |
| D02 | benchmark/{track,trials,regression}；冻结基准、配对试验、回归门禁 | D-T04/05 |
| D03 | benchmark/metrics、storage/projector；可追溯指标及失败/未知 | D-T06–09 |
| D04 | Web 历史战绩、趋势、Pareto、场景画像/推荐 | D-T10/11 |
| D05 | 报告、备份/删除重建、对照评测 | D-T12/13 |

## 数据、算法与接口

OraclePoint={point_id,case_version,claim,granularity,required_evidence,acceptable_variants,split_merge_rules,counterexamples,partial_credit_policy}；GoldenCase={case_id,version,input_hash,oracle_version,labels,provenance,split,permissions,redaction_status}；Track={track_id,version,case_refs,rubric_hash,acceptance_hash,trial_policy,limits}；Trial={trial_id,track_version,case_id,config_fingerprint,run_id,seed,observed_model,environment,status}。权威 catalog 追加配置/版本、tombstone、人工标签；Run 事件关联评测；SQLite 派生聚合不作真源。用户明确选择脱敏和确认 oracle 才进入黄金集，人工改判不等于真值；AI 自评/未决不能自动纳入。按项目/任务族/时间防 dev/holdout 泄漏，严格隐藏仅实际 Tier2。旧 V1 run 缺失字段 unknown，不混成新统计。

先建设四类（审计、合同、代码、文档）各建议5–10经人工确认的典型+反例，实测数量不足如实标不足，不造题/造真值。重复 trials 建议3次以上（按用户预算），冻结 case/规则/seed/环境/配置，配对比较；缺失失败试验不得剔除；模型与 CLI 同时变仅能评价组合，不声称单因素因果。Oracle Point 多对多映射人工确认，跨 trial 不依赖自由 claim_id；报告严格匹配及待裁定数。

指标：
- precision=TP/(TP+FP)，recall=TP/(TP+FN)，按人工冻结 point 去重；FP 计数单位事前冻结，歧义未决单列；无完整真值/分母0显示 N/A。
- 独有有效贡献=单候选独有已验证 point（生产用本场确认 ClaimGroup）/本场验证通过去重总数；绝对数和分母同时展示，跨 trial 用 point_id。
- evidence support=支持主张/已核验主张；未核验/全部主张同时展示；独立验收率、超时/失败/缺席/取消按全部适用尝试。
- 胜率仅同类型同规则正式可排名比赛；平局、PARTIAL_QUORUM、不排名单列，不将 Review/Team 计入。
- 人工改判、采纳、复核耗时、重大误报/漏报；自动导出不等于采纳。
- observed/configured/requested、CLI版本、provider/effort、权限、pack/rubric/oracle version、实际/估计/unknown用量；样本数、覆盖率、均值/方差/配对差异/适用置信区间；低样本不宣称显著；未知成本不按0。
- 不做跨领域统一 ELO；按任务类型及实际组合画像，冷启动/样本不足不推荐所谓最优。趋势告警必须标不确定性，不能因小样本宣称模型降智。

拟 API：POST/GET /golden-cases（授权、版本）、/tracks、POST /tracks/{id}/trials（冻结规则/预算）、GET /history/metrics、/recommendations、/reports、用户确认删除/备份；幂等、权限、错误与版本沿用 A。Web 七页最终完整：任务、评审、证据、交付、Agent、历史、模板；Track/黄金集在模板/历史内，避免无必要增加导航。导出脱敏指标、证据来源及口径。恢复删除遵循 tombstone，不恢复已删除私有对象；关联黄金集明确授权处理。

## 验收

| ID | Given/When/Then |
|---|---|
| D-T01 | 人工修订/补充/驳回→追加 decision，原冻结 AI 评分不变 |
| D-T02 | 未授权/未脱敏/AI自评/未决→拒绝进入黄金集；人工确认 oracle 版本留痕 |
| D-T03 | 高度相关 dev/holdout/跨项目资料→防泄漏分割；Tier1不宣称严格隐藏 |
| D-T04 | 同 Track 多 trials→冻结规则、独立尝试、实际模型/环境/seed/失败完整 |
| D-T05 | 版本回归/失败样本→不改 oracle/删样本，配对差异与门禁如实 |
| D-T06 | 一对多拆分/汇总→Oracle Point 去重正确，歧义单列；不跨试验用随机 claim_id |
| D-T07 | 空分母、无真值、低样本→N/A/insufficient_sample，拒绝虚假显著性 |
| D-T08 | 未知模型/费用、平局、缺席、非排名策略→按正确分母分类，无0元/胜率幻觉 |
| D-T09 | 指标公式与 SQL/计算可独立复算；人工采纳非自动导出 |
| D-T10 | 历史画像/趋势/Pareto→样本量、版本、质量/成本/耗时和未知覆盖可见 |
| D-T11 | 冷启动/混合变量/样本不足→推荐有边界，不宣称最佳或单模型因果 |
| D-T12 | 删除/备份/重建→tombstone 生效，关联明确，权威 hash 不变，索引语义一致 |
| D-T13 | 单 Agent、V1、V3 固定用例配对对照，实际质量/耗时/费用/人工复核结果，完整回归无 P0/P1 |

先冻结验收口径再跑；没有用户/专家确认 oracle 时使用已验证合成夹具并标业务真值不足，不伪造实证优势。docs/validation/phase-d/；Gate D 后自动进入最终整合 F。
