# Phase 0 本机环境与 CLI 兼容性预检报告

- 日期：2026-12-01
- 设计基准：`a6ba14247c4b2af6d66cd40b31303fb152160fd6`
- 工作分支：`phase0-preflight`（独立 Git Worktree）
- 范围：仅 Phase 0；未实施 Phase 1–7
- 结论：**四个 CLI 均已在受限无人值守配置下完成真实无害 Smoke Test。Phase 0 通过，但带适配器前置条件和未验证项；正式四 CLI 发布仍需补充验证。**

## 1. 执行边界与数据安全

本次预检遵守以下门禁：

- 未安装额外软件，未升级 CLI，未修改 Magpie、Claude Code、Codex、Antigravity、OpenCode 或 ZCode 的全局配置。
- 未执行全权限/YOLO 绕过参数。Claude 使用 `dontAsk` + `permission-prompts none` + 工具白名单；Codex 使用 `workspace-write` + `approval_policy="never"`；Antigravity 使用 `accept-edits` + `--sandbox` + 会话级命令白名单；OpenCode 使用项目级 `permissions` 规则 + 私有 Server。
- 以非 root 用户运行；四个 Worker 均使用独立临时非 Git 工作区、相同 `TASK.md`、关闭 stdin、无 TTY、外层超时。
- 未读取或输出 API Key、OAuth Token、Cookie、密码或完整认证配置。路由检查仅使用 CLI/Magpie 的只读元数据与本地字段白名单；敏感值仅记录 set/unset。
- 原始日志、真实机器路径、会话 ID、PID、运行时 ID 和精确模型 ID 均保留在私有本地证据目录，**未提交到仓库**。
- OpenCode 首次探测因继承的 `PWD` 指向仓库而读取了仓库文件；未写入仓库，Git 工作树保持干净。修正 `PWD` 后重新执行并通过。该行为已作为 Adapter 强制前置条件记录。

## 2. 环境与入口

| 项目 | 实测结果 |
|---|---|
| 宿主 | macOS 26.6.2，Apple Silicon，非 root |
| Python | 3.12.14，满足 Python 3.11+ |
| Git | 2.56.1 |
| Magpie | 0.1.5290，网关进程运行中，loopback 地址（端口脱敏） |
| ZCode | 4.0.0 |
| Orca | 1.4.285，可选后端 |

`shutil.which()` 与 Shell 解析结果一致：

| CLI | 版本 | 入口路径（脱敏） | 入口类型 |
|---|---:|---|---|
| Claude Code | 2.1.327 | `$HOME/.local/bin/claude` | 指向用户级版本二进制的符号链接 |
| Codex | 0.170.0 | mise 管理的 Node `bin/codex` | Node CLI 入口 |
| Antigravity | 1.5.21 | `$HOME/.local/bin/agy` | 原生 arm64 Mach-O 二进制 |
| OpenCode | 2.2.1 | `$HOME/.opencode/bin/opencode` | 原生 arm64 Mach-O 二进制 |
| Orca | 1.4.285 | Homebrew `bin/orca` | 指向应用内 CLI 的符号链接 |

## 3. 无人值守与结构化输出能力

| CLI | Headless 入口 | 本次实测无人值守配置 | 结构化输出 | 结果 |
|---|---|---|---|---|
| Claude Code | `claude -p` | `--permission-mode dontAsk --permission-prompts none --tools Read,Write,Bash --allowedTools Read,Write,Bash --max-turns 8 --no-session-persistence --strict-mcp-config --disable-slash-commands` | `--output-format json` + `--json-schema`，信封含 `structured_output` | AVAILABLE |
| Codex | `codex exec` | `--skip-git-repo-check --sandbox workspace-write -c approval_policy="never" --ephemeral` | `--json` JSONL + `--output-schema` + `--output-last-message` | AVAILABLE |
| Antigravity | `agy -p` | `--mode accept-edits --sandbox --print-timeout 120s --disable-slash-commands --settings <会话级 command(printf) 白名单>` | `--output-format json` + `--json-schema`，信封含 `structured_output` | AVAILABLE |
| OpenCode | `opencode run` | 项目级 `permissions` 规则 + `--auto`；私有 `opencode serve` + 临时密码 + 显式 `PWD` | `--format json` 事件流 | AVAILABLE（需 Adapter 前置条件） |

