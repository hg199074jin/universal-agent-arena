# Universal Agent Arena 设计规范

- 文档状态：设计提案，待用户审阅
- 版本：0.1
- 日期：2026-12-01
- 仓库：hg199074jin/universal-agent-arena
- 设计入口：ZCode Skill
- 参赛执行器：Claude Code CLI、Codex CLI、Google Antigravity CLI、OpenCode CLI
- 最终裁判：发起任务的 ZCode 会话

## 1. 执行摘要

Universal Agent Arena 是一个由 ZCode 调用的、模型无关的本地多 Agent 赛马 Skill。用户用自然语言发布一个任务，系统把同一份任务说明和同一份输入资料分发给四个独立 CLI Agent。四个 Agent 在互相不可见的隔离工作区中独立完成任务。完成后，ZCode 收集结果、匿名化、核验原始证据、比较差异、保留争议，并形成最终交付物。

本项目不另行安装 MCO、AI Council 或其他调度产品。第一版只使用：

- 已安装的 Claude Code、Codex、Antigravity、OpenCode CLI；
- ZCode 作为 Skill 宿主、调度入口和最终裁判；
- Python 标准库实现本地运行器；
- Git 本身实现代码任务的 Worktree 隔离；
- Magpie 继续负责模型、Provider 和路由配置；
- Orca 作为可选的 Worktree / 终端可视化后端，不是运行前提。

本项目同时保留仓库原有的“固定赛道、重复测评、长期战绩”理念，并新增更重要的“临时任务赛马”。两者共用运行记录、评分规则和结果结构。

## 2. 目标与非目标

### 2.1 目标

1. 在 ZCode 中通过一句自然语言触发赛马，不要求用户手动打开四个终端。
2. 默认调度四个独立 CLI：Claude Code、Codex、Antigravity、OpenCode。
3. 四个 Agent 收到相同任务、相同输入材料、相同验收要求。
4. 四个 Agent 在第一轮完成前互不可见，避免相互抄袭或过早趋同。
5. 每个 Agent 使用各自的 CLI 原生无人值守 / YOLO 参数，不在每个工具调用时等待用户批准。
6. ZCode 作为独立裁判，不能仅按多数票或模型自评选出赢家。
7. 结果必须能回溯到原始文件、页码、表格单元格、代码行、Diff 或测试记录。
8. 模型和 Provider 不写死在仓库中；优先继承本机 Magpie 与各 CLI 的现有配置。
9. 同时支持非 Git 资料分析和 Git 项目开发。
10. 每次赛马形成可复核的运行档案，支持未来固定赛道和长期比较。

### 2.2 非目标

- 不开发新的模型服务或模型路由器。
- 不修改 Magpie 的配置、Provider、密钥、路由组或 CLI 全局设置。
- 不要求用户安装 MCO、AI Council、Node 服务、数据库或新的桌面应用。
- 不把 Orca 设为必需依赖。
- 不自动向远程仓库推送代码，不自动部署，不自动合并分支。
- 不以模型投票数量代替证据核验。
- 不把某次赛马胜者永久认定为最强模型。
- 不承诺 YOLO 模式具有操作系统级安全隔离。

## 3. 核心概念：两类赛马共用一个引擎

仓库原始 README 定义的“赛道 Track”是固定任务集与验收标准。本设计保留它，并补充一次性任务模式。

### 3.1 Mission Race：临时任务赛马（第一优先）

用户随时发出一个任务，例如：

- “审查这个文件夹里的企业资料，找出可能存在的审计问题。”
- “分别分析这份审计报告的法律依据和处理意见，最后核对是否有事实错误。”
- “分析这个 GitHub 项目，找出架构问题并提出改造方案。”
- “同一需求分别实现三到四种方案，比较测试结果和维护成本。”

Mission Race 不要求预先创建固定题库。系统生成一次性任务简报，执行完毕后归档。

### 3.2 Track Benchmark：固定赛道测评（后续扩展）

用户定义固定任务集、固定输入、固定验收规则和固定评分权重，定期让参赛 Agent 重跑。

