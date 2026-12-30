# Universal Agent Arena · 通用 Agent 赛马场

一个本地、可复核的多 CLI Agent 赛马与证据评审运行器：把同一份任务交给多个独立 CLI Agent 完成，冻结原始产出，再由调用方 Agent/Host 匿名复核、核验证据并形成可追溯交付。

本仓库根目录自带 `SKILL.md`，可作为完整 Skill 包交给 CC Switch 安装、检查和更新；也可通过 Git 克隆受控更新。运行器业务代码与私有数据根（历史 runs、配置、备份等）分离，升级代码不会替换用户数据。

An on-demand, local multi-CLI arena: independent agents execute the same task, artifacts are frozen, evidence is verified anonymously, and the host produces a traceable delivery. The repository root is a complete installable Skill package; operational data stays in a separate private data root.

## 当前稳定基线

- 稳定标签：`stable-2026-12-30`
- 对应提交：`d48580b19426380973e7f55948a7e870a9dba365`
- Git tree：`824b9e08197c3b57f0070331de7b22ffbe9bb15e`
- 运行器版本（在完整代码根内）：`python3 scripts/arena.py --version`（Windows 用 `python`）→ `3.0.0`
- 历史标签 `v3.0.0` 保留不动；后续版本不得移动或覆盖既有稳定标签。
- 根包与运行器的正式发布由总指挥审核后确定；不要把未验收分支当作稳定版。

Windows 与 macOS 已有实际入口、合成/定向验证证据；真实新会话自动加载与真实业务效果仍待自然使用验证。V3 时期的历史认证材料不能替代当前版本的验证结论，也不能据此宣称所有平台、所有 Host 或所有模型都已实测通过。

## 核心能力与边界

- **调用方（Host）**：任意支持 Skill 的 Agent/Host，或直接使用 CLI；不绑定 ZCode。
- **已注册 Worker 适配器（以当前源码为准）**：`claude`（Claude Code）、`codex`（Codex）、`agy`（Antigravity）、`opencode`（OpenCode）、`grok`（Grok）、`pi`（Pi）、`stepcode`（StepCode）。公开示例 `config/agents.example.json` 只默认启用前四个中的 `claude`、`codex`、`agy`、`opencode`；其他适配器需在本地配置显式启用并提供本机已授权的 CLI。ZCode 不是通用 runner 的内置 Worker。
- **运行器**：Python 3.12+ 标准库与 Git；不安装额外调度服务，不修改 Magpie/CLI 全局配置。XLSX 证据解析、PDF/Word 导出与浏览器验收只在用到时依赖项目内可用的可选组件（如 `openpyxl`、`pdftotext`/`pandoc`、Node）。
- **隔离与策略**：`Document`（含 Research）或 `Build`；支持 `direct`、`review`、`race`、`debate`、`team`、`hybrid`。`Deep` 仅适用于 `review`/`debate`，其他策略配合 `Deep` 会在 preflight 被拒绝。
- **交付策略**：
  - 发现型 Document 任务（审计风险识别、问题发现、研究、异常识别等）由已批准配置、Task Pack 或显式交付参数选择 `fusion`；保留经核验的独特发现，合并重复项，争议、反证与证据不足事项单列。
  - 普通或互斥文档任务默认 `winner`；Build 只能使用 `winner`，显式 `fusion` 会被共享策略入口拒绝。
- **完整报告保护**：原始 `report.md` 与 `result.json` 分别冻结。摘要改写、低文本重合或疑似冲突只产生评审 warning，不会静默替换或截断原始正文；缺失正文真实标记为 missing。
- **模型/强度证据**：`requested`、`configured`、`observed` 严格分离；缺失实际观测时保持 `unknown`，不能把参数或 `asked_effort` 冒充实际 served，也不能把 `unknown` 记为 0 或 `verified`。Magpie 同 session 中任一行缺真实 effort/model 时，对应观测保持未知。
- **严格排名边界**：模型/强度未知、失配或降档的候选不进入严格固定强度排名；不同模型的候选分数只能用于交付物质量比较，不能冒充同模型条件下的 harness 公平对比。
- **降档默认关闭**：`effort_downgrade` 默认 strict/off。只有用户明确授权的 business 配置才允许一次有证据门禁的自动降档；GLM-5.4 已知只支持 `low/high`，只能 high→low，绝不强行 medium。认证、权限、配置、普通超时、空 stdout 和 strict benchmark 不触发降档。
- **用量与成本**：每次 attempt 区分 actual、estimate 与 unknown；未知成本不当成 0。本期没有自动实时预算熔断，不把估算费用声称为实际账单。

