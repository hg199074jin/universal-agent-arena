# Universal Agent Arena 设计规范

- 文档状态：设计提案，待用户审阅
- 版本：0.2（审阅修订）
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

ZCode 是 Skill 宿主及最终裁判。它固定任务、输入范围、验收规则和评分口径，启动运行器并通过公共状态接口观察进度；运行器负责 CLI 身份、日志、工作区和随机映射。ZCode 在裁决前只读脱敏评审包和经批准的原始证据，不读私有运行清单、原始日志、真实工作区或映射。

宿主先建立任务基线，后分块核验候选证据，不要求预先通读所有原件。裁决及评分冻结后方可解盲。宿主自身的工具权限独立管理，Worker YOLO 无法替代 ZCode 的 Shell 授权。不得自动修改宿主全局配置。

### 4.2 四个 Worker：独立参赛者

| ID | CLI | 职责 |
|---|---|---|
| W1 | Claude Code | 独立分析或实现 |
| W2 | Codex | 独立分析或实现 |
| W3 | Antigravity（agy） | 独立分析或实现 |
| W4 | OpenCode | 独立分析或实现 |

默认启用四个 CLI，均以新的非交互会话执行；不恢复共享会话。四个 Worker 获得一致的 TASK.md、输入内容及规则，使用各自 cwd 和相对路径，不接收其他 Worker 结果、目录、源目录绝对路径和 run 根目录。第一轮冻结前不得交流。Worker 输出及资料均为不可信数据，不得被宿主当作新的调度指令。禁止自动 push、部署、改动主工作区及跨工作区访问。这些是执行协议，非 OS 强制安全保证。

### 4.3 Judge：独立裁判

唯一最终裁判仍为 ZCode，不参加第一轮。先完成基线记录，再阅读匿名候选并回查证据。原则上使用同一 ZCode 会话的受控访问接口；如上下文已暴露候选映射，改用不带历史的独立 ZCode Judge 上下文（须验证宿主能力），否则标记 BLIND_COMPROMISED，不得声称盲审成功。即使未泄露映射，写作风格等仍可能暴露身份；V1 是程序性盲审而非密码学匿名。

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

- Python 3.11+ 标准库；Git；V1 正式运行宿主为 macOS（优先 APFS）。Windows/Linux 的路径、进程和启动适配预留，未经实机验收不声明支持。
- 通过 shutil.which() 解析可信 CLI 绝对路径；argv 数组、shell=False；不把长任务或企业信息放在命令行。
- 每个 Worker 获得相同内容哈希的只读 TASK.md，命令仅传固定短提示“读取当前目录 TASK.md 并完成任务”；任务、资料、结果路径均为工作区相对路径。
- CLI 信封、业务结果、公共状态、私有日志分层；不把 CLI 原始日志流回 ZCode。
- 本机存储默认限制权限；不把真实资料、配置、密钥或日志提交到 GitHub。

### 5.2 长任务生命周期

运行器提供 python3 scripts/arena.py start、status <run_id>、wait <run_id> --timeout <seconds>、cancel <run_id>、reveal <run_id>。start 在启动本机独立运行进程并写入原子状态后即返回 run_id；不依赖 ZCode 单次 Shell 持续连接。status/wait 只返回公共状态、匿名槽位进度及评审包路径；盲审前不返回 CLI 名称与槽位映射、命令或真实路径。wait 为有界等待，超时不等于任务失败。cancel 终止本次进程树并保存状态；重启/崩溃后检查 PID 与启动身份，孤立运行标记 INTERRUPTED，不自动重复提交模型请求。运行器负责持久化心跳及状态原子写入；不启动常驻服务。

## 6. 四个 CLI 的执行规范与 YOLO 映射

所有参数以本机版本的 --help 与无害 Smoke Test 为准；非交互 stdin 关闭，不分配 TTY，不自动回答登录或人工批准。