适合比较：

- 某个 CLI / 模型更新前后的表现；
- Magpie 路由调整前后的表现；
- 不同模型在审计问题识别、代码修复、法规分析等任务上的长期差异。

Mission Race 的每次执行可以选择关联某个 Track；不关联 Track 的临时任务也能正常运行。

## 4. 角色与职责

### 4.1 ZCode：Host / Orchestrator / Judge

ZCode 是 Skill 的宿主，也是唯一最终裁判。

职责：

1. 解析自然语言需求，识别任务类型和风险。
2. 生成唯一任务简报，固定输入清单、验收标准和结果格式。
3. 调用本地 Python 运行器启动四个 CLI。
4. 收集运行状态、原始输出、错误和用量元数据。
5. 在第一轮结果冻结后匿名化，隐藏 Agent 名称和模型身份。
6. 对照原始资料、代码 Diff 和测试结果进行独立核验。
7. 形成评分、采纳、否决、待核实和争议清单。
8. 输出最终报告，不擅自合并或推送代码。

ZCode 的自身 Shell / 文件访问权限是宿主权限边界。四个 Worker 的 YOLO 参数不能绕过 ZCode 宿主自身的权限提示。如果 ZCode 对启动本地脚本仍要求一次宿主级授权，需要在 ZCode 的本机权限设置中解决；不能宣称 Worker 的 YOLO 参数可以替代它。

### 4.2 四个 Worker：独立参赛者

| ID | CLI | 职责 |
|---|---|---|
| W1 | Claude Code CLI | 独立分析 / 实现 |
| W2 | Codex CLI | 独立分析 / 实现 |
| W3 | Antigravity CLI（agy） | 独立分析 / 实现 |
| W4 | OpenCode CLI | 独立分析 / 实现 |

四个 Worker 默认全部启用；本地配置允许临时禁用某个 CLI 或调整并发数，但仓库不保存个人机器的启用状态。

Worker 规则：

- 第一轮不得读取其他 Worker 的结果。
- 不得共享对话、会话 ID、临时文件或工作目录。
- 必须按统一任务简报执行。
- 不能把推测写成已证实事实。
- 必须按统一结果协议报告结论、证据、假设和不确定事项。
- 不得访问其他 Worker 的输出目录。
- 代码任务不得推送远程分支、部署或修改主工作区。

### 4.3 Judge：独立裁判

Judge 固定为发起任务的 ZCode 会话，不占用四个参赛席位。

Judge 必须先核验原始材料，再判断候选成果；不能只阅读候选者自述后直接选胜者。

## 5. 总体架构

    用户自然语言
        |
        v
    ZCode Skill：任务识别 / 任务简报 / 模式选择
        |
        v
    Python 标准库运行器
        |
        +---- CLI Adapter: Claude Code
        +---- CLI Adapter: Codex
        +---- CLI Adapter: Antigravity
        +---- CLI Adapter: OpenCode
        |
        v
    四个独立 Workspace
        |
        v
    运行状态检查 / 原始结果归档 / 失败隔离
        |
        v
    候选结果匿名化（A / B / C / D）
        |
        v
    ZCode Judge：独立评分 + 原始证据核验 + 争议裁定
        |
        v
    最终报告 / 证据索引 / 评分卡 / 历史战绩

### 5.1 技术原则

- 调度程序使用 Python 标准库，不引入第三方 Python 包。
- 子进程必须使用 argv 数组启动，禁止使用 shell=True 拼接用户输入。
- 每个 Worker 使用独立 cwd、独立输出目录和独立日志。
- 任务简报由运行器保存为只读输入副本，四个 Worker 使用同一内容哈希。
- 原始 stdout、stderr、退出码、超时和状态均留档。
- 原始材料、API Key、Magpie 密钥、CLI 登录凭据不得上传到 GitHub。
- 运行器不负责修改任何 Agent 的全局配置。

## 6. 四个 CLI 的执行规范与 YOLO 映射