## 安装与更新（推荐：CC Switch 完整根包）

本仓库根目录有 `SKILL.md`。按 CC Switch 官方发现与更新实现：仓库根存在 `SKILL.md` 时，**整个仓库根目录被视为一个 Skill**；更新检测对安装目录和远端根包的非隐藏文件内容计算 SHA-256 并比较，Python `__pycache__/` 与 `*.pyc` 忽略；确认更新后先备份旧目录，再用远端内容替换安装目录。因此只改 `scripts/`、`schemas/` 或 `packs/` 中的运行器/契约文件也会触发更新检测，无需另加版本提醒文件。

### CC Switch 面板操作

仓库信息：

| 字段 | 值 |
|---|---|
| 仓库 URL | `https://github.com/hg199074jin/universal-agent-arena` |
| Owner | `hg199074jin` |
| Repo | `universal-agent-arena` |
| Branch | `main` |
| Skill 名称 | `universal-agent-arena` |

1. 打开 CC Switch 的 **Skills → 仓库**，在“仓库管理”中添加上面的 GitHub 仓库，分支选择 `main`，刷新可发现列表。
2. 选择 `universal-agent-arena` 根包，在“安装到”中选择要启用它的 Host（如 DSH、ZCode、Claude Code、Codex、OpenCode、Pi、StepCode 等；以本机 CC Switch 实际支持列表为准），点击安装。
3. 在“已安装”页使用“检查更新 / 更新”。建议采用 **notify-only** 更新策略：提示有新版本后由使用者确认，不静默强制更新。
4. 更新完成后的建议：核对运行器版本 `--version`，再对现有外部数据根执行只读 `doctor`；不要把历史 runs 移动到新代码目录。

CC Switch 安装的是从仓库下载的文件副本，不保证目录内含 `.git`；不要把它当作 Git clone 执行 `git pull`，也不要让 CC Switch 与 Git 两套管理器同时覆盖同一个 Skill 目录。

### 必须使用独立的数据根

CC Switch 管理的 Skill 目录会随安装/更新被整体替换，只能作为代码与 Skill 安装目录。请另外指定一个私有可写目录作为 `ARENA_DATA_ROOT`，用于：

- `runs/` 与运行历史；
- catalog、索引、Web handles、备份；
- 本地 `config/agents.local.json`、授权配置等私有信息。

不要把 runs、私有配置、Token/凭据、日志或其他本地有状态文件写进 CC Switch 管理的 Skill 目录或 Git 代码仓库。安装/更新不负责迁移或删除外部数据根。

### 旧嵌套版的迁移

旧版本只有嵌套路径 `skills/universal-agent-arena/SKILL.md`，不含完整代码根。加入根级 `SKILL.md` 后，CC Switch 把仓库根目录当完整根包发现；安装目录名仍取路径最后一段 `universal-agent-arena`。旧安装目录名相同且来源仓库相同，通常会被 CC Switch 识别为同一仓库的既有安装：**检查更新**会按远端新的根包内容哈希比较，确认更新后先备份旧目录，再用完整根包替换旧目录。

可逆迁移步骤：

1. 先确认旧 `universal-agent-arena` 的本地安装/备份位置；CC Switch 的更新与卸载会写入 `~/.cc-switch/skill-backups/`，仍建议先核对关键私有配置和 runs 在外部数据根、不在 Skill 目录。
2. 在 CC Switch 添加/刷新本仓库后，对已安装的 `universal-agent-arena` 点“检查更新”；若显示可更新，确认后让 CC Switch 备份并替换为根级完整包。
3. 若未出现可更新项或出现目录冲突，先卸载旧 `universal-agent-arena`（保留自动备份），再从“仓库”安装新的根级完整包；不要手工往旧嵌套目录只补一个 `SKILL.md` 或只复制运行器的零散文件。
4. 检查各 Host 技能目录，确保同一 Host 只启用一份 `universal-agent-arena`。旧版若为手工复制/软链接，先备份/移出旧目录再改用 CC Switch 根包或下面的 Git 入口；不要让 CC Switch 与 Git 同时覆盖同一目录。

