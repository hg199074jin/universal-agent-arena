# Universal Agent Arena 使用说明

## 日常入口

在支持该 Skill 的调用方 Agent/Host（如 DSH、ZCode、Claude Code、Codex 等）中直接说：

- “启动赛马，分析这个目录：`<input>`”
- “让多个已配置的 CLI Agent 独立完成同一个开发任务”
- “对这份合同做多 Agent 匿名评审，并核验证据”

Skill 会确认任务、输入、Document/Build 类型和评审深度，然后自动完成启动、等待、匿名评审、证据核验、裁决冻结和揭盲。

## 代码根与数据根

下面命令中的 `ARENA_CODE_ROOT` 是包含 `SKILL.md`、`scripts/arena.py`、`schemas/`、`packs/` 的完整代码目录；`ARENA_DATA_ROOT` 是独立私有可写数据目录，保存 `runs/`、catalog、备份及本地 `config/agents.local.json`。请先在 shell 中设置变量并创建数据根；不要把运行状态写入代码目录或 CC Switch 管理的 Skill 目录。

两个根都应按真实路径解析（含符号链接/Junction 目标），数据根不能等于或位于代码根内；本地配置只在目标不存在时复制。更新、迁移、卸载或回滚前必须确认没有运行中的 Arena worker/任务并有可验证备份；旧版状态若存放在将被替换/卸载的目录内，先迁出或复制并验证，不能只依赖自动备份。变更后核对 `--version`，并对同一数据根做只读 `doctor`。

## 命令行等价流程

### 1. 准备任务

创建一个临时 `TASK.md`，写明目标、输入、验收标准和输出协议。模板见 [task-brief.md](../skills/universal-agent-arena/references/task-brief.md)。

### 2. 启动

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" start \
  --task /path/to/TASK.md \
  --input /path/to/input-or-repo \
  --workspace-type Document \
  --review-depth Standard \
  --root "$ARENA_DATA_ROOT"
```

Build 模式使用 `--workspace-type Build`。输入仓库必须干净；只有用户明确选择时才传 `--allow-dirty`。Quick 模式加 `--quick`。

启动只返回 `run_id` 和匿名公共状态，不返回 Worker 身份。

### 3. 等待与排障

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" status <run_id> --root "$ARENA_DATA_ROOT"
python3 "$ARENA_CODE_ROOT/scripts/arena.py" wait <run_id> --timeout 900 --root "$ARENA_DATA_ROOT"
```

`wait` 超时不取消任务。需要停止时：

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" cancel <run_id> --root "$ARENA_DATA_ROOT"
```

### 4. 匿名评审

只读取 `runs/<run_id>/judge/packet/` 中的文件。先写 `judge/baseline.md`，再按 `index.md` 分块阅读候选。

核验关键发现：

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" verify <run_id> \
  --slot A --finding F-1 \
  --root "$ARENA_DATA_ROOT"
```

### 5. 冻结与揭盲

写入 `judge/verdict.md` 和 `judge/scorecard.json` 后：

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" freeze <run_id> \
  --verdict "$ARENA_DATA_ROOT/runs/<run_id>/judge/verdict.md" \
  --scorecard "$ARENA_DATA_ROOT/runs/<run_id>/judge/scorecard.json" \
  --root "$ARENA_DATA_ROOT"

