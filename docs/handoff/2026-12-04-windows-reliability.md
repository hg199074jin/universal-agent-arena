# 交接说明：四 Worker 交付修复（Windows 排查，2026-12-04）

本文给**家中 Mac 上正在进行的改造**做参考。修改已推送到 `main`，并打了一个只指向本批修复的分支指针：

- 分支：`windows-reliability-20261204`（指向 commit `625637c`）
- 提交：`625637c` 五个缺陷修复；`1860c2c` runner 子进程强制 UTF-8（独立提交，可单独回退）

## 一、这批改动解决什么

Windows 上四人赛马连续失败，真机定位到五个缺陷，其中三个会让 worker 永远交不出结果。每个都做过对照实验（复现 → 修复 → 验证），不是推测。

| # | 缺陷 | 触发平台 | 修复位置 |
|---|---|---|---|
| 1 | `mkdir(mode=0o700)` / `tempfile.mkdtemp` 在 Windows 写入商业 DACL，排除 sandbox 主体与当前用户：codex 写不了 `output/`，runner 读不了 codex 写的 `result.json` | Windows | `workspaces.py`（`_private_mkdir` / `_grant_current_user`） |
| 2 | `opencode_worker` 用裸名 `opencode` 启动，CreateProcess 只补 `.exe`，找不到 `.cmd` 垫片 → `WinError 2`，opencode **从未成功过** | Windows | `adapters/opencode.py`、`opencode_worker.py` |
| 3 | agy 的认证错误写在信封 `error` 字段，解析器只看 `response` → 误判 FAILED | 跨平台 | `adapters/agy.py` |
| 4 | 单个 worker 的 `FREEZE_FAILED` 触发 run-wide 完整性否决，作废全部候选 | 跨平台 | `results.py` |
| 5 | PowerShell 写的 `result.json` 带 UTF-8 BOM，`json.loads` 失败 | 跨平台 | `results.py`、`judge_packet.py`（`utf-8-sig`） |

验收：129 单元测试全绿；Windows 11 上四人满编 Document 赛马达到 **4/4 有效候选**（`READY_FOR_JUDGE`，`partial_quorum=false`）。

## 二、对 macOS/POSIX 的影响（合并前请先读这一节）

**POSIX 代码路径没有改语义**，但有三处是**跨平台的行为变更**，Mac 侧的改造若触及同区域需要对齐：

1. `results.py`：完整性否决从"任何事件"改为"仅 run-scoped 事件（无 `worker` 字段）"。**这是行为变更**——单个 worker 冻结失败不再连坐全场。若 Mac 侧已重写 `finalize_results`，请以 Mac 版本为准并保留这条规则。
2. `adapters/agy.py`：`denied_actions` 非空且 agy 自报 SUCCESS 时，判为 `SUCCESS` + `permission_denied_recovered`（与 opencode 一致）；只有 ERROR/WAITING 才 BLOCKED。**行为变更**。
3. `utf-8-sig` 读取：无损，两端都建议保留。

**平台分派保持不变**：所有 Windows 专属逻辑都在 `os.name == "nt"` 分支内：

- `workspaces.py`：POSIX 仍用 `mkdir(mode=0o700)`；只有 nt 才跳过 mode 并 `icacls /grant:r`。
- `adapters/opencode.py`：`--opencode-bin` 始终传 `command_for()`，POSIX 上 `shutil.which` 不改变原行为。
- `opencode_worker.py`：仅在 nt 下补 `shutil.which` 解析。

另外：**没有**给 codex 加 `windows.sandbox="unelevated"` 覆盖。实测表明只要目录 ACL 正确，默认 elevated 沙箱产出的文件父进程也能读，因此不必削弱隔离——Mac 侧无需关心这条。

## 三、合并建议

Mac 上若在长期改造分支：

```bash
git fetch origin
git merge origin/main            # 或只合这批：git merge origin/windows-reliability-20261204
git log --oneline -3             # 确认 1860c2c / 625637c 进入
PYTHONPATH=scripts python3 -m unittest discover -s tests   # macOS 用 python3
```

只想挑单个修复时，`625637c` 是一次性提交，可整体 cherry-pick；`1860c2c` 独立可弃。

**预期冲突热点**（Mac 升级最可能同时改到的）：