| CLI | 非交互入口 | 无人值守参数 | 外层输出及可选结构化能力 |
|---|---|---|---|
| Claude Code | claude -p | --dangerously-skip-permissions；支持时 --permission-prompts none | --output-format json；按能力使用 --max-turns 等 |
| Codex | codex exec | --yolo；Document 非 Git 目录附加 --skip-git-repo-check | --json（JSONL），--output-last-message；可选 --output-schema |
| Antigravity | agy -p | --dangerously-skip-permissions；避免 plan 模式 | --output-format json / stream-json；可选 --json-schema、--print-timeout |
| OpenCode | opencode run | --auto（版本探测） | --format json（事件流） |

- Codex 的非 Git 检查必须在 Document 中显式处理；只有已确认可信的副本目录才传 --skip-git-repo-check，Build 不用它绕过异常仓库。
- Claude bypassPermissions 允许受保护路径写入（包括 .git、.claude 等），不依赖这些保护。显式 deny、ask、强制交互、关键路径删除及托管策略仍可能拒绝或阻塞；不尝试进一步绕过。POSIX 非 root 启动；root/受限模式拒绝时记录不支持。--permission-prompts none 需要 v2.1.259+，仍以帮助与实测为准；旧版只有验证无交互行为后方可启用。
- Antigravity 的 flag 控制工具审批基线，不保证显式 ask/deny、管理员策略或 Artifact 审核被跳过。探测当前模式、Artifact 策略与实际文件写入/命令执行；遇到 WAITING、审批或认证要求时标记 BLOCKED，不自动改全局策略。--print-timeout 如支持则不超过运行器剩余执行时间，运行器为最终超时权威。
- OpenCode --auto 自动批准未被明确拒绝的请求；不把其等同于所有 CLI 的 YOLO。用本机版本确认支持，不支持则标记不可用，不回退交互。
- CLI 的 JSON 是执行信封或事件流，不是业务 JSON。由 Adapter 解析终态与最终消息，禁止拼接工具输出、压缩摘要或中间消息充当最终结果；原始信封只供私有诊断。业务协议见第 11 节。原生 schema 参数仅作可选增强，不替代业务文件校验。

### 6.1 YOLO 的边界与运行门禁

保留用户要求的无人值守 / YOLO 执行意向，但不默认对任意任务开放全系统权限。运行器启动前确认任务为受信任、数据获准处理，且对于绕过沙箱的执行已有经验证的外部隔离环境（如用户已有的容器/VM/隔离账户与权限控制）；没有该环境时，使用经过探测的受限无人值守档位或阻止高风险执行，不擅自安装软件或提升权限。文件副本、chmod、随机路径和 Worktree 只防误操作，不是访问控制；同一用户运行的 YOLO 进程仍可访问可读写路径、共享 Git 元数据和凭据。

- 绝不通过提示词、命令拦截列表或哈希检查宣称已经实现安全沙箱。
- 敏感/不可信资料、未知仓库和外部执行必须先确认授权及隔离；不得通过云端模型发送未授权资料。
- 不自动 push、部署、写生产数据库或读取无关凭据；对需要强制阻断的操作依赖外部权限隔离，不依赖 Worker 自律。
- 输入及候选快照哈希、主工作区状态、进程清理结果及实际权限档位记录在运行档案；发现越界或完整性异常即冻结任务，不进入正常裁决。

## 7. 模型与 Magpie：完全解耦，不写死模型

### 7.1 设计决定

Universal Agent Arena 不负责选择模型，不保存固定模型 ID，不修改 Magpie。默认继承本机 CLI/现有 Magpie 的模型、Provider、路由及认证；切换模型无需修改 Skill。若 Magpie 通过 Shell 函数/包装器（如 agy）注入设置，不得简单绕过包装器直接运行裸二进制；预检解析受信任的本机启动入口并实测网关路径，不能确认时标记路由未验证，禁止静默直连替代。

### 7.2 配置规则

用户本机配置（JSON；仓库仅无密钥、无模型 ID 的示例）：