CLI 参数会随上游版本变化，因此必须通过版本检查和适配器测试确认；下列为当前官方 CLI 文档对应的设计基线。

| CLI | 非交互入口 | 无人值守参数 | 机器可读输出 |
|---|---|---|---|
| Claude Code | claude -p | --dangerously-skip-permissions；无人值守时附加 --permission-prompts none | --output-format json |
| Codex | codex exec | --yolo | --json；可用 --output-last-message 保存最终消息 |
| Antigravity | agy -p | --dangerously-skip-permissions | --output-format json 或 stream-json |
| OpenCode | opencode run | --auto | --format json |

重要说明：

1. OpenCode 当前 CLI 文档使用 --auto，而不是字面上的 --yolo。它会自动批准未被明确拒绝的权限；显式 deny 规则仍应生效。
2. Codex 的 --yolo 会绕过审批和沙箱，风险高于普通自动批准模式。
3. Claude Code 的 bypass 权限模式仍可能受显式拒绝规则、关键路径保护和特定交互工具约束。--permission-prompts none 用于避免无人值守任务等待人工响应；被拒绝的操作必须记入运行结果。
4. Antigravity 的 --dangerously-skip-permissions 会批准所有工具调用，包括文件写入和命令执行。
5. 启动参数必须由各自 Adapter 生成；禁止用一个通用 --yolo 字符串套用四个 CLI。
6. 如果本机 CLI 版本不支持必需参数，预检应明确失败或标记该 Worker 不可用，不能悄悄退回交互模式。

### 6.1 YOLO 的边界

本项目的“YOLO”指 Worker CLI 不逐项向用户询问工具批准，不代表安全沙箱。

尤其 Codex --yolo 明确绕过沙箱。Git Worktree 只是 Git 工作区隔离，不是操作系统权限隔离。Agent 仍可能访问当前用户有权访问的其他文件、环境变量、凭据或网络。

因此：

- 只对可信任务、可信仓库和获准处理的资料启用 YOLO。
- 资料分析必须复制输入资料到各 Worker 的独立工作目录，不能让 Worker 写入原始资料目录。
- 代码开发必须使用独立 Worktree，不在用户当前主工作区执行。
- 不把密钥、密码、证书、个人凭据和不必要的环境变量写入任务简报。
- 默认禁止远程 push、部署、生产数据库写入、删除主目录和其他不可逆外部操作。
- 对高度敏感或依法不得外传的资料，不得因使用 Magpie 或本地 CLI 就认定资料不会发送到云端模型服务商；应先确认数据处理授权和模型服务商政策。
- 运行报告必须明确标注 YOLO 已启用以及使用的权限参数。

## 7. 模型与 Magpie：完全解耦，不写死模型

### 7.1 设计决定

**Universal Agent Arena 不负责选择模型，不保存固定模型 ID，不修改 Magpie。**

模型由用户现有的 Magpie 和各 CLI 配置决定。运行器默认继承当前 CLI 的模型、Provider、路由和认证配置。用户当前拟采用的 StepFun / Terra / Neon / DeepSeek Flash 分配只属于本机 Magpie 配置，不写入仓库；未来修改路由不需要修改 Skill。

四个 CLI 的当前模型意向属于用户本机的 Magpie 配置，不属于本仓库的默认配置。未来切换模型、路由组或 Provider，只在 Magpie / CLI 配置侧完成，不需要修改 Skill 或重新发布 Skill。

### 7.2 Adapter 配置规则

每个 Adapter 允许以下配置：

- command：CLI 可执行文件名或绝对路径；
- enabled：是否参赛；
- permission_profile：本机执行权限档位；
- model_policy：默认 inherit；
- model_override：默认 null；只有用户在本机明确设置时才传递 CLI 的 --model；
- timeout_seconds：单个 Worker 超时；
- environment_allowlist：可选环境变量名称白名单；
- output_parser：该 CLI 对应的输出解析器。

仓库只提供不含密钥和模型 ID 的示例配置。个人配置放在本机用户目录，不提交 Git。

### 7.3 模型可追溯性

每场比赛记录：

