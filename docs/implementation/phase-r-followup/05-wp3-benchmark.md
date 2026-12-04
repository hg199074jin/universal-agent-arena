# 05 WP3 · 质量评测、画像和三臂真实比较

覆盖 F-R06–09。相关 scripts/arena/benchmark/{aggregation,mappings,golden,track,metrics,comparison,backup}.py，runner.py、scripts/arena.py、web/app.py、app.js。保留已有 append-only mapping、active projection、oracle 交集、V1 HEAD 检测。修复 O2/O3：原 R11 必选，不属于无关旧问题。

## 1. 每次评测完成状态与正确分母（F-R08，先做）
当前 evaluate() 用全局 confirmed/rejected any 计算 FN；一个已确认点不能代表整个试验完成。
- 定义 Evaluation 单位：cohort+track/version+trial_id+arm+case/version+oracle_version+candidate/attempt_id+rule_hash。实际持久化 evaluation_id、input/result/oracle hash、状态 pending/partial/complete/invalid/superseded、人工或合成确认来源、有效主张集、映射/反例覆盖及完成理由。可以扩展现有 Trial/Event，不造第二状态机。完成事件只在全部需审主张/真值覆盖核对完成（或明确完整无发现）时提交；人工确认与 AI建议分离。
- Oracle 从该 trial 的 frozen version 读取，不从全局当前 golden 点集合算历史试验；删除/撤回按原墓碑政策记录，保留冻结历史证据但排除当前 active 统计或标失效，不能无声混用新旧真值。跨 case 同 point_id 不混；跨 trial 重复保留独立样本。
- 对每个完整 evaluation：TP=confirmed_supported_matches ∩ frozen_oracle；FN=oracle−TP；FP=按冻结错误主张计数单位去重（不是将所有 rejected point 自动算 FP，拒绝映射可能是匹配错误/未决；单独 false_claim_id 及人工裁定）。未完成不报 FN/Recall，已知局部事实可显示 pending/coverage。完整无命中 recall0；无 oracle N/A；oracle 空按原空分母规则。Precision=TP/(TP+FP) 分母0 N/A。unknown/无真值不能误报 no_verdicts 或算0。
- 合成反例：oracle 10点，只人工确认2个，剩余待核对→recall null，不能20%；完整评估无发现→FN10/recall0；A+B(非 oracle) 不能 TP2；两个 trial 各命中 A，应两个评测单位，不全局 set 去重。重复同一 mapping 只计一次。S15。

## 2. Production/Controlled 真正分离（F-R06）
- 从权威 catalog/run/attempt/verdict/usage/track membership/evaluation 生成 canonical fact rows。load_catalog_facts 不能仅信 stale manifest.state；沿用 R01 canonical_state。运行终态≠评测完整。区分每 run、attempt、trial、evaluation 粒度，失败/缺席/超时/取消/崩溃保留分母。
- 每 Run/Trial 绑定实际 cohort、strategy、race_type、task_family、agent config fingerprint、requested/configured/observed、effort、CLI version、pack/rubric/track/oracle version、时长、用量、实际 eligible rank。Controlled trial 只入 track，普通生产只入 production；无法归类 unknown 单列。不可用 cohort 参数只给返回值改标签。
- evaluate(root,cohort,scope) 真正过滤相关事实/评测；scoped Web 只读授权数据。两 cohort 的合成样本设计为明显不同 TP/FP/FN/状态，验证 Web/CLI 输出不同且不重叠。按每 trial 计算再明确 micro/macro 聚合口径，展示分子分母及覆盖。S16。