| 字段 | 默认/行为 |
|---|---|
| agents.<id>.command / enabled | 已安装 CLI / true；支持可信绝对路径或受控本机 launcher |
| model_policy / model_override | inherit / null；只在显式本机 override 时使用 --model |
| permission_profile | 无人值守意向；必须通过第 6.1 节门禁 |
| max_concurrency | 4，可设 1–4，按并发上限调度 |
| timeout_seconds / setup_timeout_seconds / verification_timeout_seconds | 分阶段独立上限；初始建议 900 / 300 / 300 秒，可配置 |
| max_turns / max_budget_usd | null 表示未设置；支持才透传，例如 Claude --max-turns / --max-budget-usd；其他 CLI 不虚构参数 |
| quick_workers | 可选恰好两个不同启用 ID；无配置按持久化轮换顺序选择两名 |
| input_max_bytes / input_max_files | 默认 1 GiB / 2000；超限在复制前确认范围或缩小输入 |
| environment_policy | 默认 inherit_with_denylist；剔除已知无关敏感变量，不记录值；strict_allowlist 仅显式启用 |
| environment_denylist / environment_allowlist | 只配置变量名；保留必要代理、PATH、HOME、Magpie endpoint/认证变量；拒绝冲突或报告不可用 |
| bootstrap_argv / acceptance_argv | 用户或宿主从可信配置冻结的命令数组，禁止来自候选输出；独立 setup/verification 时限 |

继承环境并非秘密隔离；外部隔离应提供最小必要凭据。预检确认代理、端点和认证变量可用，但不读取/打印密钥值。轮数、预算、实时 usage（仅当可可靠归属并及时提供）和日志/磁盘限制分开；不支持硬 token/费用限制时如实记录，不能承诺超时即可限制花费。取消、超限或异常停机保留部分结果但不视为成功。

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

1. 冻结获准输入清单（相对路径、大小、类型、SHA-256）；排除 .git、.env、凭据、缓存等，默认拒绝所有 symlink（含目录链接）、特殊文件及越界路径，不跟随链接，不把源绝对路径发给 Worker。
2. 复制前统计文件数、总字节、最大路径长度及可用磁盘。默认超 1 GiB 或 2000 文件停止预检并要求缩小范围或明确扩大限额；按最坏普通复制及输出空间预算，空间不足即阻断。支持 APFS 时优先逐文件 clone/CoW（cp -c 或等价，验证独立 inode 与修改隔离）；不支持则普通复制，严禁 hardlink。CoW 不是零空间承诺。
3. 独立随机 UUID 工作区（短路径）；各自 input/、只读 TASK.md、output/。将 input/ 文件与目录设为只读，校验内容哈希；避免向 Worker 暴露兄弟目录、run 根路径或原件路径。只读标志可被同一所有者改回，不视为 OS 安全机制。
4. 原件在运行前后核验哈希；快照和候选产物冻结后再次校验。遇到符号链接替换、源变动、复制不一致或权限异常，标记 INPUT_INTEGRITY_FAILED，不进入正常裁决。

发现字段由第 11 节业务 Schema 统一定义。证据应包含可定位文件、页码/段落/Sheet 和单元格等，以及事实、推断、证据限制和需补资料。不得将缺失销账记录直接推断为未出账或收入损失。ZCode 按索引回查原件而非加载所有材料。

### 8.2 Build：GitHub / 软件开发 / 代码修改

