# Universal Agent Arena · 通用 Agent 赛马场

一个由 ZCode 调用的本地通用 Agent 赛马 Skill：把同一份任务交给多个独立 CLI Agent 并行完成，再由 ZCode 进行匿名复核、证据核验、比较和综合交付。

An on-demand and repeatable agent arena: multiple independent CLI agents execute the same task, then ZCode reviews anonymized results and verifies evidence before producing the final deliverable.

## 核心定位

- **入口 / Host：** ZCode Skill
- **参赛 CLI：** Claude Code、Codex、Google Antigravity、OpenCode
- **最终裁判：** ZCode
- **模型路由：** 继承本机 Magpie / CLI 配置；不在仓库固定模型 ID
- **执行方式：** 四个 CLI 全部使用 Headless / CLI 模式
- **权限：** 受限无人值守配置；不自动使用全权限/YOLO 绕过
- **运行器：** Python 标准库 + Git；不依赖额外调度软件
- **Orca：** 可选的 Worktree / 终端可视化后端，不是必需依赖

## 三个独立维度

| 维度 | 选项 | 默认 |
|---|---|---|
| 赛马类型 | Mission（即时） / Track（固定题库，后续） | Mission |
| 隔离形态 | Document（含 Research） / Build | 按任务识别 |
| 评审深度 | Standard / Deep | Standard |

默认四选手；Quick 是两选手预设，按本机配置或轮换选择。有效候选 0 名失败、1 名只核验证据不排名、至少 2 名才比较；缺席显式标记。

## 赛马流程

1. ZCode 冻结同一 TASK.md 和输入/验收标准；运行器通过本机 CLI 并行启动，支持 start/status/wait/cancel。
2. 选手独立工作，业务结果写 output/result.json；CLI 信封单独保存。
3. 运行器冻结结果，Build 独立重跑验收；按状态和 Schema 校验确定有效候选数。
4. 生成脱敏 judge/packet/index.md 和分候选文件；私有日志、真实身份与 blind-map.json 不提供给 Judge。
5. ZCode 先建立基线，再定向回查证据、评分及裁决；保存 verdict.md / scorecard.json 后才 reveal。
6. 形成最终报告、证据索引、争议和降级信息。Orca 仅可选 Build 工作区后端。

## 快速开始

在 ZCode 中直接说：

> 启动赛马，分析这个目录：`/path/to/input`；深度评审，生成报告

或等价命令行：

```bash
python3 scripts/arena.py start \
  --task /path/to/TASK.md \
  --input /path/to/input-or-repo \
  --workspace-type Document \
  --strategy debate \
  --review-depth Deep \
  --config /path/to/agents.local.json \
  --root /path/to/universal-agent-arena
```

## V3.0.0 安装、备份与回滚（Mac）

```bash
git clone https://github.com/hg199074jin/universal-agent-arena.git
cd universal-agent-arena
git checkout v3.0.0                      # 仅在发布 tag 实际存在后
python3 --version                        # 3.12+；核心只依赖标准库
cp config/agents.example.json config/agents.local.json
# 编辑 agents.local.json：启用本机已授权的 CLI，并按需配置 http_api 的
# endpoint_env / api_key_env（只写环境变量名，不写密钥）
python3 scripts/arena.py doctor --root .
python3 scripts/arena.py preflight --config config/agents.local.json
python3 scripts/arena.py start --task TASK.md --input ./input \
  --workspace-type Document --strategy debate --review-depth Deep \
  --config config/agents.local.json --root .
python3 scripts/arena.py wait <run_id> --timeout 1800 --root .
python3 scripts/arena.py web --root .    # 仅 loopback，默认 127.0.0.1
```

- XLSX 结构化证据需要项目环境内可用的 `openpyxl`；PDF/Word 转换与浏览器验收另需 `pdftotext`/`pandoc` 与 Node 24（仅验收用）。核心运行不安装系统级依赖。
- 备份/恢复（mappings、evaluations、golden/tracks/oracle 等权威流）：
  `python3 scripts/arena.py backup --backup-dir /path/to/backup --root .`；
  恢复用同一命令加 `--restore`。备份前先停写，恢复后运行 `doctor`。
- 回滚是切换代码版本并恢复兼容数据副本：保留新事件日志、不删除新 run、不自动 reset 仓库；旧版本只读打开新 run 时按实际报错记录，不强行改写。
- Windows 真机 V3 **未认证**；不得据 Mac 结果宣称全平台支持。真实模型质量、人工黄金集与 MS Office/WPS 专有渲染不在本安装说明的保证范围内。发布结论以
  `docs/validation/v3-release-closure/release-checklist.md` 为准。