- CLI 名称、CLI 版本；
- CLI 配置来源：inherit / local override；
- 若 CLI 输出或可用运行元数据提供模型 ID，则记录实际模型 ID；
- 若无法可靠确认实际模型，则写明 unknown / inherited，不允许猜测；
- Magpie 路由信息只有在用户提供或可读取的非敏感元数据能够确认时才记录；
- 如果多个 CLI 实际解析到相同模型，标记 MODEL_DIVERSITY_LOW；如果路由组动态变化或无法确认，标记 model_diversity_unverified。不同 CLI 名称不等于不同模型；
- 用户需要真正的多模型赛马时，应在 Magpie 中为各 CLI 配置不同模型 / Provider 或明确的路由策略，不能把同一个 Smart 路由误认为四个独立模型；
- 绝不读取、导出或保存 API Key、OAuth Token 和供应商密码。

## 8. 两类任务的工作区隔离

### 8.1 Document / Research：企业资料、审计资料、一般文件夹

适用场景：企业资料审查、审计问题识别、合同分析、制度审核、报告复核、法规研究。

流程：

1. 识别用户指定的输入目录和文件。
2. 建立输入清单，记录文件名、大小、类型和 SHA-256。
3. 排除 .git、.env、密钥文件、缓存、构建目录等默认不相关内容；排除规则可由用户本机配置。
4. 为每个 Worker 创建独立目录。
5. 将获准分析的资料复制到各 Worker 的 input 子目录。
6. 四个 Worker 只在各自 workspace 中工作，结果写入各自 output。
7. 原始资料目录保持不变；任务结束后核对输入清单和原始文件哈希。

每条审计或研究发现至少包含：

- finding_id；
- 结论或待核实事项；
- 事实 / 推断 / 风险提示的性质；
- 证据位置：文件名、PDF 页码、Word 段落、Excel Sheet / 单元格、邮件主题或其他可定位信息；
- 证据摘录或数据；
- 推理过程；
- 反向证据或限制；
- 风险等级与置信度；
- 尚需补充的资料；
- 整改或后续核查建议。

禁止仅凭“某户没有销账记录”“某凭证未出现”等单一数据缺失直接推断违法事实或经济损失。必须区分未发生、未记录、未导入、未结算和资料缺失等不同情形。

### 8.2 Build：GitHub / 软件开发 / 代码修改

流程：

1. 检查目标目录是否为 Git 仓库。
2. 记录仓库路径、分支、HEAD Commit、工作区状态。
3. 四个 Worker 从同一个基准 Commit 创建独立 Worktree。
4. 四个 CLI 在各自 Worktree 中独立实现同一份任务简报。
5. 各自运行项目测试、Lint、Typecheck、构建或其他验收命令。
6. 记录 Diff、测试日志、退出码和变更文件。
7. ZCode 比较代码正确性、测试通过情况、架构质量、维护成本和范围控制。
8. 选择最优方案，必要时提出吸收其他候选方案优点的融合建议。
9. 未经用户批准，不合并到主分支、不推送、不部署。

如果基准仓库存在未提交修改，运行器不能静默忽略或覆盖。V1 默认要求用户确认使用 HEAD 基准，或明确选择包含工作区改动的快照基准；快照必须对四个 Worker 完全一致。

## 9. 赛马模式

| 模式 | Worker | 评审 | 适用场景 |
|---|---:|---|---|
| Quick | 2 个可用 Worker | ZCode 直接复核 | 日常问题、轻量报告润色 |
| Standard | 默认 4 个 Worker | 匿名评分 + 证据核验 | 企业资料分析、审计问题识别、技术方案 |
| Deep | 默认 4 个 Worker | 匿名评分 + 一轮交叉质疑 + ZCode 裁定 | 重大审计事项、重要架构和专业判断 |
| Build | 默认 4 个 Worker，各自 Worktree | Diff + 测试 + 独立代码复核 | 功能开发、Bug 修复、架构重构 |

任务模式与执行数量是分离配置：即使用户临时只启用两个 Worker，也应使用相同任务简报、结果协议和裁判规则。