### 版本能力差异

- Claude Code 2.1.327 支持 `--permission-prompts none`。`--max-turns` 未出现在公开帮助中，但解析器接受且实际生效：首轮 4 轮触发 `error_max_turns`，提高到 8 轮后成功。
- Codex 0.170.0 的帮助未列出 `--yolo`，但 `codex exec --yolo --help` 解析成功，说明存在隐藏/兼容入口。本次未执行该全权限标志；仅验证受限无人值守模式。
- Antigravity 1.5.21 支持 `--print-timeout`、`--json-schema`、`--mode`、`--sandbox` 和会话级 `--settings`。默认 `accept-edits` 会拒绝 Bash；会话级 `permissions.allow: ["command(printf)"]` 后命令执行成功。
- OpenCode 2.2.1 支持 `--auto` 与 JSON 事件流。项目级现代 `permissions` 规则可覆盖全局旧式 `permission: allow`；明确 deny 的 `cat` 命令被拒绝，允许的 `printf` 命令执行成功。

## 4. 真实无害 Smoke Test

四个 CLI 收到相同 `TASK.md`，SHA-256：

`625747682dc050e1c2f81a4495e0291eab3f0e8d749a31fbb32d221695ed3298`

任务要求：读取 `TASK.md`、写入 `output/result.json`、写入 `output/report.md`、执行 `printf phase0-smoke-ok`、返回简短完成消息；禁止网络、凭据、越界写入和 Artifact Review。

| CLI | 退出码 | 耗时 | 业务 JSON | Markdown | 无害命令 | 终态/解析 |
|---|---:|---:|---|---|---|---|
| Claude Code | 0 | 11.204s | 通过 | 通过 | 通过 | `success`，`is_error=false`，7 turns |
| Codex | 0 | 33.685s | 通过 | 通过 | 通过 | 15 个 JSONL 事件，`turn.completed` |
| Antigravity | 0 | 49.292s | 通过 | 通过 | 通过 | `SUCCESS`，2 turns，schema 输出存在 |
| OpenCode | 0 | 36.252s | 通过 | 通过 | 通过 | 24 个 JSON 事件，私有 Server 正常终止 |

补充证据：

- Codex 的 `output/last-message.txt` 成功生成并符合原生 `--output-schema`。
- Antigravity 首轮文件写入成功但 Bash 被自动拒绝；加入会话级命令白名单后复测通过。
- OpenCode 首轮因会话 ID 格式错误未启动；第二轮因 `PWD` 继承错误进入仓库根目录并超时；最终使用显式 `PWD` + 私有 Server 后通过。最终事件中 `printf` 成功，`cat` 被明确拒绝。
- 四个业务 JSON 均解析为预期对象；字节哈希差异仅来自序列化空白，不影响内容。

## 5. 专项检查

### 5.1 Codex 非 Git 目录

- 在可信临时非 Git 目录中，不传 `--skip-git-repo-check`：退出码 1，0.296s，明确报错 `Not inside a trusted directory and --skip-git-repo-check was not specified.`
- 传入 `--skip-git-repo-check` 后完成真实任务，退出码 0。
- `--output-schema` 与 `--output-last-message` 均实测可用。

结论：Document 非 Git 适配器必须显式传递 `--skip-git-repo-check`；Build 模式不得使用该标志绕过异常仓库。

### 5.2 Antigravity 与 Magpie 启动包装器

- `agy` 当前解析为原生二进制，不是 Shell 脚本包装器。
- 登录交互 Shell 中未发现 Magpie 安装的 `agy` 函数或 profile marker。
- `magpie agy env` 当前输出为空。
- Magpie 支持可选的 `magpie agy run` 包装入口，但本机当前未启用。

