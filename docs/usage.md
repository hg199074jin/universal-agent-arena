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