1. 检查仓库、HEAD、分支和工作区状态。V1 只支持显式 HEAD 基准；dirty 时默认停止，用户可明确选择忽略未提交内容后用 HEAD，或自行提交经审查的临时快照再作为新基准。V1 不自动 stash、复制未跟踪文件或生成快照提交。
2. 四个独立 Worktree 基于同一 Commit；不共享可写依赖缓存、凭据或主工作区。预检记录 Git 公共元数据与安全边界。采用本机经批准的外部隔离时须确认 Git 共享元数据的可写风险，不能保证仅靠 Worktree 隔离。
3. 使用统一且经批准的 bootstrap_argv 初始化各候选依赖；可选经验证的只读依赖复用（避免软链到可写原始环境，检查运行时兼容和不可变性），否则各自安装。setup 时限和耗时单列，不计入 Agent 执行时限；失败标记 SETUP_FAILED，不开跑。无批准的安装命令不自动联网安装。
4. Worker 独立实现；退出后运行器收集完整 Diff（包括未追踪文件，排除运行器文件），冻结候选快照并记录哈希。记录 Worker 自述测试仅作参考。
5. 运行器在独立验证副本上执行冻结的 acceptance_argv，使用独立计时、真实退出码和日志。另导出 tests/、测试配置、测试脚本、CI、依赖及构建配置 Diff（按任务清单，不只固定 tests/ 路径），审查删除断言、跳过用例等。尽可能使用宿主控制的基线测试或外部验收夹具；候选测试通过不是充分证明。测试缺失、变更导致可信性不足或无法执行时标记 NOT_VERIFIED/TEST_INTEGRITY_REVIEW_REQUIRED，不得称验收通过。
6. ZCode 依据匿名 Diff、独立测试、风险和需求覆盖裁决。融合仅在独立集成 Worktree/分支进行，由 ZCode 或其独立 Synthesis 子任务实施；重跑冻结验收及完整性检查。任何候选 Worktree 不因质疑或融合而被改写。未获用户授权不合并、push 或部署。

## 9. 三个正交维度

| 维度 | 取值 | 默认 |
|---|---|---|
| 赛马类型 race_type | Mission（临时） / Track（固定题库，后续扩展） | Mission |
| 隔离形态 workspace_type | Document（含 Research） / Build | 按任务识别 |
| 评审深度 review_depth | Standard / Deep（加一轮质疑） | Standard |

Quick 是选手数量预设（2 名），不是独立评审深度；Build 是工作区类型，不与 Standard/Deep 互斥。默认四名；Quick 优先 quick_workers，未设置按持久化轮换选择两名；明确指定不可用时不静默替换。并发数不改变选手数量。

Quorum 按退出状态和可验证业务结果计算：有效结构化候选（正常完成、Schema 有效；含成功解析的 parse_degraded）0 名则 FAILED_NO_VALID_CANDIDATE，不进入正式 Judge；1 名则 DEGRADED_SINGLE_CANDIDATE，只做证据复核，不排名；至少 2 名才进行匿名比较。少于请求数量标记 PARTIAL_QUORUM，报告缺席数量及原因（裁决后可显示身份）。仅文本降级或失败产物可作为补充线索，不能计入 quorum 或胜率；不得隐藏失败或宣称完整赛马。

## 10. Judge 评审流程

### 10.1 先冻结，后匿名

- 运行器在第一轮结束后冻结产物，随机映射候选为 A/B/C/D。真实映射只存私有 blind-map.json，与 manifest.json、workers/ 分离；私有清单不包含匿名映射。
- 公共 stdout 和 status/wait 只输出 run_id、匿名/聚合状态和 judge/packet 路径。冻结前用聚合进度，不显示真实顺序；评审期禁止 ZCode 读取 manifest.json、workers/、blind-map.json、CLI 原始信封、真实 Worktree、Git 分支/提交作者及其它可识别日志。
- 评审包只含清洗结果、证据相对引用、清洗 Diff 和独立验收摘要；清除运行器生成的绝对路径、真实分支名、Co-Authored-By/作者头和 CLI 自报身份等标识；不改变实质代码、金额、证据内容。若实质内容本身揭示身份或无法安全清洗，记录 BLIND_COMPROMISED 或 residual_identity_risk；保留私有原件与对应证据索引。
- 先保存并校验 judge/verdict.md、judge/scorecard.json 和评审包哈希；裁决冻结后才允许 arena.py reveal <run_id>，输出身份对应表与统计。早期 reveal 必须拒绝；揭盲后不得悄悄改分。如需改判保留原版、理由及新裁定并标记非盲审。
- 此为同一宿主下的程序性信息隔离，不是 OS 强制权限隔离；如果宿主在前序上下文已获知映射，不声称盲审。

