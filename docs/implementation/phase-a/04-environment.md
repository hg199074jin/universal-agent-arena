# 04 开发环境与运行指南

## 环境前提与安全

Mac/Windows（PowerShell 与 Git Bash）；Python 3（具体最低版本由 A01 实测并在 README/CI 固定）、Git、现有 CLI（claude/codex/agy/opencode，可部分可用但如实记录）、用户现有 ZCode/Skill。基础 V1 使用 Python 标准库 + Git；当前仓库无 pyproject/requirements、前端 package.json、现有 CI 工作流，不能声称已有 npm/pytest/ruff 命令。新 Web 可选依赖与 Node 仅在开发/构建需要，版本锁定并由用户授权安装；终端用户应能运行打包静态资源，无需 Node。不得安装 Docker、全局 npm 包或修改 CLI/Magpie；检查现有工具，缺失登记阻断/申请。

## 已有命令（基线真实存在）

从仓库根目录操作，使用本机有效 Python 命令。以下为 shell 示例，替换路径；不要直接复制尖括号。先看 git status，若有未提交变更不 stash/reset；使用独立 worktree。

```bash
git status --short
git rev-parse HEAD
git fetch origin main
git worktree add -b feat/v1.5-phase-a ../arena-v15 origin/main
cd ../arena-v15
python3 --version
git --version
python3 scripts/arena.py --help
PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -v
```

Windows PowerShell（同样从目标 worktree 根目录）：
```powershell
python --version
git --version
python scripts/arena.py --help
$env:PYTHONPATH = "scripts"
python -m unittest discover -s tests -t . -v
if ($LASTEXITCODE -ne 0) { throw "baseline failed" }
Remove-Item Env:PYTHONPATH
```
Git Bash 用 PYTHONPATH=scripts python -m unittest discover -s tests -t . -v。执行前检查本地分支是否已存在；存在则读取进度并续作，不重复创建或覆盖。命令只示范，不要求用绝对目录写死。

单模块：在上述 PYTHONPATH 下运行 python -m unittest tests.unit.test_results tests.unit.test_scheduler tests.integration.test_runner -v（Mac 可用 python3）。原集成测试创建 tempfile 与 fake_agent，不需要真实 provider。当前 V1 preflight 可能实际修改持久化设置，A01 不直接以真实 config 调用 repair；先读源码，在临时 CODEX_HOME/CLAUDE_CONFIG_DIR/OPENCODE_CONFIG_DIR 等环境测试（agy 等路径须按源码另行隔离）。不得把生产配置复制入公共 repo。

V1 真实任务（只在经授权的合成资料、已有模型配置上执行；先完成 A02 默认只读修复前，不直接启动含 model_expectations 自动修复风险的真实配置）：
```bash
python3 scripts/arena.py start --task tests/fixtures/sample-documents-task.md --input tests/fixtures/sample-documents --workspace-type Document --config config/agents.local.json --root .
python3 scripts/arena.py status RUN_ID --root .
python3 scripts/arena.py wait RUN_ID --timeout 900 --root .
python3 scripts/arena.py verify RUN_ID --slot A --finding FINDING_ID --root .
python3 scripts/arena.py freeze RUN_ID --verdict runs/RUN_ID/judge/verdict.md --scorecard runs/RUN_ID/judge/scorecard.json --root .
python3 scripts/arena.py reveal RUN_ID --root .
# 必要时整场取消：
python3 scripts/arena.py cancel RUN_ID --root .
```
RUN_ID/FINDING_ID 按实际返回替换。freeze 前由独立裁判依据现有 SKILL.md 建 baseline、读取匿名 packet、写 verdict/scorecard（不能自己伪造）。wait timeout 不取消。Build 将 tests/fixtures/sample-git-repo 复制至临时目录，git init/add/commit（用临时 repo 局部 git -c user.name=... -c user.email=... commit，勿改 global），保持 clean HEAD；按现有 config 的 acceptance_argv 指向可信 acceptance/check.py，使用本机 Python 可执行路径。不要在主仓库目录执行 Build 验收或改验收夹具以凑通过。

## Phase A 拟新增命令（先实现后使用）

接口名称以 06 为实施契约，实际命令须用 --help 自证：
```bash
python3 scripts/arena.py doctor --root .
python3 scripts/arena.py web --root . --host 127.0.0.1 --port 0
python3 scripts/arena.py cancel RUN_ID --slot D --root .
python3 scripts/arena.py replay RUN_ID --slot D --root .
python3 scripts/arena.py doctor --rebuild-index --root .
```
web --host 非 loopback 拒绝，port 0 自动分配并输出授权打开方式；不依赖 Web 常驻才启动 CLI。doctor 默认只读，重建属于明确操作；不自动修复全局模型。实际新增 CLI 参数/exit code 见 06；如果 PoC 证明不兼容，保留原命令并记录最小修订。

## Web 开发构建（拟新增，需 A04/A05 落地）

建议本地 venv（不使用全局 pip），Web extra/锁文件和前端 package-lock.json 在实现时提交。以下是目标工作流而非当前可运行命令：python -m venv .venv；用 .venv/bin/python（Windows .venv/Scripts/python.exe）执行 python -m pip install -e ".[web]"（仅在新 pyproject 存在且获授权）；cd web 后 npm ci / npm run lint / npm run typecheck / npm run test / npm run build（脚本由 A05 实现并在 README 确定）。不锁死具体版本，PoC 后记录 Python/Node/npm、依赖哈希、license、可选安装和 clean build。无安装授权/离线缺依赖则继续无依赖 PoC，相关 gate 标阻断。最终用户使用预构建前端，不要求 npm。

## 常见环境问题

- Windows command shim .cmd、无 shebang、Unicode/长路径；先读 process.py 与 adapter 测试，不直接将 POSIX signals 搬过去。
- Windows 权威日志数据文件不能直接锁；索引关闭连接再删 WAL/SHM。
- agy 只在已信任工作区运行，权限拒绝标 BLOCKED；不自动信任目录。
- CLI 不存在、订阅失效/限流、model observation 缺失：记录真实错误，不安装、换 provider 或自动重发。
- 临时源目录/运行数据需独立，.gitignore 检查 runs、config/agents.local.json、缓存、.venv；发现敏感文件禁止 push。
- 当前仅历史 Mac 两模式、Windows Document 记录；实际 B09 以本机证据为准，不声称 Linux 通过。