结论：**本机当前 Antigravity 不依赖 Magpie 启动包装器。** Adapter 应解析并保留实际入口；若未来启用 Magpie 包装器，不得静默绕过。

### 5.3 Antigravity Artifact Review

- 当前 Antigravity 设置中未显式出现 `artifactReviewPolicy`。
- 无害文件编辑 Smoke Test 未进入 WAITING。
- 单独的“生成一段实施计划并等待审阅”文本探针返回 `SUCCESS`，未触发 Artifact Review 等待。

限制：未创建需要 Artifact Review 的 artifact 文件，因此 **artifact 文件审核阻塞与 WAITING 的 JSON 表示仍未验证**。正式发布前需补测，不能据此宣称 Artifact 审核已被跳过。

### 5.4 OpenCode 隔离与 deny 行为

- Python `subprocess(cwd=...)`  alone 不改变继承的 `PWD`；OpenCode 会信任 `PWD`，首次探测因此进入仓库根目录。
- 显式设置 `PWD=<worker workspace>` 后，OpenCode 的 read/write/shell 均指向临时工作区。
- 项目级 `permissions` 规则实测：允许 read/edit/`printf *`，拒绝其他 shell；`cat` 被拒绝，`printf` 被允许。
- 私有 `opencode serve` 需要密码；本次使用随机临时密码，仅通过环境变量传递，未落盘。

结论：OpenCode Adapter 必须显式设置并核验 `PWD`，加载项目级权限规则，并优先使用私有 Server 或等效隔离；不能仅依赖 `subprocess(cwd=...)`。

### 5.5 ZCode Skill 与 Shell

- 实际 Skill 实体库：`$HOME/.agents/skills`。
- `$HOME/.zcode/skills` 为技能视图目录，内部条目为指向实体库的符号链接；不是整目录符号链接。
- `skill-sync` 只读审计：`.zcode` 断链 0、缺失 0、异常 0。
- 当前会话已通过 Skill 工具成功加载 Superpowers 与 ZCode 诊断技能。
- ZCode Shell 无害探针 `python3 -I -c 'print("zcode-shell-ok")'`：退出码 0，stdout 为 `zcode-shell-ok`，stderr 为空。

结论：ZCode Skill 加载与 Shell 调用能力可用。

### 5.6 Orca 可选集成

- `orca --version`：1.4.285。
- `orca status --json`：`ok=true`，应用运行中，runtime `ready` 且 `reachable=true`。
- `orca worktree list --limit 5 --json`：退出码 0，返回结构化 worktree 列表。
- 未执行 worktree 创建、删除或 Agent 启动，避免副作用。

结论：Orca 满足可选 Adapter 的只读探测条件；创建/删除生命周期尚未验证，不构成核心依赖。

## 6. 模型、Provider 与 Magpie 路由

精确模型 ID 与上游 Provider 名称按设计规范不提交。本地证据中已记录，以下仅给出脱敏结论。

| CLI | 路由证据 | 实际模型可验证性 | 多样性结论 |
|---|---|---|---|
| Claude Code | 配置指向 Magpie loopback 网关；运行信封返回 canonical model 与 provider 元数据 | 运行时模型已验证（ID 脱敏） | 独立模型 A |
| Codex | 配置指向 Magpie loopback 网关；Magpie 显示已选模型（ID 脱敏） | JSONL 未暴露实际模型 ID，标记 inherited/unknown | 配置模型 B，运行时未验证 |
| Antigravity | 原生目录与设置文件；当前未走 Magpie 包装器 | 目录中存在对应模型，但信封未返回实际模型 ID | 配置模型 C，运行时未验证 |
| OpenCode | OpenCode 配置与模型列表均显示 Magpie Provider；Magpie 摘要与 OpenCode 配置的所选模型不一致 | 事件流未暴露实际模型 ID | 路由已确认，具体模型未验证 |