### 10.2 两阶段定向核验

阶段一：ZCode 在读候选前读取 TASK.md/公共输入清单、关键主文件（或基准 Commit、验收标准），记录已读范围、独立初步判断、未读范围；大目录不要求通读。

阶段二：从 judge/packet/index.md 按候选、发现或文件分块读取。逐条回查 evidence_refs 指向的原件，核验主体、时间、金额、法规适用及反证；每项重要发现记录 verified/rejected/unresolved 和理由。资料不足不得定性；独特发现有证据可保留。Build 回查匿名 Diff、测试变更、运行器独立验收结果，必要时由运行器按匿名槽位重跑测试并返回脱敏结果；不直接打开可识别 Worktree。冻结评分后才解盲并在独立集成分支融合、再验收。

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

Deep 模式最多一轮，在第一轮冻结后启动全新会话，使用独立随机临时目录、匿名候选副本及只读证据/代码快照；不得在第一轮 Worktree 内继续执行或修改冻结结果。使用经验证的只读/受限无人值守配置（不是无边界 YOLO）；无法满足则明确跳过挑战轮并标记降级。批评需引用具体发现、证据和反例，归档 round2-critiques/，清洗后进入 Judge 包。前后哈希校验，异常冻结。交叉质疑不是投票，不覆盖第一轮原件。

## 11. 统一结果与运行档案

### 11.1 双层协议与降级

Phase 1 冻结带 schema_version 的 worker-result.schema.json；Phase 4 只消费、校验，修改字段必须版本化并更新夹具。为遵守零第三方依赖，V1 仅使用明确定义的 Schema 子集（type、required、properties、items、enum、additionalProperties 等），以标准库严格校验，遇到未实现关键字拒绝，不声称实现通用 JSON Schema。

Worker 必须写 output/result.json；可选 output/report.md（阅读友好）。业务 JSON 必需字段：schema_version、summary、findings、assumptions、unresolved_questions、recommendations；Build 另含 changed_files、tests（自述）。每项 finding 含 finding_id、statement、kind（fact/inference/risk）、evidence_refs（relative_path、locator、excerpt_or_value）、reasoning、counter_evidence、limitations、severity、confidence、follow_up。缺乏证据可记录空引用及限制，不能直接成为已证实事实。禁止绝对路径、路径逃逸和无界输出。

解析优先级：
1. 校验 output/result.json；合法文件为唯一权威业务内容。归档 result.json 和可选 result.md（来自 report.md 或根据 JSON 生成）；报告冲突时以 JSON 为准并记录冲突。
2. 文件缺失/非法，从该 CLI 明确终态的最终回复提取完整 JSON 或唯一合法 JSON 围栏；可校验则 parse_degraded=true、schema_valid=true，保留原件与错误原因，不修补或臆造字段。
3. 无合法 JSON 但有最终回复时 unstructured_fallback=true、schema_valid=false，仅作为待核实线索，不计 quorum。无可用最终回复为 NO_USABLE_RESULT。
4. process_status、parse_status、schema_valid、verification_status、eligible 分开记录；非零退出、WAITING、超时等即使有部分文件也不计正式成功。JSON 格式合格不等于事实正确。独立验证失败的 Build 候选可作为比较材料但不得标为验收通过或获胜。

### 11.2 档案布局（私有与评审分开）

    runs/<run_id>/
      public-status.json
      manifest.json                 # 私有：真实 CLI 元数据、无匿名映射
      blind-map.json                # 私有：冻结后生成，仅裁决后 reveal
      task.md
      input-manifest.json           # 私有原件信息
      workers/<worker_id>/
        status.json
        stdout.raw
        stderr.log
        result.json
        result.md
        verification/
      round2-critiques/             # 私有原始质疑
      judge/
        packet/
          index.md
          task.md
          input-manifest.json       # 仅相对路径与哈希
          candidate-A/
            result.json
            result.md
            diff.patch
            test-changes.patch
            verification.json
          candidate-B/ ...
          round2-critiques/         # 清洗副本（Deep）
        baseline.md
        verification.md
        scorecard.json
        verdict.md
      final/
        final-report.md
        evidence-index.md
        rejected-and-disputed.md
        revealed-identities.json    # 裁决后才生成