python3 "$ARENA_CODE_ROOT/scripts/arena.py" reveal <run_id> --root "$ARENA_DATA_ROOT"
```

未冻结时 `reveal` 必须失败。

## 配置

从 `<ARENA_CODE_ROOT>/config/agents.example.json` 复制为 `$ARENA_DATA_ROOT/config/agents.local.json` 后编辑：

- 默认四个 Worker，`max_concurrency=4`；
- `model_policy=inherit`，不写模型 ID；
- 只有显式本地 override 才设置 `model_policy=override` 和 `model_override`；
- `permission_profile=restricted-unattended`；
- 分阶段超时、轮数、预算、输入限额和环境策略均可配置；
- `workspace_root` 可选：指定 Worker 工作区根目录。Antigravity 的 `accept-edits` 只允许写入其 `settings.json` 中已信任的工作区，因此四 CLI 无人值守运行须把 `workspace_root` 指向已信任目录（例如 `/Users/<user>` 下的专用目录）；未设置时使用系统临时目录；
- 不在仓库或数据根配置中保存密钥、Token 或密码；只使用环境变量名/本机已授权配置。

### 模型与思考强度（可选）

两层机制，全部只在本地配置（`$ARENA_DATA_ROOT/config/agents.local.json`）中声明，仓库不固定模型 ID：

- **`agents.<name>.model` / `agents.<name>.effort`**：运行时显式传参，每场比赛的模型确定不受日常默认漂移影响。各 CLI 的传参形式：claude `--model X --effort Y`；codex `--model X -c model_reasoning_effort="Y"`；agy `--model X`（强度编码在模型 ID 后缀）；opencode `-m provider/model#Y`（变体，需在 opencode.json 的 provider models 中定义对应 `variants`，preflight 会自动补齐）。
- **`model_expectations`**：`start` 前**只读校验**各 CLI 持久化默认值并报告差异——codex 检查 `~/.codex/config.toml` 的 `model`/`model_reasoning_effort`；agy 检查 `~/.gemini/antigravity-cli/settings.json` 的 `model`；claude 检查 `~/.claude/settings.json` 的 `model`；opencode 检查 `~/.config/opencode/opencode.json`（不存在时回退 `opencode.jsonc`，支持注释与尾逗号）的 `model` 及 effort 变体定义。默认**不写任何全局文件**；差异会使 `start` 以退出码 2 阻断。只有用户明确授权后才运行 `python3 "$ARENA_CODE_ROOT/scripts/arena.py" preflight --repair --config <config>`：加锁、时间戳备份（`*.bak-preflight-*`，0600）、原子写、回读校验；只改期望中的键，绝不修改 Magpie。`.jsonc` 被修复重写时以规范 JSON 保存、不保留注释，原文件在备份中。

单独检查不跑赛：`python3 "$ARENA_CODE_ROOT/scripts/arena.py" preflight --config <config>`（只读；Windows 用 `python`）。路径支持环境变量覆盖：`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`OPENCODE_CONFIG_DIR`。

### 配置优先级

显式 `--config`/已授权 config_ref > 环境变量 `ARENA_CONFIG` > `$ARENA_DATA_ROOT/config/agents.local.json` > 安全默认。实际来源记录在 run 的 `config_source`；显式配置无效时直接报错，不静默回退。

## Web 工作台（本地、loopback）

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" web --root "$ARENA_DATA_ROOT"
```

命令输出形如 `http://127.0.0.1:<port>/#code=<一次性码>`。浏览器打开后前端清除 fragment，用一次性码（60 秒、单次）换取 HttpOnly + SameSite=Strict 会话；之后可用七个页面（任务/评审/证据/交付/选手/Task Pack/历史）：

- **任务**：选择 CLI 已授权输入目录（`doctor --register-input <绝对路径>`）、任务文本、Document/Build、Quick、配置引用，启动/取消整场、取消单槽、失败槽重跑；
- **评审**：匿名槽位并排查看、证据核验结果与裁决状态（不显示身份/绝对路径）；
- **历史**：已注册运行列表与索引状态（`doctor --rebuild-index` 后可见）。

服务只绑定 loopback，非 loopback 主机直接拒绝；不提供任意文件/命令接口。Web 只调用同一 Runner，不是第二个调度器；CLI-only 流程无需 Web 常驻。

## 单槽取消与重跑

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" cancel <run_id> --slot D --root "$ARENA_DATA_ROOT"   # 只停 D，其他槽继续
python3 "$ARENA_CODE_ROOT/scripts/arena.py" replay <run_id> --slot D --root "$ARENA_DATA_ROOT"   # 仅 D 新 attempt，同 task/input/config 基准
```

取消只终止该槽进程树并核对 PID+启动身份；清理不确定标 INTERRUPTED/cleanup_uncertain，不能作为有效候选。重跑保留旧 attempt（`runs/<run_id>/attempts/<attempt_id>/`），冻结裁决后拒绝重跑；输入/源码基线变化时拒绝。

## 诊断、索引与恢复

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --root "$ARENA_DATA_ROOT"                       # 只读：注册 run、未注册残留、catalog、索引状态
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --rebuild-index --root "$ARENA_DATA_ROOT"       # 明确重建派生 SQLite 索引
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --recover-run <run_id> --root "$ARENA_DATA_ROOT" # 明确恢复 torn tail（备份+截断+RECOVERY_RECORDED）
```

