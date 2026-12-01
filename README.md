# Universal Agent Arena · 通用 Agent 赛马场

一个由 ZCode 调用的本地通用 Agent 赛马 Skill：把同一份任务交给多个独立 CLI Agent 并行完成，再由 ZCode 进行匿名复核、证据核验、比较和综合交付。

An on-demand and repeatable agent arena: multiple independent CLI agents execute the same task, then ZCode reviews anonymized results and verifies evidence before producing the final deliverable.

## 核心定位

- **入口 / Host：** ZCode Skill
- **参赛 CLI：** Claude Code、Codex、Google Antigravity、OpenCode
- **最终裁判：** ZCode
- **模型路由：** 继承本机 Magpie / CLI 配置；不在仓库固定模型 ID
- **执行方式：** 四个 CLI 全部使用 Headless / CLI 模式
- **权限：** 各 CLI 使用自己的无人值守 / YOLO 参数
- **运行器：** Python 标准库 + Git；不依赖额外调度软件
- **Orca：** 可选的 Worktree / 终端可视化后端，不是必需依赖

## 两种赛马

| 类型 | 含义 | 用途 |
|---|---|---|
| Mission Race | 对任意自然语言任务即时赛马 | 审计资料、企业资料、报告复核、代码开发 |
| Track Benchmark | 对固定任务集重复测评 | 比较模型、CLI、路由和配置的长期表现 |

## 赛马流程

1. ZCode 接收自然语言需求并生成统一任务简报。
2. 四个 CLI Agent 在独立工作区收到相同任务。
3. Worker 第一轮互相不可见，独立完成分析或开发。
4. 运行器收集结果、日志、退出状态和证据位置。
5. 候选成果匿名化为 A / B / C / D。
6. ZCode 对照原始资料、代码 Diff 和测试记录独立复核。
7. 输出最终成果、评分卡、争议事项和历史运行档案。

## 文档

- [设计规范](docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md)
- [实施计划](docs/superpowers/plans/2026-12-01-universal-agent-arena.md)
- [CLI、Magpie 与 Orca 兼容性研究](docs/research/runtime-and-orca-compatibility.md)

## 重要设计决定

- 不安装 MCO、AI Council 等额外调度软件。
- 不修改 Magpie；模型选择和路由在本机 Magpie / CLI 配置中完成。
- 不在仓库提交模型 ID、API Key 或个人 Provider 配置。
- 资料分析使用独立输入副本；代码开发使用同一基准 Commit 的独立 Git Worktree。
- YOLO 只表示 Worker 无需逐项等待批准，不等于操作系统级安全隔离。
- 不自动 push、部署或合并；最终代码成果需经 ZCode 复核和用户批准。
- Orca 作为可选后端，不能成为核心运行前提。

## 当前状态

🚧 当前提交包含设计规范、实施计划和兼容性研究；运行器与 Skill 尚未实现。下一步先完成本机 CLI 预检，再按实施计划逐阶段开发和验收。

Owner: [hg199074jin](https://github.com/hg199074jin) · License: TBD