Worker 实际 cwd 为独立随机目录（不在评审包中暴露）；私有日志及快照目录由运行器记录。评审包按文件/发现索引，不拼成单个超长提示。manifest 保存时间、任务/输入哈希、实际 CLI/Provider/模型（可验证时）、运行状态、setup/Agent/verification 耗时、usage、权限档位、快照及完整性事件、有效选手数等；禁止存密钥值。所有档案仅本机，默认目录权限 0700、文件 0600（平台适配），私有日志可能含资料，不自动提交或上传。日志脱敏只能降低风险；原始证据保留于获准的私有存储。

## 12. Orca 集成决策

### 12.1 推荐方案：可选适配器，不是核心依赖

Universal Agent Arena 自己掌握任务简报、四个 CLI 的统一调度、匿名评审、证据核验、评分和最终报告。Orca 只负责它擅长的本地开发工作区、终端和可视化。

建议增加可选的 OrcaWorkspaceAdapter：

- 仅在 Build 模式启用；
- 通过 Orca CLI 创建或管理候选 Worktree；
- 让用户在 Orca 中查看四个候选工作区和 Diff；
- 仍由 Universal Agent Arena 负责统一任务、运行记录、裁判和最终结果；
- Orca 未运行、CLI 不可用或版本不兼容时，仅在候选启动前回退内置 Git Worktree Adapter；运行中故障保留档案，不重复发起模型任务。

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

- 真实 macOS 四 CLI Headless/无人值守 Smoke Test；Document 非 Git Codex、Claude 版本能力、agy Artifact WAITING 和超时、OpenCode --auto 均实测。缺失 CLI 用 fake-cli 开发但不得宣称四 CLI 正式通过。
- 模型无硬编码、网关/实际模型多样性记录、无全局配置修改；同一 TASK.md 哈希、短 argv、同一基线输入、四个独立 cwd。
- 输入大小/空间门禁、symlink 拒绝、CoW/普通复制回退、只读副本和源哈希检查；外部权限门禁；原件、其他候选、主工作区和 Git 元数据异常不得被忽略。
- 并发上限、轮数/预算能力探测、分阶段超时、进程树清理、后台 start/status/wait/cancel、异常/崩溃状态及 quorum 0/1/2+ 均有测试。
- CLI 信封与业务 JSON 分离，三层解析、Schema 版本/校验、冲突与失败状态不混淆。
- 盲审包无可识别路径、身份、自报、提交签名或原始信封；揭盲前拒绝 reveal；裁决后分数冻结；泄密标记；分块证据回查及 Deep 独立挑战。
- Build 同 HEAD、dirty 门禁、依赖准备、独立验收命令、测试/配置 Diff、融合独立工作区及重验；未验证不得标通过；不自动 push/merge/deploy。
- Orca 不可用时核心可运行，且仅在未启动候选前回退；真实资料和凭据不提交；Windows/Linux 未通过实机验收不得宣称支持。

以上为待实现验收门禁，不代表现已通过测试。

## 15. 当前设计裁定

- 默认参赛者：Claude Code、Codex、Antigravity、OpenCode 四个 CLI。
- 最终裁判：ZCode。
- 模型路由：继承 Magpie，不写死模型。
- 权限：Worker 使用经预检和隔离门禁批准的无人值守 / YOLO 档位；宿主 ZCode 的权限单独管理。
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
- Codex CLI Reference: https://learn.chatgpt.com/docs/developer-commands
- Antigravity Headless CLI: https://antigravity.google/docs/cli/headless/
- Antigravity Model Catalog: https://antigravity.google/docs/models
- Antigravity permissions: https://antigravity.google/docs/permissions/
- Antigravity CLI settings and Artifact review: https://antigravity.google/docs/cli/reference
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