## 10. Judge 评审流程

### 10.1 先冻结，后匿名

- 所有 Worker 的第一轮结果冻结后才进入评审。
- 运行器随机打乱 Worker 顺序并映射为 A / B / C / D。
- Judge 看到候选结果时不应看到 CLI 名称、模型 ID、Provider、路由组和候选者身份。
- 身份映射仅保存在运行器 manifest 中，Judge 的评审输入不包含该映射。

### 10.2 独立核验

Document / Research 模式：

1. ZCode 先对原始材料进行独立抽查，形成自己的初步判断。
2. 阅读匿名候选结果。
3. 将每条高风险、重要或独特发现回溯到原始资料。
4. 核验文件、页码、单元格、金额、日期、主体、法规条款和适用条件。
5. 识别重复发现、相互矛盾、证据不足、过度定性和遗漏。
6. 保留证据充分但仅被一个 Worker 发现的独特问题。
7. 对证据不足的事项明确列为待核实，不将其自动升级为审计事实。

Build 模式：

1. 检查各候选 Worktree 是否基于同一 Commit。
2. 阅读完整 Diff，不只阅读 Worker 的总结。
3. 检查测试是否真实执行、退出码是否成功、是否存在跳过测试或伪造测试结果。
4. 比较正确性、边界情况、架构、可维护性、兼容性和变更范围。
5. 需要融合时，先形成融合方案，再在独立集成分支实施并重新运行完整测试。
6. 未通过验收的融合成果不得标记为完成。

### 10.3 评分不是多数投票

建议初始评分维度，允许按任务类型配置：

**Document / Audit**

| 维度 | 初始权重 |
|---|---:|
| 证据充分性与可追溯性 | 30 |
| 事实与专业判断准确性 | 25 |
| 问题覆盖程度 | 20 |
| 法规 / 准则适用性与边界意识 | 15 |
| 表达质量和整改可操作性 | 10 |

**Build**

| 维度 | 初始权重 |
|---|---:|
| 测试与验收结果 | 30 |
| 功能正确性与边界覆盖 | 25 |
| 架构和可维护性 | 20 |
| 变更范围与回归风险 | 15 |
| 文档和交付完整性 | 10 |

评分只是辅助排序。以下事项可以直接否决或显著扣分：

- 虚构证据、虚构测试结果或虚构法规条文；
- 修改原始输入或其他 Worker 的工作区；
- 未按同一任务基线执行；
- 重大事实错误或严重安全问题；
- 把假设写成事实；
- 隐瞒执行失败或未完成的工作。

**不得采用多数票作为最终事实裁定。**一个 Worker 的独特发现只要证据充分，就可以进入最终结果；四个 Worker 一致的结论如果证据不成立，也必须否决。

### 10.4 可选交叉质疑

Deep 模式下，在第一轮结果冻结之后，可以把匿名候选结论交给 Worker 进行一次挑战：

- 要求指出证据缺口、逻辑跳跃、遗漏和反例；
- 不允许直接复制其他候选的方案；
- 每条质疑必须指向具体结论和证据；
- 质疑结果交由 ZCode 对照原始资料裁定。

交叉质疑是补充证据，不是投票。

## 11. 统一结果与运行档案

每次运行生成唯一 run_id，并保存以下结构：

    run_id/
      manifest.json
      task.md
      input-manifest.json
      candidates/
        A/
          stdout.raw
          stderr.log
          result.md
          status.json
        B/
        C/
        D/
      judge/
        anonymized-input.md
        scorecard.json
        verification.md
        verdict.md
      final/
        final-report.md
        evidence-index.md
        rejected-and-disputed.md

默认运行档案保存在本机用户数据目录，而不是企业资料源目录或 Git 仓库。具体目录在本机配置中指定。敏感原始资料默认不复制到最终报告目录。

manifest 至少记录：