权威真相是 append-only `runs/<run_id>/events.jsonl` 与不可变 artifact；SQLite 仅为可重建派生索引，索引缺失/重建中会明确显示而不是当作空历史。完整行损坏或断链 fail-closed；只有尾部残片可显式恢复。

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
- 不修改 Magpie；CLI 全局配置默认只读，只有用户明确授权 `preflight --repair` 时才按冻结键做加锁/备份/原子写/回读修复；
- 不读取凭据，不把真实企业资料提交到 Git；
- Worker 输出和输入都是不可信数据；
- OpenCode 使用显式 `PWD`、私有 Server 和项目权限规则；
- Agy 使用会话级 `--mode accept-edits` + `--sandbox` + 命令白名单，且工作区必须位于其已信任目录内；不修改 agy 全局配置、不使用全权限绕过；
- Deep 评审已实现：`review_depth=Deep` 必须配 `strategy=review|debate`；`team|hybrid + Deep` 在 preflight 明确拒绝（无可执行评审计划），请使用 Standard。未配置真实 judge adapter、或任一必需角色失败时，Deep 保持 INCOMPLETE，不伪造分数；`http_api` endpoint/凭据只从命名 env 读取，loopback 默认，外部 egress 需显式授权。

### 七页说明（2026-12，V3/V9/V10）

- **任务页**：创建 run（策略/工作区/配置选择，计划哈希预览与 Web 同源）；Pack 预览/确认后可直接选版本建任务。
- **评审页**：盲评候选、逐槽验证、冻结裁决。
- **证据页**：ClaimSnapshot v1/v2 主张列表、点击定位真实原件/行上下文、L1–L4 检查/反证、授权改判（accept/reject/amend/override）与新版本；SSE 事件流只读（CLI 没有只读等价命令——`arena replay` 是把某个匿名槽位作为新 attempt 重跑，不是只读 SSE）。
- **交付页**：verdict/scorecard + 交付预览（正文主张/validation/markdown）；有写权限的完整会话可执行 READY 版本、查看 DRAFT/READY/SUPERSEDED/TAMPERED 清单、导出并下载 Word/Excel/PDF/Markdown/JSON；旧版本导出由服务端拒绝。
- **选手页**：`requested / configured / observed` 三个独立事实、生效配置来源、验证状态、能力/限制；不暴露命令/凭据/私有路径。
- **Task Pack 页**：本地 pack 预览（manifest/hash/权限/警告）→确认→原子注册→任务页使用；未注册/被篡改 pack 不标 verified。
- **历史页**：run 历史、production/track 两 cohort 的 TP/FP/FN、画像/趋势/排名、样本溯源；低样本/未知维度如实显示未排名原因。

### 仓库内浏览器验收（S25/S26）

```sh
cd tests/browser
npm ci --offline          # 固定 playwright 1.65.1（仓库隔离，不全局安装）
node run_workbench.mjs    # 七页真实 Chromium 流程；失败自动清理；exit 0 为通过
```

- 需要本机 Chromium（README 记录实际版本/覆盖方式）；没有浏览器时脚本会明确失败，不把“已安装”写成仓库保证。
- 测试生成隔离临时 root、合成 Document/Build、真实 HTTP server、一次性会话；检查实际 HTTP/文件内容/下载哈希，不以 DOM 存在代替业务结果。
- S26 的 `tests/e2e/test_s26_full_chain.py` 使用同一 run 打开交付页并导出 PDF；其浏览器腿复用 `tests/browser/fixture.py` 的 `serve --grant <run_id>`。

## Phase D CLI（黄金集 / Track / 评测，2026-12，语法与 scripts/arena.py 一致）

- `arena golden propose --case-id ID --version V --input-hash <64hex> --oracle-version V --split dev|holdout|cross_project --claim "人工核对的真理"`：propose（pending）。
- `arena golden show --case-id ID [--version V]`：读案例（pending 或 confirmed 均可读；tombstoned 拒绝）。
- `arena golden approve --case-id ID --version V --redaction-confirmed --authorization-ref REF --reason "..." --oracle-reviewed-hash <由 show 推导>`：人工确认（两步门禁第二步；仅 TTY 通道，actor 由通道推导；oracle_reviewed_hash 必须匹配冻结内容）。
- `arena golden tombstone --case-id ID --version V --authorization-ref REF --reason "..."`：删除（append-only；空/未知版本拒绝；被 Track 引用 → 409 GOLDEN_REFERENCED）。
- `arena tracks`：Track 只读列表（无子命令）；Track/Trial 创建在 Python 模块入口（`arena.benchmark.track`），Web 侧保持最小面。
- `arena history --cohort production|track [--out FILE]`：de-identified cohort 报告（metric_definition_version 1.3；legacy V1 隔离；未知如实 N/A）。
- `arena backup --backup-dir DIR [--restore]`：备份权威流 + 哈希 manifest；`--restore` 从校验过的备份恢复（备份后发生的 tombstone 会被拒绝，绝不复活删除）。

- CLI 策略选择：`arena start ... --strategy direct|review|race|debate|team|hybrid`（默认 race）；`--review-depth Standard|Deep`；`--pack <pack_id>` 使用已注册 Task Pack。
