# Runtime、Magpie 与 Orca 兼容性研究

- 日期：2026-12-01
- 用途：Universal Agent Arena 设计依据
- 结论：四个 CLI 均有非交互执行入口；各自无人值守参数不同；模型由 Magpie / CLI 本机配置继承；Orca 适合做可选 Build 后端。

## 1. CLI 兼容性基线

| CLI | 非交互命令 | 权限参数 | 结构化输出 | 备注 |
|---|---|---|---|---|
| Claude Code | claude -p | --dangerously-skip-permissions；可用时 --permission-prompts none | --output-format json / stream-json | --model 可选，但本项目默认不传 |
| Codex | codex exec | --yolo | --json；--output-last-message | --yolo 同时绕过审批和沙箱 |
| Antigravity | agy -p | --dangerously-skip-permissions | --output-format json / stream-json | agy models 查询可用模型；模型 ID 依账号可用性 |
| OpenCode | opencode run | --auto | --format json | --auto 自动批准未明确拒绝的权限，不是字面 --yolo |

### Claude Code

官方 Headless 文档支持 claude -p，并提供 JSON / Stream JSON 输出。CLI Reference 记录 --dangerously-skip-permissions 和 --permission-mode。无人值守运行还可用 --permission-prompts none，避免等待人工批准；未获准的操作会被拒绝并记录。

- https://code.claude.com/docs/en/headless
- https://code.claude.com/docs/en/cli-reference
- https://code.claude.com/docs/en/permission-modes

### Codex

官方 CLI Reference 将 codex exec 定义为稳定的非交互命令。全局参数 --yolo / --dangerously-bypass-approvals-and-sandbox 会同时关闭审批和沙箱，官方明确建议只在外部已加固的环境使用。--json 输出 JSONL 事件，--output-last-message 可把最终消息写入文件。

- https://learn.chatgpt.com/docs/cli/reference

### Antigravity

官方 Headless 文档支持 agy -p、JSON / Stream JSON、--model、--effort、--print-timeout 和 --dangerously-skip-permissions。后者自动批准所有工具请求，包括文件写入和命令执行。agy models 可列出当前账号可用模型。

Google 官方模型目录列出 Gemini 4 Neon，并给出 CLI 模型标识示例；Neon 的可用性取决于 Google AI Pro / Ultra 或 Enterprise 资格，不能假定所有账号都可用。

- https://antigravity.google/docs/cli/headless/
- https://antigravity.google/docs/models
- https://antigravity.google/docs/install?tab=cli

### OpenCode

官方 CLI Commands 文档支持 opencode run 非交互执行、--format json 和 --auto。文档对 --auto 的定义是自动批准未被明确拒绝的权限请求。当前文档没有把 --yolo 作为 run 的标准参数，因此 Adapter 应使用 --auto 并单独测试显式 deny 规则。

- https://opencode.ai/docs/cli/commands/

## 2. Magpie 模型路由

Magpie 官方仓库当前列出 Claude Code、Codex、Antigravity CLI、OpenCode 和 ZCode 等 Agent 支持。其网关提供 Anthropic Messages、OpenAI Chat / Responses 和 Gemini API 协议。

Magpie 的设计目标就是在各 Agent 已有配置中选择模型和 Provider，并由本地网关统一路由。因此 Universal Agent Arena 不应再造模型路由，也不应把模型 ID 写进 Skill。

本项目执行时：

- 继承父进程环境和各 CLI 本机配置；
- 默认不传 --model；
- 不写入 ~/.claude、~/.codex、~/.config/opencode、~/.gemini 等全局配置；
- 不读取 Magpie 密钥、OAuth 凭据或 providers.json；
- 只记录 CLI 或 Magpie 能明确提供的非敏感模型元数据；
- 如果无法确认真实模型，记录 unknown / inherited；
- 如果四个 CLI 实际落到相同模型，提示模型多样性不足；若模型 ID 不可见，则明确标记未验证；
- 不要让四个 CLI 全部使用同一个动态 Smart 路由后，就把它们称为四种模型。

Antigravity 需要特别关注其 Gemini API endpoint 模式。Google 官方文档说明可以通过 modelProvider = gemini、GEMINI_API_KEY 和 GOOGLE_GEMINI_BASE_URL 使用 Gemini-compatible endpoint；Magpie 官方文档也列出 Antigravity CLI 支持。实际使用时，仍应在用户本机执行 agy models 和无害请求，确认当前 Magpie 端点向该 CLI 暴露了所需模型。不要在本仓库写死 Neon 或任何其他模型 ID。

- https://github.com/yetone/magpie
- https://github.com/yetone/magpie/blob/main/docs/reference.md
- https://antigravity.google/docs/install?tab=cli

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

本文件是基于公开官方文档和仓库 README 的设计研究，不代表已在用户 Mac 上完成真实执行测试。正式实现前必须执行 Phase 0：

- 检查四个 CLI 是否在 PATH；
- 检查版本和参数；
- 检查 Magpie 对各 CLI 的实际路由；
- 检查 Antigravity 当前账号是否有目标模型；
- 检查 ZCode 的 Shell / Skill 调用权限；
- 检查 Orca CLI 是否已注册并能连接正在运行的 Orca。
