# Universal Agent Arena · 通用 Agent 赛马场

一个用于 **Agent 赛马机制** 的试验场:让多个 Agent(不同模型、不同路由、不同配置)在同一条赛道上、按同一套规则比赛,用统一口径记录战绩,优胜劣汰。

An experimental arena for the **agent horse-racing mechanism**: multiple agents (different models, routings, configurations) race on the same track under the same rules, with results recorded in a unified format so winners can be identified and adopted.

## 核心概念 / Core Concepts

| 概念 Concept | 含义 Meaning |
| --- | --- |
| 赛道 Track | 一组固定的比赛任务与验收标准 / a fixed set of tasks and acceptance criteria |
| 赛马 Contender | 参赛的 Agent 实例(模型 × 路由 × 配置)/ a contending agent instance (model × routing × config) |
| 规则 Rules | 统一的评分口径与判负条件 / unified scoring and disqualification rules |
| 战绩 Record | 每场比赛的结构化结果留档 / structured results archived per race |

## 赛马流程 / Race Flow

1. 定赛道 —— 固定任务集与验收标准 / Fix the track: task set + acceptance criteria
2. 报名 —— 登记参赛 Agent 及其配置 / Register contenders with their configs
3. 比赛 —— 同条件下各自跑完全程 / Race under identical conditions
4. 记战绩 —— 结构化写入结果并留档 / Record structured results
5. 定优胜 —— 按规则排名,优胜者进入下一轮 / Rank by rules; winners advance

## 状态 / Status

🚧 赛道、规则与战绩格式正在设计中,首个正式赛道即将上线。

🚧 Tracks, rules, and the result schema are being designed; the first official track is coming soon.

---

Owner: [hg199074jin](https://github.com/hg199074jin) · License: TBD