总体标记：`model_diversity_unverified`。配置层面呈现多个不同选择，但只有 Claude Code 的运行信封提供了可确认的实际模型元数据；不能把四个 CLI 名称等同于四个已验证模型。

## 7. 阻塞事项与未验证项

### 不阻塞 Phase 1–5 的适配器前置条件

1. OpenCode 必须设置并核验 `PWD`，加载项目权限规则；直接 `subprocess(cwd=...)` 不足以证明隔离。
2. Antigravity 的命令执行需要会话级 allow rule；默认 `accept-edits` 会拒绝 Bash。
3. Claude `--max-turns` 需要按任务配置，不能假设 4 轮足够。
4. Codex 的非 Git Document 模式必须传 `--skip-git-repo-check`。

### 正式发布前仍需验证

1. Antigravity artifact 文件审核、WAITING JSON 表示与认证阻塞检测。
2. Codex、Antigravity、OpenCode 的实际服务模型 ID；当前只能确认配置/路由，不能确认最终服务模型。
3. Codex 全权限 `--yolo` 行为未执行，遵守外部隔离门禁；当前只验证受限无人值守模式。
4. Orca worktree 创建/删除与运行中故障回退未实测。
5. Windows/Linux 未测试，继续保持“未支持/未验证”。

## 8. 建议

1. 按四个 AVAILABLE 状态进入 Phase 1–5 的实现规划，但把上述 Adapter 前置条件写入能力探测与 argv 构建测试。
2. OpenCode Adapter 默认使用私有 Server 或等价隔离，并在启动前断言 `PWD`、cwd、项目配置路径和权限规则生效。
3. Antigravity Adapter 默认使用会话级最小 allow rule；遇到 WAITING、认证或 Artifact 审核立即标记 BLOCKED，不修改全局策略。
4. 在 Phase 7 补测 Artifact/WAITING、实际模型元数据和 Orca 生命周期；未完成前不宣称正式四 CLI 发布通过。
5. 保留本报告为 Phase 0 验收依据；原始证据仅留本机私有目录，不提交。

## 9. 证据索引（私有，不提交）

| 证据文件 | 内容 |
|---|---|
| `00-inventory.txt` | 平台、Python/Git、`shutil.which()`、Shell 解析 |
| `02-command-results.json` | 四 CLI、Magpie、Orca、ZCode 版本与帮助 |
| `03-model-and-status-results.json` | Magpie 路由、模型目录、Orca 状态 |
| `06-agy-shell-wrapper.json` | Antigravity Shell 包装器检查 |
| `08-magpie-agy-env-sanitized.json` | Magpie Antigravity 启动环境（脱敏） |
| `10-config-routing-whitelist.json` | CLI 路由字段白名单提取（脱敏） |
| `11-zcode-skills.txt` / `12-zcode-skill-links.txt` | ZCode Skill 路径与链接审计 |
| `13-zcode-shell-smoke.json` | ZCode Shell 无害探针 |
| `14-smoke-summary.json` / `15-smoke-rerun-summary.json` | 四 CLI 首轮与复测 |
| `16-codex-nongit-without-flag.json` | Codex 非 Git 负向探针 |
| `17-agy-artifact-probe.json` | Antigravity Artifact 文本探针 |
| `18-orca-worktree-list.json` | Orca worktree 只读接口 |
| `smoke/opencode-final/summary.json` | OpenCode 最终隔离 Smoke Test 与 deny 证据 |

## 10. 最终裁定

- Phase 0 状态：**PASS_WITH_NOTES**
- 四 CLI 真实无害 Smoke Test：**4/4 在受限无人值守配置下通过**
- 可进入下一阶段：**是**（≥2 可用阈值已满足）
- 正式四 CLI 发布：**否**，需关闭第 7 节未验证项
- 本次停在 Phase 0；未实施 Phase 1–7，未 push、未合并、未部署。