## 安装与更新（备用/受控：Git 完整仓库）

CC Switch 负责 Skill 内容更新；Git 路径把整个代码仓库作为完整安装源，适合需要锁定 commit/标签、审计变更或离线回滚的用户。**同一个 Host 的同一个 Skill 目录不要同时交给 CC Switch 和 Git 两套管理器覆盖。**

### 首次安装

```bash
git clone https://github.com/hg199074jin/universal-agent-arena.git
cd universal-agent-arena
git switch --detach stable-2026-12-30   # 或跟踪已验收 main；不要盲目 checkout 旧历史标签
git describe --tags --exact-match HEAD  # stable-2026-12-30
git rev-parse HEAD
python3 scripts/arena.py --version      # Windows 用 python
```

准备独立数据根，并创建本机配置：

```bash
# macOS / Linux
export ARENA_CODE_ROOT="$HOME/agent/universal-agent-arena"
export ARENA_DATA_ROOT="$HOME/arena-data"
mkdir -p "$ARENA_DATA_ROOT/config"
cp "$ARENA_CODE_ROOT/config/agents.example.json" "$ARENA_DATA_ROOT/config/agents.local.json"
# 编辑 agents.local.json：只启用本机已授权的 CLI；模型/强度与命令路径均留在本机配置
```

```powershell
# Windows PowerShell
$env:ARENA_CODE_ROOT = "D:\Agent\universal-agent-arena"
$env:ARENA_DATA_ROOT = "D:\ArenaData"
New-Item -ItemType Directory -Force "$env:ARENA_DATA_ROOT\config" | Out-Null
Copy-Item "$env:ARENA_CODE_ROOT\config\agents.example.json" "$env:ARENA_DATA_ROOT\config\agents.local.json"
# 编辑 agents.local.json：只启用本机已授权的 CLI；模型/强度与命令路径均留在本机配置
```

如果希望 Host 从用户技能目录发现本仓库根 Skill，可把技能入口改为指向**完整仓库根**的链接（而不是只复制 `SKILL.md`）：

```bash
# macOS：必要时先把已有目录移到备份位置，再创建软链接
mkdir -p "$HOME/.dsh/skills"
ln -s "$ARENA_CODE_ROOT" "$HOME/.dsh/skills/universal-agent-arena"
```

```powershell
# Windows：目录联接（Junction）不需要复制完整代码；已有目录先备份/移开
New-Item -ItemType Directory -Force "$env:USERPROFILE\.dsh\skills" | Out-Null
New-Item -ItemType Junction -Path "$env:USERPROFILE\.dsh\skills\universal-agent-arena" -Target $env:ARENA_CODE_ROOT
```

不同 Host 的用户级技能目录不同（例如 Claude Code `~/.claude/skills/`、Codex `~/.codex/skills/`、OpenCode `~/.config/opencode/skills/`、ZCode `~/.zcode/skills/`、Pi `~/.pi/agent/skills/`、StepCode `~/.stepcode/agent/skills/` 等），请按实际 Host 调整；只复制 Skill 指令文件不会同步运行器。

### 更新流程（干净 clone + 跟踪已验收 main）

更新前确认没有运行中的 Arena 任务，且代码工作区干净、没有分支分歧：

```bash
git -C "$ARENA_CODE_ROOT" status --porcelain   # 必须为空；非空则停
git -C "$ARENA_CODE_ROOT" fetch origin --tags
git -C "$ARENA_CODE_ROOT" pull --ff-only        # 仅适用于跟踪 main 的干净 clone
git -C "$ARENA_CODE_ROOT" rev-parse HEAD
python3 "$ARENA_CODE_ROOT/scripts/arena.py" --version
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --root "$ARENA_DATA_ROOT"
```

- 如果 clone 处于冻结 tag / detached HEAD，不要执行盲目 `git pull`；先核对已验收的新版本，再在干净工作区显式切换到目标 tag（例如 `git switch --detach <new-approved-tag>`）。
- 如工作区有修改、当前分支与远端分歧、合并非 fast-forward，或存在运行中任务，停止并保留现状；不要用 `git reset --hard`、强拉或删除运行数据。
- 代码更新不代替数据备份；必要时先备份 `ARENA_DATA_ROOT` 中的私有配置与 runs。不要手动重写或删除历史 run 来“修复兼容性”；如旧代码不能读取新数据，保留新数据并回滚到匹配版本。