完整流程、配置和安全边界见 [使用说明](docs/usage.md)。

## 文档

- [使用说明](docs/usage.md)
- [设计规范](docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md)
- [实施计划](docs/superpowers/plans/2026-12-01-universal-agent-arena.md)
- [CLI、Magpie 与 Orca 兼容性研究](docs/research/runtime-and-orca-compatibility.md)
- [审阅意见裁定与修改记录](docs/reviews/2026-12-01-design-review-resolution.md)
- [Phase 0 本机预检报告](docs/validation/local-preflight.md)
- [Phase R follow-up 最终报告](docs/validation/phase-r-followup/final-report.md)
- [Phase R follow-up 验收证据索引](docs/validation/phase-r-followup/acceptance-evidence.md)

## 重要设计决定

- 不安装 MCO、AI Council 等额外调度软件。
- 不修改 Magpie；模型选择和路由在本机 Magpie / CLI 配置中完成。
- 不在仓库提交模型 ID、API Key 或个人 Provider 配置。
- 资料分析使用独立输入副本；代码开发使用同一基准 Commit 的独立 Git Worktree。
- YOLO 不等于 OS 安全隔离；高风险全权限执行须通过外部隔离门禁，无合适环境则使用受限无人值守或阻断。
- 不自动 push、部署或合并；最终代码成果需经 ZCode 复核和用户批准。
- Orca 作为可选后端，不能成为核心运行前提。

## 当前状态

✅ 核心 V1 已实现：四个 CLI Adapter、Document/Build 隔离、业务结果协议、匿名评审包、证据核验、裁决冻结与揭盲、ZCode Skill。Phase 0 本机预检与核心真实验收（Document 4/4、Build 4/4）见验证文档。

✅ Windows 兼容（V1 时期结论，2026-12-03；V3 Windows 项 BLOCKED 本机无环境）：进程树管理改用 `os.name` 分派（POSIX 路径保持原实现）、npm `.cmd` 垫片解析、无 shebang 脚本兜底、测试平台守卫；Document 模式已在 Windows 11 + Git Bash 端到端验收（start→wait→评审包→freeze→reveal）。

✅ 模型预检（preflight）：默认**只读校验**各 CLI 默认模型/思考强度并报告差异（不写全局文件，差异阻断启动）；用户明确授权后 `preflight --repair` 才执行加锁、备份、原子写与回读校验。可选按 `agents.<name>.model/effort` 在运行时显式传参。详见 [使用说明](docs/usage.md)。

V3.0（Phase A–F）：追加式事件日志（hash 链/伴生锁/恢复）、catalog 注册与墓碑、SQLite 派生索引幂等重建、遥测分轨、Run/Attempt/BlindState 状态机、稳定匿名槽、单槽取消/重跑、一次性交换码认证、七页本地 Web 工作台（任务/评审/证据/交付/选手/Task Pack/历史）、六策略矩阵（direct/review/race/debate/team/hybrid）、Task Pack DAG、黄金集两步人工门禁、Track/试验、cohort 去重指标、de-identified 报告导出与备份恢复、`doctor` 诊断。真实 Mac CLI/HTTP 契约全链路通过；Windows 真机项（本机无环境）BLOCKED 如实记录。

Phase R follow-up（2026-12-05）：在 V3 上完成 V0–V11 竖切片——内容基线 v2、真实 Standard/Deep 协议与证据修正、跨进程预算/CAS/intent、scoped 授权与 Build winner binding、trial/cohort 指标、真实 V1 三臂、两阶段 Pack、ClaimSnapshot 证据工作台与 READY 交付、Agent 生效视图、仓库内 Playwright 七页验收，以及 S26 合成审计全链（生产 runner→local protocol server→V2→交付→oracle→三臂→同一 run 浏览器导出）和 S27 Office/长文实际渲染。证据台账与外部阻断见 [Phase R follow-up 最终报告](docs/validation/phase-r-followup/final-report.md)；真实模型/Windows/人工项仍按 BLOCKED_EXTERNAL 分列，未冒充通过。

Linux、Orca 适配器暂缓。Track/Trial 黄金集、指标与报告导出（D 阶段）已实现。

Owner: [hg199074jin](https://github.com/hg199074jin) · License: TBD