- `scripts/arena/workspaces.py`：`_new_workspace_root` / prepare 流程
- `scripts/arena/results.py`：`finalize_results`
- `scripts/arena/adapters/{agy,opencode}.py`、`opencode_worker.py`
- `scripts/arena/judge_packet.py`：读取 result.json 的位置
- `tests/unit/{test_workspaces,test_adapters,test_regression_edges}.py`

冲突处理原则：**POSIX 语义以 Mac 版本为准，Windows 分支/ACL 授权逻辑必须保留**（它是 `os.name == "nt"` 内的增量，不会干扰 macOS 行为）。

## 四、Mac 侧验收清单

- [ ] `PYTHONPATH=scripts python3 -m unittest discover -s tests`：应 128 通过、1 跳过（跳过的仅是 Windows 专属 ACL 回归测试；Windows 上则是 126 通过、3 跳过）
- [ ] 一场 Document 赛马：`wait` 结束状态应为 `AWAITING_JUDGE`，`quorum.status == READY_FOR_JUDGE`
- [ ] 若 agy 报 `BLOCKED / authentication_required`：先在终端交互运行一次 `agy` 完成登录（headless 无法完成 OAuth）
- [ ] 检查 worker 的 `verification_status`：Document 模式为 `NOT_VERIFIED` 属正常（未配置 `acceptance_argv`）

## 五、仍未验证/未实现

- **Build 模式**：需要干净 Git 仓库 + `acceptance_argv`，本批修复未在 Build 上实测。
- Track 题库、Deep 评审：V1 仍未实现（Deep 会被显式拒绝）。

## 六、本批未提交的内容

- `config/agents.local.json`：本机四 CLI 的模型/强度与 `model_expectations`，已 gitignore，**不应进仓库**。
- 相关设计：模型预检（`preflight.py` + `model_expectations`）见 `c21fa6d` 与 `docs/usage.md` 的"模型与思考强度"一节，Mac 侧如无本地配置文件可不启用。

## 七、`feat/arena-v3-program` 现状核查（2026-12-04 核对）

已逐项检查该分支源码：**五个缺陷一个都没修**。其中第 3、4、5 条**在 macOS 上同样会犯**，升级分支必须采纳；第 1、2 条只在 Windows 触发。

| # | v3 分支位置 | 现状 | 建议改法 |
|---|---|---|---|
| 1 | `workspaces.py:233/235/237-238/274/286/379` | 仍是 `mkdir(mode=0o700)` 与 `mkdtemp` | 抽 `_private_mkdir()`：`os.name=="nt"` 时 `mkdir()` 不带 mode 并 `icacls /grant:r USER:(OI)(CI)F`；POSIX 保持 `mode=0o700`。`mkdtemp` 之后在 nt 下补授权 |
| 2 | `adapters/opencode.py:50`（仅 `config.agents[...].command` 存在时才传 `--opencode-bin`）；`opencode_worker.py:34` 默认 `"opencode"` | 裸名启动，Windows `WinError 2` | 适配器始终传 `self.command_for(config)`；worker 内在 `os.name=="nt"` 时 `shutil.which()` 兜底 |
| 3 | `adapters/agy.py:82-92`（**macOS 也犯**） | 认证错误在信封 `error` 字段，只看 `response` → 误判 FAILED；且 `denied` 一律 BLOCKED | 把 `error`/`finished_reason` 并入关键词检测 → `BLOCKED/authentication_required`；`denied` 且 `raw_status=="SUCCESS"` 时判 `SUCCESS` + `permission_denied_recovered` |
| 4 | `results.py:211`（**macOS 也犯**） | `integrity_failed = bool(manifest["integrity_events"])`，单个 worker 冻结失败连坐全场 | 改为仅 run-scoped 否决：`any("worker" not in e for e in events)`；worker 级失败已由 `verification_status` 单独排除 |
| 5 | `results.py` 解析 `result.json` 处、`judge_packet.py` 读取候选结果处（**macOS 也犯**） | 无 BOM 容忍 | 读取改 `encoding="utf-8-sig"` |

**给 v3 的推荐顺序**：先 `git merge origin/main`（拿到本批修复与规划文档），若 `runner.py`/`results.py` 冲突过大，则保留 v3 的结构、按上表把语义逐条手工移植——**不要因为冲突回退这五条**，它们都有真机复现证据。

v3 分支新增的 `adapters/http_api.py`、`runner.py` 的 1138 行改造与本批修复无冲突点（本批只动结果解析、目录创建、进程启动参数三处边角）。
