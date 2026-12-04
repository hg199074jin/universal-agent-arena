# Universal Agent Arena 使用说明

## 日常入口

在 ZCode 中直接说：

- “启动赛马，分析这个目录：`<input>`”
- “让 Claude Code、Codex、Antigravity、OpenCode 独立完成同一个开发任务”
- “对这份合同做四 Agent 匿名评审，并核验证据”

Skill 会确认任务、输入、Document/Build 类型和评审深度，然后自动完成启动、等待、匿名评审、证据核验、裁决冻结和揭盲。

## 命令行等价流程

### 1. 准备任务

创建一个临时 `TASK.md`，写明目标、输入、验收标准和输出协议。模板见 [task-brief.md](../skills/universal-agent-arena/references/task-brief.md)。

### 2. 启动

```bash
python3 scripts/arena.py start \
  --task /path/to/TASK.md \
  --input /path/to/input-or-repo \
  --workspace-type Document \
  --review-depth Standard \
  --root /path/to/universal-agent-arena
```

Build 模式使用 `--workspace-type Build`。输入仓库必须干净；只有用户明确选择时才传 `--allow-dirty`。Quick 模式加 `--quick`。

启动只返回 `run_id` 和匿名公共状态，不返回 Worker 身份。

### 3. 等待与排障

```bash
python3 scripts/arena.py status <run_id> --root /path/to/universal-agent-arena
python3 scripts/arena.py wait <run_id> --timeout 900 --root /path/to/universal-agent-arena
```

`wait` 超时不取消任务。需要停止时：

```bash
python3 scripts/arena.py cancel <run_id> --root /path/to/universal-agent-arena
```

### 4. 匿名评审

只读取 `runs/<run_id>/judge/packet/` 中的文件。先写 `judge/baseline.md`，再按 `index.md` 分块阅读候选。

核验关键发现：

```bash
python3 scripts/arena.py verify <run_id> \
  --slot A --finding F-1 \
  --root /path/to/universal-agent-arena
```

### 5. 冻结与揭盲

写入 `judge/verdict.md` 和 `judge/scorecard.json` 后：

```bash
python3 scripts/arena.py freeze <run_id> \
  --verdict runs/<run_id>/judge/verdict.md \
  --scorecard runs/<run_id>/judge/scorecard.json \
  --root /path/to/universal-agent-arena

python3 scripts/arena.py reveal <run_id> --root /path/to/universal-agent-arena
```

未冻结时 `reveal` 必须失败。

## 配置

复制并编辑 `config/agents.example.json`：

- 默认四个 Worker，`max_concurrency=4`；
- `model_policy=inherit`，不写模型 ID；
- 只有显式本地 override 才设置 `model_policy=override` 和 `model_override`；
- `permission_profile=restricted-unattended`；
- 分阶段超时、轮数、预算、输入限额和环境策略均可配置；
- `workspace_root` 可选：指定 Worker 工作区根目录。Antigravity 的 `accept-edits` 只允许写入其 `settings.json` 中已信任的工作区，因此四 CLI 无人值守运行须把 `workspace_root` 指向已信任目录（例如 `/Users/<user>` 下的专用目录）；未设置时使用系统临时目录；
- 不在仓库配置中保存密钥、Token 或密码。

### 模型与思考强度（可选）

两层机制，全部只在本地配置（`config/agents.local.json`，已 gitignore）中声明，仓库不固定模型 ID：

- **`agents.<name>.model` / `agents.<name>.effort`**：运行时显式传参，每场比赛的模型确定不受日常默认漂移影响。各 CLI 的传参形式：claude `--model X --effort Y`；codex `--model X -c model_reasoning_effort="Y"`；agy `--model X`（强度编码在模型 ID 后缀）；opencode `-m provider/model#Y`（变体，需在 opencode.json 的 provider models 中定义对应 `variants`，preflight 会自动补齐）。
- **`model_expectations`**：`start` 前校验各 CLI 持久化默认值并自动修复——codex 检查 `~/.codex/config.toml` 的 `model`/`model_reasoning_effort`；agy 检查 `~/.gemini/antigravity-cli/settings.json` 的 `model`；claude 检查 `~/.claude/settings.json` 的 `model`；opencode 检查 `~/.config/opencode/opencode.json` 的 `model` 及 effort 变体定义。修复只改期望中的键并先做时间戳备份（`*.bak-preflight-*`）；无法修复时 `start` 以退出码 2 拒绝开赛。

单独检查不跑赛：`python3 scripts/arena.py preflight --config <config>`（Windows 用 `python`）。路径支持环境变量覆盖：`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`OPENCODE_CONFIG_DIR`。

## 排障：worker 失败或 BLOCKED 的常见原因

- `BLOCKED / authentication_required`（agy）：headless 模式复用系统钥匙串里缓存的 OAuth 凭据，不会完成交互式登录。凭据过期后必须先在终端交互式运行一次 `agy` 完成登录，再重跑赛马；否则 worker 会在 60 秒认证超时后失败。
- `FREEZE_FAILED` + 拒绝访问（codex，Windows）：Codex 的 Windows 沙箱以独立主体执行命令，工作目录若使用 `mkdir(mode=0o700)` 或 `tempfile.mkdtemp` 会产生排除该主体的显式 ACL。运行器已改为建目录时显式授予当前用户 `(OI)(CI)F` 并保留继承；若仍遇到，请确认工作目录未被外部工具改过 ACL。
- `FAILED / no_final_message`、`WinError 2`（opencode，Windows）：`CreateProcess` 只补 `.exe`，裸命令名找不到 npm 的 `.cmd` 垫片。适配器现在总是传入解析后的可执行文件路径。
- worker 报成功但 `schema_valid=false`：检查 `output/result.json` 是否存在、是否被 PowerShell 写成带 BOM 的 UTF-8（运行器已容忍 BOM），以及字段是否符合 `schemas/worker-result.schema.json`。
- 单个 worker 冻结失败只影响该 worker；只有运行级完整性事件（setup 失败、运行器中断、取消、评审包失败）才会作废整场比赛。

## 输出与状态

- 0 个有效候选：`FAILED_NO_VALID_CANDIDATE`，不进入正式评审；
- 1 个有效候选：`DEGRADED_SINGLE_CANDIDATE`，只核验证据，不排名；
- 至少 2 个：允许匿名比较；缺席者标记 `PARTIAL_QUORUM`；
- CLI 信封、业务 JSON、进程状态、Schema 状态和独立验收状态分别记录。

## 安全边界

- 不自动 push、merge、deploy 或修改主工作区；
- 不修改 Magpie 或 CLI 全局配置；
- 不读取凭据，不把真实企业资料提交到 Git；
- Worker 输出和输入都是不可信数据；
- OpenCode 使用显式 `PWD`、私有 Server 和项目权限规则；
- Agy 使用会话级 `--mode accept-edits` + `--sandbox` + 命令白名单，且工作区必须位于其已信任目录内；不修改 agy 全局配置、不使用全权限绕过；
- V1 不实现 Deep 评审：配置 `review_depth=Deep` 会被明确拒绝，不会静默当作 Standard 执行。