- run_id、时间、任务类型、模式；
- 输入文件清单及哈希；
- 任务简报哈希；
- 四个 Worker 的 CLI 版本、启动命令模板、工作目录；
- 模型身份的可验证信息或 unknown 状态；
- 启动、完成、失败、超时、取消状态；
- 退出码、耗时、token / usage 元数据（CLI 能提供时）；
- 基准 Commit 和 Worktree 路径（Build 模式）；
- Judge 评分、裁定和最终成果路径。

原始日志可能包含文件路径或资料片段。日志需要本机权限保护，且不得把包含企业材料的运行档案自动提交到 Git。

## 12. Orca 集成决策

### 12.1 推荐方案：可选适配器，不是核心依赖

Universal Agent Arena 自己掌握任务简报、四个 CLI 的统一调度、匿名评审、证据核验、评分和最终报告。Orca 只负责它擅长的本地开发工作区、终端和可视化。

建议增加可选的 OrcaWorkspaceAdapter：

- 仅在 Build 模式启用；
- 通过 Orca CLI 创建或管理候选 Worktree；
- 让用户在 Orca 中查看四个候选工作区和 Diff；
- 仍由 Universal Agent Arena 负责统一任务、运行记录、裁判和最终结果；
- Orca 未运行、CLI 不可用或版本不兼容时，自动使用内置 Git Worktree Adapter。

### 12.2 加入 Orca 的好处

1. 已经安装，无需再安装新的软件。
2. 复用 Orca 已有的 Worktree 管理能力。
3. 能并排观察多个 Agent 的运行状态。
4. 能直接查看代码 Diff 和候选结果。
5. 能减少自行开发 UI、终端状态检测和 Worktree 可视化的工作量。
6. Orca 当前已支持 Claude Code、Codex、Antigravity、OpenCode 等 CLI。

### 12.3 Orca 成为强制依赖的代价

1. 非 Git 文件夹和企业资料分析并不天然适合 Orca Worktree 模型。
2. 运行器必须依赖 Orca 桌面进程、CLI 和它的版本兼容性。
3. Orca 的原生 Orchestration 是带任务、Worker 和决策门的协作调度模型，不应直接等同于“所有 Agent 独立执行完全相同任务”的赛马模式；其官方文档将 Orchestration 标记为 Experimental。
4. 如果核心逻辑绑定 Orca，未来更换工作台或在无 Orca 的 Windows / Linux 环境使用时会增加迁移成本。
5. Orca 的原生界面、终端和 Agent 生命周期管理不应替代本项目的匿名裁判和证据核验。

### 12.4 最终裁定

**V1 先实现独立 CLI + 内置 Git Worktree，Orca 作为后续可选后端。**

不要把 Orca 的赛马逻辑复制成第二套核心调度器；应通过适配器复用它的 Worktree 和终端能力。非 Git 资料分析永远保留独立 CLI 工作区方案。

## 13. 借鉴的开源项目与吸收点

| 项目 | 借鉴点 | 本项目的处理 |
|---|---|---|
| AI Council | 多 CLI 并行、匿名化、统一综合、MCP / API 思路 | 采用 CLI 并行、匿名结果和统一裁判；不增加独立 MCP 服务 |
| MCO | CLI-first 调度、Provider Adapter、权限和任务执行抽象 | 采用 Adapter 边界、预检和统一状态；不安装 MCO |
| zhjai/agent-arena | Evidence-first、独立提案、交叉质疑、保留异议 | 采用证据优先、异议保留和独立裁定 |
| yukimemi/magi | 多选手、多裁判盲评、分歧讨论、验证后再合并 | 采用匿名评审和验收门；V1 由 ZCode 单一裁判，后续可扩展多裁判 |
| fdarkaou/agent-arena | 相同任务、独立 Worktree、第三方评分和 Scorecard | 采用同一基准 Commit 和独立 Worktree |
| serdardb/multi-agent | 交叉批评、收敛条件、Judge 对照真实代码核验 | 采用可选挑战轮和源材料核验，不以模型共识代替事实 |
| jacksuzuki/bon-arena | Worktree 赛马、Diff / 测试比较、融合后再验证 | 采用测试门禁和可选融合；不自动合并 |
| karpathy/llm-council | 独立回答、匿名互评、主席综合 | 采用独立第一轮和匿名评审；最终裁判改为 ZCode |

