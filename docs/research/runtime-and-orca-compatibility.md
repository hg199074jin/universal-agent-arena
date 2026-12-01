# Runtime、Magpie 与 Orca 兼容性研究

- 日期：2026-12-01
- 用途：Universal Agent Arena 设计依据
- 结论：四个 CLI 均有非交互执行入口；各自无人值守参数不同；模型由 Magpie / CLI 本机配置继承；Orca 适合做可选 Build 后端。

## 1. CLI 兼容性基线（2026-12-01 官方文档核对）

| CLI | 非交互入口 | 权限参数 | 外层输出 / 可选内容 Schema |
|---|---|---|---|
| Claude Code | claude -p | --dangerously-skip-permissions；支持时 --permission-prompts none | --output-format json / stream-json |
| Codex | codex exec | --yolo；非 Git Document 附加 --skip-git-repo-check | --json、--output-last-message；可选 --output-schema |
| Antigravity | agy -p | --dangerously-skip-permissions；单独检查 Artifact 审核 | --output-format json / stream-json；可选 --json-schema |
| OpenCode | opencode run | --auto（按版本探测） | --format json |

### Claude Code

官方权限文档明确 bypassPermissions 可写受保护路径（.git、.claude 等）；显式 deny、ask、强制交互、关键路径删除和管理策略仍可能拒绝或提示。Linux/macOS 非 root 运行；不尝试解除其他安全策略。--permission-prompts none 自 v2.1.259+ 可用，否决无人回答的请求；旧版本需实测，不盲传。--max-turns/--max-budget-usd 是能力可选项，不保证经第三方网关准确计费。

- https://code.claude.com/docs/en/cli-reference
- https://code.claude.com/docs/en/permission-modes
- https://code.claude.com/docs/en/headless

### Codex

官方非交互文档明确默认 Git 检查；在可信非 Git Document 副本中使用 --skip-git-repo-check。--output-schema 可约束最终回复，但不能替代业务结果文件校验。--yolo 绕过审批与沙箱，官方仅建议在外部已加固环境中使用。JSONL 事件不是业务 JSON。

- https://learn.chatgpt.com/docs/developer-commands
- https://learn.chatgpt.com/docs/non-interactive-mode

### Antigravity

官方 Headless 文档支持 -p、JSON 信封/事件流、--print-timeout（当前文档默认 0s，即无限等待）、--json-schema、--model。权限文档明确细粒度 deny/ask/allow 优先于基线，Artifact 审核为独立策略；不宣称该 flag 跳过所有强制审核。探测是否进入 plan 或 WAITING，使用运行器外层超时并按能力设置内部时限；不擅自修改全局设置。具体历史版本变化不作为确定事实，实际以本机测试为准。agy models 确认可用模型；特定模型可能受账号/计划限制。

- https://antigravity.google/docs/cli/headless/
- https://antigravity.google/docs/cli/reference
- https://antigravity.google/docs/permissions/
- https://antigravity.google/docs/models

### OpenCode

官方命令文档支持非交互 run、--auto、--format json；auto 自动批准未明确拒绝的权限。版本和分支差异以本机 run --help、无害写入与权限测试为准。JSON 事件中间消息不作为最终业务结果。

- https://opencode.ai/docs/cli/commands/
- https://opencode.ai/docs/cli/

共同约束：外层 CLI 信封和 output/result.json 业务协议分离；文件优先、合法最终 JSON 兜底、文本只作线索。YOLO 不等于 OS 隔离。V1 macOS；探测用 shutil.which()；Windows/Linux 需独立真实验收。具体进程树、环境、成本限制见设计及计划。

## 2. Magpie 模型路由

Magpie 提供多种协议和本机配置接入；本项目不重做路由，不固定模型 ID，不修改全局配置。默认继承现有 CLI 启动入口和环境（可选 denylist，显式严格 allowlist）。特别是 agy 若依赖 Magpie 生成的 Shell 包装器/环境变量，直接运行裸二进制可能绕开网关；通过可信本机 launcher 和实际请求验证。不得读取、导出密钥或自动改配置；只记录非敏感模型元数据。多 CLI 不必然多模型：重复或无法确认时警告；不静默直连。支持与模型权限最终以本机 --help、模型目录和 Smoke Test 为准。

- https://github.com/yetone/magpie
- https://github.com/yetone/magpie/blob/main/docs/reference.md
- https://github.com/yetone/magpie/blob/main/internal/agent/agy.go

## 3. Orca 适配性

Orca 当前官方文档提供：

- 相同任务由多个 Agent 在独立 Worktree 中并行尝试的使用流程；
- Claude Code、Codex、Antigravity、OpenCode 等 CLI 支持；
- Worktree 创建、查看和删除能力；
- CLI 终端管理、终端状态读取和等待；
- Agent 完成 / 等待 / 失败状态提示；
- 代码 Diff 审核和人工反馈。

Orca 的原生赛马适合 Build 模式，但不是整个 Universal Agent Arena 的必要依赖。

Orca 的 Orchestration 子系统主要提供 Run、Task、Dispatch、Worker 和决策门的结构化调度，官方页面将其标记为 Experimental。它更接近有监督的任务分派 / DAG 协作，不应直接替代本项目的“相同任务、独立执行、匿名裁判”协议。

决策：先实现内置 Git Worktree + 直接 CLI Adapter；后续增加 OrcaWorkspaceAdapter，复用 Worktree 和终端可视化。

- https://orca.dev/docs/first-session
- https://orca.dev/docs/recipes/parallel-agents
- https://orca.dev/docs/model/worktrees
- https://orca.dev/docs/cli/overview
- https://orca.dev/docs/cli/orchestration
- https://orca.dev/docs/model/agents-sessions

## 4. 相关赛马项目吸收点

| 仓库 | 值得借鉴的机制 |
|---|---|
| https://github.com/yanbrod/council | 任意数量 CLI 并行、匿名回答、统一综合、MCP 入口 |
| https://github.com/mco-org/mco | CLI-first 调度、Provider 抽象、统一运行和权限配置 |
| https://github.com/zhjai/agent-arena | Evidence-first、独立提案、交叉审查、保留异议 |
| https://github.com/yukimemi/magi | 多选手、多裁判盲评、独立投票、完成审计 |
| https://github.com/fdarkaou/agent-arena | 同一任务、Worktree 隔离、第三方 Judge、Scorecard |
| https://github.com/serdardb/multi-agent | 交叉质疑、收敛条件、Judge 对照真实代码核验 |
| https://github.com/jacksuzuki/bon-arena | 两到三个 Agent 的独立 Worktree、测试比较、成果融合 |
| https://github.com/karpathy/llm-council | 独立回答、匿名互评、主席综合 |

## 5. 研究限制

本文件是基于公开官方文档和仓库 README 的设计研究，不代表已在用户 Mac、Windows 或 Linux 上完成真实执行测试。正式实现前必须执行 Phase 0：

- 检查四个 CLI 是否在 PATH；
- 检查版本和参数；
- 检查 Magpie 对各 CLI 的实际路由；
- 检查 Antigravity 当前账号可用模型、Magpie 启动入口及 Artifact 审核；
- 检查 ZCode 的 Shell / Skill 调用权限；
- 检查 Orca CLI 是否已注册并能连接正在运行的 Orca。
