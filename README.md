# Universal Agent Arena · 通用 Agent 赛马场

一个本地、可复核的多 CLI Agent 赛马与证据评审运行器：把同一份任务交给多个独立 CLI Agent 完成，冻结原始产出，再由调用方 Agent/Host 匿名复核、核验证据并形成可追溯交付。

本仓库根目录自带 `SKILL.md`，可作为完整 Skill 包交给 CC Switch 安装、检查和更新；也可通过 Git 克隆受控更新。运行器业务代码与私有数据根（历史 runs、配置、备份等）分离，升级代码不会替换用户数据。

An on-demand, local multi-CLI arena: independent agents execute the same task, artifacts are frozen, evidence is verified anonymously, and the host produces a traceable delivery. The repository root is a complete installable Skill package; operational data stays in a separate private data root.

## 版本与分发基线

- **历史冻结 core 基线**：标签 `stable-2026-12-30`（commit `d48580b19426380973e7f55948a7e870a9dba365`，Git tree `824b9e08197c3b57f0070331de7b22ffbe9bb15e`），运行器版本 `3.0.0`。该 tag 为旧嵌套 Skill 布局，**根目录没有 `SKILL.md`**；不得移动或覆盖。
- **新根级完整分发包**：运行器版本 `3.1.1`（`scripts/arena/version.py`）。根 `SKILL.md` 让 CC Switch 将完整仓库作为单个 Skill 包安装/更新。正式发布状态及对应标签以 [GitHub Releases](https://github.com/hg199074jin/universal-agent-arena/releases) 为准。
- 历史标签 `v3.0.0` 同样保留不动；后续版本不得移动或覆盖既有稳定标签。
- 未验收的分支不是正式版本；固定版本前核对其实际 tag 与发布说明。

Windows 与 macOS 已有实际入口、合成/定向验证证据；真实新会话自动加载与真实业务效果仍待自然使用验证。V3 时期的历史认证材料不能替代当前版本的验证结论，也不能据此宣称所有平台、所有 Host 或所有模型都已实测通过。

## 核心能力与边界

- **调用方（Host）**：任意支持 Skill 的 Agent/Host，或直接使用 CLI；不绑定 ZCode。
- **已注册 Worker 适配器（以当前源码为准）**：`claude`（Claude Code）、`codex`（Codex）、`agy`（Antigravity）、`opencode`（OpenCode）、`grok`（Grok）、`pi`（Pi）、`stepcode`（StepCode）。公开示例 `config/agents.example.json` 只默认启用 `claude`、`codex`、`agy`、`opencode`；其他适配器需在本地配置显式启用并提供本机已授权的 CLI。ZCode 不是通用 runner 的内置 Worker。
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

## 安装前准备：双根与私有数据目录（两条路线共用）

所有安装方式都使用两个根：

- `ARENA_CODE_ROOT`：实际完整包目录，必须包含根 `SKILL.md`、`scripts/arena.py`、`schemas/` 与 `packs/`。它来自实际 CC Switch 安装目录（见下节如何解析真实路径）或实际 Git clone；**不要猜默认目录，也不要照抄示例路径**。
- `ARENA_DATA_ROOT`：独立的私有可写目录，保存 `runs/`、catalog/index、备份、Web handles 和本地 `config/agents.local.json`。**不要**把 runs、私有配置、Token/凭据、日志或其他有状态文件写进代码根或 CC Switch 管理的 Skill 目录。

先在路由对应的安装/克隆步骤中得到实际 `ARENA_CODE_ROOT`，再设置 `ARENA_DATA_ROOT` 并按下面片段初始化。把解析后的显式路径保存到项目/Host 配置或 shell profile 中复用，不要依赖当前目录推断。

```bash
# macOS / Linux：把示例值替换为实际代码根与想使用的数据根
export ARENA_CODE_ROOT="/actual/path/to/universal-agent-arena"
export ARENA_DATA_ROOT="$HOME/arena-data"
test -f "$ARENA_CODE_ROOT/SKILL.md" || { echo "not a full root-package install"; exit 1; }
python3 - "$ARENA_CODE_ROOT" "$ARENA_DATA_ROOT" <<'PY' || exit 1
import os, sys
code, data = (os.path.realpath(p) for p in sys.argv[1:3])
if os.path.commonpath([code, data]) in (code, data):
    raise SystemExit("ARENA_CODE_ROOT and ARENA_DATA_ROOT must not overlap")
print("code_root =", code)
print("data_root =", data)
PY
mkdir -p "$ARENA_DATA_ROOT/config" || exit 1
if [ ! -e "$ARENA_DATA_ROOT/config/agents.local.json" ]; then
  cp "$ARENA_CODE_ROOT/config/agents.example.json" "$ARENA_DATA_ROOT/config/agents.local.json" || exit 1
else
  echo "existing agents.local.json preserved"
fi
```

```powershell
# Windows PowerShell：把示例值替换为实际代码根与想使用的数据根
$env:ARENA_CODE_ROOT = "D:\Agent\universal-agent-arena"
$env:ARENA_DATA_ROOT = "D:\ArenaData"
if (-not (Test-Path "$env:ARENA_CODE_ROOT\SKILL.md")) { throw "not a full root-package install" }
$paths = @(python -c "import os,sys; print(os.path.realpath(sys.argv[1])); print(os.path.realpath(sys.argv[2]))" $env:ARENA_CODE_ROOT $env:ARENA_DATA_ROOT)
if ($LASTEXITCODE -ne 0 -or $paths.Count -ne 2) { throw "Cannot resolve code/data roots" }
$codeReal = $paths[0].Trim().TrimEnd('\')
$dataReal = $paths[1].Trim().TrimEnd('\')
if ($dataReal -ieq $codeReal -or $dataReal.StartsWith($codeReal + '\', [System.StringComparison]::OrdinalIgnoreCase) -or $codeReal.StartsWith($dataReal + '\', [System.StringComparison]::OrdinalIgnoreCase)) { throw "ARENA_CODE_ROOT and ARENA_DATA_ROOT must not overlap" }
New-Item -ItemType Directory -Force "$env:ARENA_DATA_ROOT\config" -ErrorAction Stop | Out-Null
if (Test-Path "$env:ARENA_DATA_ROOT\config\agents.local.json") {
  Write-Output "existing agents.local.json preserved"
} else {
  Copy-Item "$env:ARENA_CODE_ROOT\config\agents.example.json" "$env:ARENA_DATA_ROOT\config\agents.local.json" -ErrorAction Stop
}
```

真实路径解析（`realpath`）与重叠检查必须在创建数据目录、复制配置之前成功；代码根与数据根不能相同或互相包含，包括符号链接/Junction 解析后的真实目标。上述复制只在目标配置不存在时执行，绝不覆盖既有配置。需要 Grok、Pi、StepCode 或其他模型/命令设置时，在本地 `agents.local.json` 中显式配置并只启用本机已授权 CLI；不要在代码仓库中保存密钥。

Host 调用时把两个根明确传入：Skill 指令使用根 `SKILL.md` 中的 `ARENA_CODE_ROOT` / `ARENA_DATA_ROOT` 契约；CLI 调用使用 `$ARENA_CODE_ROOT/scripts/arena.py` 并通过 `--root "$ARENA_DATA_ROOT"` 指定数据根。无法确认根路径时停止并请求用户提供，不要回退到旧全局 runner。

## 更新、迁移、卸载、回滚前门禁（CC Switch 与 Git 共用）

任何 CC Switch 更新/迁移/卸载/回滚，或 Git 更新/回滚，开始前必须：

1. 确认没有运行中的 Arena worker/任务（等待活跃 run 完成，或停止新任务）；无法确认时停止操作。
2. 备份有状态内容（私有配置、runs、历史输出）。若旧版本把状态保存在即将被替换/卸载的目录内，先把它复制/迁移到安全的外部目录并验证可读，再继续；**不能把 CC Switch 自动备份当作唯一保护**。
3. 变更后核对运行器 `--version`，并用同一个外部数据根执行只读 `doctor`。若旧版本不能读取较新的 run 数据，保留新数据与备份，按兼容版本回滚或停止，不要重写/删除历史 run。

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
3. 按下一节从实际安装入口解析 `ARENA_CODE_ROOT`，再完成上面的双根与私有数据目录初始化。**不要为了运行后续命令再额外 clone 一份仓库，也不要覆盖已有 `agents.local.json`。**
4. 执行上面的停写门禁后，在“已安装”页使用“检查更新 / 更新”。建议采用 **notify-only** 更新策略：提示有新版本后由使用者确认，不静默强制更新。
5. 更新后核对 `--version`，再对同一个外部数据根执行只读 `doctor`；不要把历史 runs 移动到新代码目录。

### 确定 CC Switch 实际已安装代码根

CC Switch 有主副本（SSOT）与 Host 同步目录，具体路径取决于本机设置以及使用软链接、Junction 还是复制同步；**不要猜默认路径**。先确认实际启用的 Skill 目录，再解析链接真实目标：

```bash
# macOS / Linux：Host 技能目录按实际 Host 调整；例如 DSH
python3 -c "import os,sys; print(os.path.realpath(sys.argv[1]))" "$HOME/.dsh/skills/universal-agent-arena"
```

```powershell
# Windows PowerShell：Host 技能目录按实际 Host 调整；例如 DSH
python -c "import os,sys; print(os.path.realpath(sys.argv[1]))" "$env:USERPROFILE\.dsh\skills\universal-agent-arena"
```

确认解析后的目录确实包含 `SKILL.md` 和 `scripts/arena.py`，把该路径设为 `ARENA_CODE_ROOT` 并保存复用。若 Host 采用复制同步而不是链接，应使用实际 Host 读取的那份完整包目录；若是软链接/Junction，解析到共享主副本。不要使用不存在的猜测路径，也不要在 CC Switch 管理的副本内执行 `git pull`。如果该目录未包含根 `SKILL.md`，说明它仍是旧嵌套 Skill 或未完成完整根包安装，先按“旧嵌套版的迁移”处理。

### 旧嵌套版的迁移

旧版本只有嵌套路径 `skills/universal-agent-arena/SKILL.md`，不含完整代码根。加入根级 `SKILL.md` 后，CC Switch 把仓库根目录当完整根包发现；安装目录名仍取路径最后一段 `universal-agent-arena`。旧安装目录名相同且来源仓库相同，通常会被 CC Switch 识别为同一仓库的既有安装：**检查更新**会按远端新的根包内容哈希比较，确认更新后先备份旧目录，再用完整根包替换旧目录。

迁移前先执行上面的停写门禁，并检查旧安装是否把私有配置、runs 或历史输出放在将被替换/卸载的目录内；若有，先迁出/复制并验证到独立外部数据根，再继续。可逆迁移步骤：

1. 确认旧 `universal-agent-arena` 的本地安装/备份位置；CC Switch 的更新与卸载会写入 `~/.cc-switch/skill-backups/`，但这不能替代第 2 步的手工/独立备份。
2. 在 CC Switch 添加/刷新本仓库后，对已安装的 `universal-agent-arena` 点“检查更新”；若显示可更新，确认后让 CC Switch 备份并替换为根级完整包。
3. 若未出现可更新项或出现目录冲突，先卸载旧 `universal-agent-arena`（保留自动备份），再从“仓库”安装新的根级完整包；不要手工往旧嵌套目录只补一个 `SKILL.md` 或只复制运行器的零散文件。
4. 检查各 Host 技能目录，确保同一 Host 只启用一份 `universal-agent-arena`。旧版若为手工复制/软链接，先备份/移出旧目录再改用 CC Switch 根包或下面的 Git 入口；不要让 CC Switch 与 Git 同时覆盖同一目录。
5. 更新/迁移后按“确定 CC Switch 实际已安装代码根”重新解析 `ARENA_CODE_ROOT`（路径可能随迁移变化），核对 `--version` 与 `doctor`。

### CC Switch 回滚与备份

使用 CC Switch 自己的备份/恢复能力回滚，**不要对 CC Switch 管理副本执行 Git 命令**。恢复旧版本前同样执行停写门禁；若恢复的是根包出现前的旧嵌套版本，确认 Host 入口实际解析到旧嵌套的 `skills/universal-agent-arena/SKILL.md`，并确认旧 runner 能读取当前外部数据根/备份；若不能确认兼容性，保留新数据和备份并停止，不要覆盖运行数据。

## 安装与更新（备用/受控：Git 完整仓库）

CC Switch 负责 Skill 内容更新；Git 路径把整个代码仓库作为完整安装源，适合需要锁定 commit/标签、审计变更或离线回滚的用户。**同一个 Host 的同一个 Skill 目录不要同时交给 CC Switch 和 Git 两套管理器覆盖。**

### 首次安装

**新用户的根级入口必须来自实际包含根 `SKILL.md` 的已验收 `main`，或首个实际发布的完整根包正式 Release tag。** `stable-2026-12-30` 与 `v3.0.0` 是根包出现前的旧标签（仅含嵌套 Skill），不能用于根包首次安装。跟踪已验收的 `main` 可获得后续更新；若要锁定正式版本，先核对 [Releases](https://github.com/hg199074jin/universal-agent-arena/releases) 中实际存在的根包标签，再显式切换该 tag。

```bash
git clone https://github.com/hg199074jin/universal-agent-arena.git /path/to/arena-code
cd /path/to/arena-code
export ARENA_CODE_ROOT="$(pwd -P)"
test -f "$ARENA_CODE_ROOT/SKILL.md" || { echo "this revision lacks root SKILL.md; do not use old stable tag"; exit 1; }
git rev-parse HEAD
python3 "$ARENA_CODE_ROOT/scripts/arena.py" --version
```

```powershell
git clone https://github.com/hg199074jin/universal-agent-arena.git D:\Agent\universal-agent-arena
Set-Location D:\Agent\universal-agent-arena
$env:ARENA_CODE_ROOT = (Resolve-Path .).Path
if (-not (Test-Path "$env:ARENA_CODE_ROOT\SKILL.md")) { throw "this revision lacks root SKILL.md; do not use old stable tag" }
git rev-parse HEAD
python "$env:ARENA_CODE_ROOT\scripts\arena.py" --version
```

完成 clone 后回到上面的共享初始化步骤，设置实际 `ARENA_DATA_ROOT`、验证两个真实路径不重叠，并仅在配置不存在时复制 example；不要另外 clone 一份或覆盖已有配置。本节示例的含义是“clone 到明确路径 / 使用实际 checkout 计算 `ARENA_CODE_ROOT`”，不要把文档示例路径当成实际 clone 路径；如果实际路径不同，请用真实路径覆盖变量后再继续。

如果希望 Host 从用户技能目录发现本仓库根 Skill，可把技能入口改为指向**已确认包含根 `SKILL.md` 的完整仓库根**（而不是只复制 `SKILL.md`）：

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

先执行上面的停写门禁，再确认代码工作区干净且分支没有分歧：

```bash
git -C "$ARENA_CODE_ROOT" status --porcelain   # 必须为空；非空则停
git -C "$ARENA_CODE_ROOT" branch --show-current
git -C "$ARENA_CODE_ROOT" fetch origin --tags
git -C "$ARENA_CODE_ROOT" pull --ff-only        # 仅适用于跟踪已验收 main 的干净 clone
git -C "$ARENA_CODE_ROOT" rev-parse HEAD
python3 "$ARENA_CODE_ROOT/scripts/arena.py" --version
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --root "$ARENA_DATA_ROOT"
```

- 如果 clone 处于冻结 tag / detached HEAD，不要执行盲目 `git pull`；先核对已验收且实际包含根 `SKILL.md` 的新版本/正式 Release tag，再在干净工作区显式切换到该 tag，切换后检查 `SKILL.md` 存在再运行。
- 如工作区有修改、当前分支与远端分歧、合并非 fast-forward，或存在运行中任务，停止并保留现状；不要用 `git reset --hard`、强拉或删除运行数据。
- 代码更新不代替数据备份；`ARENA_DATA_ROOT` 中的私有配置与 runs 独立保留。不要手动重写或删除历史 run 来“修复兼容性”；如旧代码不能读取新数据，保留新数据并回滚到匹配版本。

### 回滚

优先回滚到最近一个实际包含根 `SKILL.md` 的已验收/正式 Release 版本，保持外部数据根不变，并在干净代码目录显式切换：

```bash
test -f "$ARENA_CODE_ROOT/SKILL.md" || echo "target lacks root SKILL.md: see legacy rollback below"
git -C "$ARENA_CODE_ROOT" switch --detach <root-skill-release-tag>
test -f "$ARENA_CODE_ROOT/SKILL.md" || { echo "target tag lacks root SKILL.md"; exit 1; }
python3 "$ARENA_CODE_ROOT/scripts/arena.py" --version
python3 "$ARENA_CODE_ROOT/scripts/arena.py" doctor --root "$ARENA_DATA_ROOT"
```

**回滚到根包出现前的历史版本（如 `stable-2026-12-30` 或 `v3.0.0`）**：这些 tag 没有根 `SKILL.md`，只有 `skills/universal-agent-arena/SKILL.md`。此时仅切 tag 不够，必须同时把 Host 的 Skill 入口从“指向仓库根”的软链接/Junction 改指 `<ARENA_CODE_ROOT>/skills/universal-agent-arena`（旧嵌套 Skill），或恢复旧嵌套安装的备份；否则根入口无法加载。还需确认旧 runner 与当前外部数据根的兼容性，保留数据与备份；若不能确认，停止回滚并保留根包版本。不要执行 `git reset --hard`，不要删除新产生的 runs。

## 快速开始

先完成上面的双根初始化与环境变量设置。公共示例默认只启用 `claude`、`codex`、`agy`、`opencode` 四路；按本机授权情况编辑 `$ARENA_DATA_ROOT/config/agents.local.json`，不要把密钥写入仓库。需要 Grok、Pi、StepCode 时，在本地配置中显式添加并填写本机已授权的 CLI/模型/强度。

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

运行命令请始终显式传 `--root "$ARENA_DATA_ROOT"`；不要依赖从当前目录猜测路径。先解析符号链接/Junction 的真实目标，确保数据根不等于且不位于可替换代码包内。

## 文档

- [使用说明](docs/usage.md)（路径与命令示例）
- [设计规范](docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md)
- [实施计划](docs/superpowers/plans/2026-12-01-universal-agent-arena.md)
- [运行时与 Orca 兼容性研究](docs/research/runtime-and-orca-compatibility.md)
- [历史 V3 发布说明](RELEASE_NOTES.md)（历史记录，不代表当前最新稳定基线）

Owner: [hg199074jin](https://github.com/hg199074jin) · License: [MIT](LICENSE)