### 回滚

保持数据根不变，在干净代码目录显式切回已验收的旧 tag（例如 `stable-2026-12-30` 或团队确认的前一稳定标签），再核对 `--version` 与 `doctor`。不执行 `git reset --hard`，不删除新产生的 runs；回滚只切换代码版本，不覆盖私有配置/凭据。

## 快速开始

先完成上面的环境变量设置和数据根配置。公共示例默认只启用 `claude`、`codex`、`agy`、`opencode` 四路；按本机授权情况编辑 `$ARENA_DATA_ROOT/config/agents.local.json`，不要把密钥写入仓库。需要 Grok、Pi、StepCode 时，在本地配置中显式添加并填写本机已授权的 CLI/模型/强度。

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" --version
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --root "$ARENA_DATA_ROOT"
python3 "$ARENA_CODE_ROOT/scripts/arena.py" preflight \
  --config "$ARENA_DATA_ROOT/config/agents.local.json" \
  --root "$ARENA_DATA_ROOT"
```

```powershell
python "$env:ARENA_CODE_ROOT\scripts\arena.py" --version
python "$env:ARENA_CODE_ROOT\scripts\arena.py" doctor --root "$env:ARENA_DATA_ROOT"
python "$env:ARENA_CODE_ROOT\scripts\arena.py" preflight `
  --config "$env:ARENA_DATA_ROOT\config\agents.local.json" `
  --root "$env:ARENA_DATA_ROOT"
```

`preflight` 默认只读；只有用户明确授权后才使用 `--repair`，不要自动改动全局模型配置。配置优先级为 `--config`/授权 config_ref > 环境变量 `ARENA_CONFIG` > `$ARENA_DATA_ROOT/config/agents.local.json` > 安全默认。

### 自然语言示例（交给支持该 Skill 的 Host）

- **发现型审计/研究**：
  > 启动赛马，对这份合成或脱敏资料做风险识别与问题发现，保留经证据核验的独特发现，争议和待核实事项单列。
  发现型 Document 任务在已批准配置或 Task Pack 中设置 `delivery_strategy: "fusion"`（或在交付时显式传 `deliver --delivery-strategy fusion`），才启用融合交付；普通/互斥任务保持 `winner`。
- **普通文档或互斥决策**：
  > 启动赛马，用 `race`/`Standard` 比较这份文档的独立结果，核验证据后交付胜出者。

### CLI 最小示例

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" start \
  --task /path/to/TASK.md \
  --input /path/to/input \
  --workspace-type Document \
  --strategy race \
  --review-depth Standard \
  --config "$ARENA_DATA_ROOT/config/agents.local.json" \
  --root "$ARENA_DATA_ROOT"

python3 "$ARENA_CODE_ROOT/scripts/arena.py" wait <run_id> --timeout 1800 --root "$ARENA_DATA_ROOT"
```

Windows 使用 `python` 和仓库根脚本绝对路径。自助 Web 工作台仅在 loopback 提供本地页面：

```bash
python3 "$ARENA_CODE_ROOT/scripts/arena.py" web --root "$ARENA_DATA_ROOT"
```

## 代码根与数据根

| 名称 | 内容 | 更新方式 |
|---|---|---|
| `ARENA_CODE_ROOT` | 完整仓库/根 Skill 包：`SKILL.md`、`scripts/`、`schemas/`、`packs/`、`skills/`、文档与测试 | CC Switch 整包更新或 Git 显式更新 |
| `ARENA_DATA_ROOT` | 独立私有可写目录：`runs/`、catalog/index、备份、Web handles、`config/agents.local.json` | 用户管理；升级代码时不替换、不删除 |

运行命令请始终显式传 `--root "$ARENA_DATA_ROOT"`；不要依赖从当前目录猜测路径，也不要把数据根放进代码仓库。

## 文档

- [使用说明](docs/usage.md)（路径与命令示例）
- [设计规范](docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md)
- [实施计划](docs/superpowers/plans/2026-12-01-universal-agent-arena.md)
- [运行时与 Orca 兼容性研究](docs/research/runtime-and-orca-compatibility.md)
- [历史 V3 发布说明](RELEASE_NOTES.md)（历史记录，不代表当前最新稳定基线）

Owner: [hg199074jin](https://github.com/hg199074jin) · License: TBD