## 3. 真实画像、趋势、报告统一（F-R07）
- 将 aggregation.py 的实际事实接入现有 metrics.py agent_profiles/private_leaderboard/trend 或用等价统一函数；不要保留只有测试调用的趋势。必须输出真实 agent/config 组合、成功/失败率、实际可评样本、质量指标及覆盖、独有贡献、正式胜率、耗时/成本及未知比例；rank 仅在可比较同题同规则正式排名中计算，Direct/Review/Team 无排名、Hybrid 只在同子组。
- 趋势至少按 config fingerprint+family+race_type+rule_version+track_version+week 真正分桶，缺维度不可混排。没有足够样本/真值/实际成本时显示 N/A/不排名/无推荐；不能把启动次数当评价样本，也不虚构统一 ELO。30启动1有效不足排名；未知成本非0；实际/估算标签清楚；tie 规则固定。
- 修改 backup.export_report 及所有真实 CLI/Web/export 路径（当前 backup.py 43–89 仍旧 MetricsInput/snapshot）。单一聚合入口与 metric_definition_version；脱敏导出仅处理展示字段，不能改变计算口径；版本升级记录兼容，不悄悄覆写历史报告。
- UI 真实显示数据、分母、来源及筛选；至少可点击/展开样本溯源，不只是整块 JSON。使用实际落盘 run/track/evaluation/usage 夹具，比较 CLI JSON、Web JSON、脱敏报告指标（允许 alias 字段差异）；断言实际 profile/trend/leaderboard 数值与样本一致，不仅 key 存在。S17。

## 4. 真实三臂 Harness（F-R09）
当前 comparison.py _run_arm 默认 /bin/true 返回 state；_run_v1_arm 仅 start 然后 v3_wait，run_three_arms 无 oracle 或评分输入，未形成质量比较。
- 固定 ComparisonSpec（task/input snapshot hash、case/oracle/rubric、实际 arm configs、允许预算/权限、repeats、V1 full SHA、工具版本）。V1 基准 2a441d38d054b4cfac9c5445514cae7ab7e48e9b（先核实历史 CLI 可执行），必须完整 HEAD 匹配、源码 clean、worktree 独立；若确有不适用，记录理由与独立预审选择真实历史基准，不能弱化 V1。
- 每 arm 独立工作 root，输入 bytes/hash 同一冻结资料、task 同一；不共用 V3 events/catalog，避免 V3 runner 接管 V1。Arm A 单 Agent Direct，Arm B V1 原生 CLI start/status/wait/freeze/reveal（按 V1 实际 help/原协议），Arm C V3 完整策略。V1 原生 CLI 自己等待/读取，不能 v3_wait；保留 raw artifacts/hash，版本化 normalizer 读取 V1 业务结果，禁止修改 V1 baseline。实际 config 同可比条件，记录资源差异，不说必然等成本。
- synthetic mode 只能显式注入能够产生真实有效 result.json 的测试 Worker/Judge，不能默认 /bin/true 冒充有效业务。三个 arm 必须进入真实必要评审/冻结/交付业务终态（V1 原协议可使用原匿名 host judge 流程，合成 judge 显式标 test-only）；不能只等待 AWAITING_JUDGE。实际模型模式需授权并显式真实配置。
- 将每 arm 输出正规化主张/refs/裁决/交付，评分者（独立合成预设 oracle 或真人）按同一 frozen Oracle 生成 evaluation，写回实际 comparison/trial/metrics；报告 arm/run/result IDs、TP/FP/FN、precision/recall、重大误报漏报、独有贡献、支持率/覆盖、失败、人工复核时长、耗时及实际/unknown usage/cost。重复 trial 不覆盖，真实结果 V3 退化也报告。
- 环境缺失条件检测为 BLOCKED_EXTERNAL，命令直接可复现。V1 worktree 可由已授权本地 Git 历史安全创建 detached worktree（不修改基准、保护用户目录），无需用户提供路径时先自行搭建；若实际 git/权限/依赖不可用，记录具体错误。没有 V1 实际环境时也需用契约 fixture 验证 normalizer 与命令生成，但绝不能宣称真实 V1 执行通过。区分工程、合成真实程序路径、真实模型。
- 新增明确 CLI/现有 tracks 命令或可执行 harness 脚本、README（实装后写精确命令），不要只定义 Python 函数。S18–19：合成三臂实际产生并比较可复算输出，V1 使用原生 CLI、完整 SHA、独立 root；人为让 V3 质量更差，报告准确显示退化；失败 arm 留记录。最终用户可执行、不修改源码。