本项目不是把上述项目简单拼接，而是只吸收与当前目标直接相关的机制，保持一个本地 Skill、一个运行器和一个裁判流程。

## 14. 验收标准

V1 至少满足以下全部条件：

1. ZCode 可以通过自然语言触发 Skill。
2. 运行器能识别四个 CLI 的安装状态和版本。
3. 四个 CLI 都以各自的非交互方式运行。
4. 四个 CLI 使用各自正确的 YOLO / 自动批准参数，且无交互 TUI。
5. 默认不传递任何固定模型 ID，CLI 继承本机 Magpie / CLI 配置。
6. 四个 Worker 收到完全一致的任务简报哈希。
7. 四个 Worker 的工作目录和输出目录互相隔离。
8. 任一 Worker 失败、超时或输出不完整时，不得伪装为成功。
9. Judge 收到匿名结果，不能从评审输入中看到 Agent 名称和模型身份。
10. Judge 能回溯原始资料或代码 Diff / 测试证据。
11. 最终报告能区分已证实、待核实、争议和已否决事项。
12. 文件分析结束后，原始输入文件哈希不发生变化。
13. 代码开发结束后，主工作区和主分支未被 Worker 修改。
14. 不自动 push、部署或合并。
15. 所有运行档案保存在本机，不泄露密钥和企业资料到 GitHub。
16. Orca 不可用时，核心赛马仍能正常运行。

## 15. 当前设计裁定

- 默认参赛者：Claude Code、Codex、Antigravity、OpenCode 四个 CLI。
- 最终裁判：ZCode。
- 模型路由：继承 Magpie，不写死模型。
- 权限：Worker 默认使用各自 CLI 的无人值守 / YOLO 参数；宿主 ZCode 的权限单独管理。
- 执行隔离：资料分析采用输入副本；代码开发采用同一 Commit 的独立 Worktree。
- 调度：Python 标准库本地运行器。
- Orca：可选后端，不是核心依赖。
- 先完成 V1 Mission Race，再扩展 Track Benchmark 和 Orca Adapter。
- 本文档是设计提案；代码实现应在用户审阅设计和实施计划后启动。

## 16. 官方文档与参考项目

### CLI / 权限 / 输出

- Claude Code CLI Reference: https://code.claude.com/docs/en/cli-reference
- Claude Code Headless: https://code.claude.com/docs/en/headless
- Claude Code Permission Modes: https://code.claude.com/docs/en/permission-modes
- Codex CLI Reference: https://learn.chatgpt.com/docs/cli/reference
- Antigravity Headless CLI: https://antigravity.google/docs/cli/headless/
- Antigravity Model Catalog: https://antigravity.google/docs/models
- Antigravity Authentication / Custom Endpoint: https://antigravity.google/docs/install?tab=cli
- OpenCode CLI Commands: https://opencode.ai/docs/cli/commands/

### Magpie

- Magpie: https://github.com/yetone/magpie
- Magpie Reference: https://github.com/yetone/magpie/blob/main/docs/reference.md

### Orca

- Orca First 3-Agent Session: https://orca.dev/docs/first-session
- Orca Race Three Agents: https://orca.dev/docs/recipes/parallel-agents
- Orca Worktrees: https://orca.dev/docs/model/worktrees
- Orca CLI: https://orca.dev/docs/cli/overview
- Orca Orchestration: https://orca.dev/docs/cli/orchestration
- Orca Agent Sessions and Launch Defaults: https://orca.dev/docs/model/agents-sessions

### 开源参考

- https://github.com/yanbrod/council
- https://github.com/mco-org/mco
- https://github.com/zhjai/agent-arena
- https://github.com/yukimemi/magi
- https://github.com/fdarkaou/agent-arena
- https://github.com/serdardb/multi-agent
- https://github.com/jacksuzuki/bon-arena
- https://github.com/karpathy/llm-council
