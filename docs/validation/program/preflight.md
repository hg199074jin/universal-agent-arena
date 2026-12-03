# A01.2 程序环境预检（Program Preflight）

日期：2026-12-03 · worktree：`/Volumes/ORICO/Projects/universal-agent-arena-v3-program` · 分支 `feat/arena-v3-program` @ `a393ec9`

## 本机环境（实测）

| 项 | 值 | 影响 |
|---|---|---|
| OS | macOS 26.6.2, arm64 | Mac 侧 E2E（T30）可执行 |
| Python | 3.15.2 | 标准库实现（T09–T16 事件/锁/SQLite 全标准库） |
| Git | 2.56.1 | Build 工作区/快照可用 |
| Node/npm | **缺失** | A05 Web 前端 npm lint/typecheck/test/build 链路本机不可执行；按环境文档：无安装授权则继续无依赖 PoC，相关 gate 标阻断；最终用户使用预构建前端，A05 三页先用无构建链交付并把 npm 质量门记录为待补（不冒充通过） |
| pyproject/锁文件 | 不存在 | A04/A05 落地时创建（需记录依赖哈希/license；不锁死版本） |
| Windows 环境 | **无** | T31（Windows 真机 Build+进程/锁/重建/认证）BLOCKED，不降标准；POSIX 侧按接口隔离实现并以单元测试覆盖 Windows 分支 |
| 四 CLI | 本机既有（Claude Code 2.1.327 / Codex 0.170.0 / Agy 1.5.21 / OpenCode 2.2.1，历史快照） | T30 复跑前重新只读核验版本与配置；不安装、不换 provider |
| runs/ | gitignored，私有，不上传 | 证据以脱敏结论入 evidence-index.md |

## 平台能力矩阵（B09 按实测记录；T09/T14 已拆 Mac/Win 子项）

| 平台 | Document | Build | 事件日志/锁 | Web | 判定 |
|---|---|---|---|---|---|
| macOS（本机） | TBD（T30 复跑） | TBD（T30 复跑） | 可实施+双进程验证（T09-Mac/T14-Mac） | 可实施（无构建链，T25–T28） | 待 Gate A |
| Windows | 历史 E2E 记录（未复跑） | **BLOCKED（无环境，T31）** | 接口隔离+单测覆盖，real-machine 待补（T09-Win/T14-Win BLOCKED） | 同左 | T31 BLOCKED |
| Linux | 不声称通过 | 不声称通过 | 不声称通过 | 不适用 | 范围外 |

## B09 裁定

- Mac：T30 在 A06 用合成 Document+Build 真机复跑四 CLI；历史两场（4/4）仅作历史证据。
- Windows：现阶段 BLOCKED；实现不降级，real-machine 项保持阻断直至用户提供环境。
- 不因 Mac 可用而声称 Windows/Linux 通过。
