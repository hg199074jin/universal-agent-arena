# Universal Agent Arena 实施计划

- 对应设计：docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md
- 日期：2026-12-01
- 状态：待设计审阅；本计划不代表已开始代码实现
- 实施原则：先验证 CLI 能力，再实现运行器；先跑通真实小任务，再扩展功能；每个阶段先写测试再实现。

## 1. 交付目标

交付一个可由 ZCode 调用的全局 Skill，支持四个 CLI Agent 独立执行同一任务，并由 ZCode 匿名复核和形成最终成果。

第一版必须完成：

- 四个 CLI Adapter：Claude Code、Codex、Antigravity、OpenCode；
- 每个 CLI 使用正确的无人值守参数；
- 模型配置继承本机 Magpie / CLI 配置；
- Python 标准库并行运行器；
- Document / Research 输入副本隔离；
- Build 模式 Git Worktree 隔离；
- 统一任务简报和结果协议；
- ZCode 匿名 Judge 流程；
- 运行档案、失败状态、超时和最终报告；
- ZCode Skill 安装与验收说明。

V1 不实现 Web UI、独立 MCP Server、远程调度服务或强制 Orca 依赖。

## 2. 技术约束

- Python：优先使用 Python 3.11+ 标准库；若本机版本较低，需先评估 tomllib 等模块的兼容性。配置格式采用 JSON，避免额外 TOML 解析依赖。
- 运行器：使用 subprocess、concurrent.futures、pathlib、hashlib、json、logging、shutil、tempfile、signal、dataclasses 等标准库。
- Git：Build 模式使用系统 Git CLI。
- Skill：使用 ZCode 实际支持的 Skill 目录和元数据格式；安装路径必须在本机预检阶段确认，不猜测固定目录。
- 模型：默认 inherit；仓库中不得出现固定模型 ID、API Key 或 Magpie 私有配置。
- CLI：全部使用 Headless / Print / Exec 命令，不启动交互式 TUI。
- 进程调用：使用 argv 列表，不使用 shell=True；任务文本通过 stdin 或独立参数安全传递。
- 输出：保留原始 stdout / stderr，同时生成统一解析结果。
- 权限：按 CLI 分别注入无人值守参数；不把 CLI 参数误认为 OS 级安全隔离。

## 3. 推荐目录结构

    universal-agent-arena/
      README.md
      docs/
        superpowers/
          specs/
            2026-12-01-universal-agent-arena-design.md
          plans/
            2026-12-01-universal-agent-arena.md
        research/
          runtime-and-orca-compatibility.md
      skills/
        universal-agent-arena/
          SKILL.md
          references/
            task-brief.md
            worker-contract.md
            judge-rubric.md
            evidence-rules.md
            orca-integration.md
      scripts/
        arena.py
        arena/
          __init__.py
          config.py
          manifest.py
          process.py
          scheduler.py
          workspaces.py
          results.py
          judge_packet.py
          adapters/
            __init__.py
            base.py
            claude.py
            codex.py
            antigravity.py
            opencode.py
            orca.py
      config/
        agents.example.json
      schemas/
        run-manifest.schema.json
        worker-result.schema.json
      tests/
        unit/
        integration/
        fixtures/
          fake-cli/
          sample-documents/
          sample-git-repo/

说明：上述是目标结构。V1 可根据实现复杂度调整模块拆分，但不能把全部逻辑堆在一个不可测试的脚本中。

## 4. 分阶段实施

### Phase 0：本机环境与 CLI 兼容性预检

**目的：**确认真实 CLI 命令、版本、Headless 参数、YOLO 参数和 Magpie 路由，不凭文档猜测用户机器状态。

任务：

1. 检查 command -v claude / codex / agy / opencode。
2. 读取各 CLI 版本，不输出 API Key、Token 或环境变量值。
3. 分别检查 Headless / JSON / YOLO 参数是否被本机版本接受。
4. 用无害提示词执行一次最小任务，例如“只回复 ARENA_OK，不读写文件”。
5. 检查四个 CLI 是否能继承现有 Magpie / Provider 配置。
6. Antigravity 执行 agy models，确认当前账号可见的模型清单；不假设 Gemini 4 Neon 一定可用。
7. 检查 Magpie 是否运行以及对应 CLI 是否已经接入；不得修改 Magpie 配置。
8. 在可获取非敏感模型元数据时，比较四个 CLI 的实际 Provider / model ID；若重复或无法确认，发出模型多样性警告，不自动更改路由。
9. 检查 Orca 可选状态：command -v orca、orca status --json。
10. 检查 ZCode 当前 Skill 目录和本地 Shell 调用方式。

测试：

- 四个 CLI 的版本命令可解析；
- 每个 CLI 的无害 Headless 任务能在限定时间内返回；
- JSON / JSONL 输出可被解析；
- 任一 CLI 缺失时，预检报告准确标记，不伪造完成；
- 日志中不出现密钥或 Token。

完成标准：输出一份本机兼容性报告，确认四个 CLI 是否全部具备 V1 执行条件。若某个 CLI 不可用，停止依赖该 CLI 的验收，不安装新软件、不擅自修改其配置。

### Phase 1：配置、任务协议和运行清单

**目的：**先定义统一输入、统一输出和模型无关配置。

计划文件：

- scripts/arena/config.py
- scripts/arena/manifest.py
- config/agents.example.json
- schemas/run-manifest.schema.json
- schemas/worker-result.schema.json
- skills/universal-agent-arena/references/task-brief.md
- skills/universal-agent-arena/references/worker-contract.md

配置原则：

- agents.claude / codex / antigravity / opencode 分别配置 command、enabled、permission_profile、timeout、model_policy。
- model_policy 默认 inherit。
- model_override 默认 null。
- 配置文件不包含 API Key、Magpie Token 或个人模型 ID。
- 个人配置保存在用户配置目录；仓库只提交不含密钥的示例。
- 每个 run 建立 manifest，保存输入哈希、任务哈希、CLI 版本、运行状态和结果路径。

测试先行：

1. 默认配置启用四个 CLI。
2. model_override 未设置时，不向命令注入 --model。
3. 不允许把密钥字段写入 manifest。
4. 无效配置必须给出明确错误。
5. manifest 在 Worker 启动前创建，任何失败也能留下运行记录。

### Phase 2：四个 CLI Adapter 与并行进程运行器

**目的：**以统一接口调用四个原生 CLI，不引入新的 Agent 框架。

计划文件：

- scripts/arena/process.py
- scripts/arena/scheduler.py
- scripts/arena/adapters/base.py
- scripts/arena/adapters/claude.py
- scripts/arena/adapters/codex.py
- scripts/arena/adapters/antigravity.py
- scripts/arena/adapters/opencode.py

统一 Adapter 接口：

- probe()：检查命令和版本；
- build_argv(task, workspace, config)：生成 argv；
- build_env(parent_env, config)：继承必要环境，不记录密钥值；
- parse_output(stdout)：解析最终回答和可用元数据；
- classify_exit(returncode, stdout, stderr)：识别成功、失败、超时、拒绝和部分完成。

权限映射：

- Claude Code：claude -p + --dangerously-skip-permissions + 可用时的 --permission-prompts none + JSON 输出。
- Codex：codex exec + --yolo + --json；最终消息另存文件。
- Antigravity：agy -p + --dangerously-skip-permissions + JSON 输出。
- OpenCode：opencode run + --auto + JSON 输出。

测试先行：

1. 四种命令分别生成正确 argv。
2. 所有命令均不使用 shell=True。
3. 同时启动四个 fake CLI，验证真正并行。
4. 每个 CLI 使用自己的 cwd 和环境。
5. 非零退出码、超时、空输出、无效 JSON、软拒绝均有不同状态。
6. 单个 Worker 失败不影响其他 Worker 的结果收集。
7. 运行器退出或取消时能清理子进程，不留下失控进程。
8. 输出中出现疑似密钥时，日志脱敏且不写入 manifest。

### Phase 3：资料分析工作区与 Git Worktree 隔离

**目的：**保证 Worker 之间和 Worker 与原始资料之间互不干扰。

计划文件：

- scripts/arena/workspaces.py
- scripts/arena/adapters/orca.py（先定义接口，暂不要求完整实现）

Document / Research：

1. 生成输入清单和 SHA-256。
2. 每个 Worker 创建独立目录。
3. 将输入材料复制到各自 input 目录。
4. 输出目录独立。
5. 运行后检查原始文件哈希未变化。

Build：

1. 记录 Git HEAD 和工作区状态。
2. 以同一个基准 Commit 创建四个 Worktree。
3. 检查每个 Worktree 的 HEAD 完全一致。
4. 每个 Worker 只能在自己的 Worktree 中修改。
5. 保留所有候选 Worktree，直到用户确认清理。
6. 不执行远程 push、部署或自动合并。

测试先行：

- 四个 Worker 的 workspace 路径不重复；
- 同一任务的输入哈希一致；
- 修改某一个 Worker 的副本不会改变其他副本和原始资料；
- 四个 Git Worktree 起始 Commit 完全一致；
- dirty working tree 未获明确选择时不能静默继续；
- Worktree 创建失败能清理已创建的临时目录，但不得删除用户原有工作区。

### Phase 4：统一结果协议、匿名化和 Judge 评审包

**目的：**让 ZCode 收到可核验、可比较的结果，而不是四段无法处理的长文本。

计划文件：

- scripts/arena/results.py
- scripts/arena/judge_packet.py
- skills/universal-agent-arena/references/judge-rubric.md
- skills/universal-agent-arena/references/evidence-rules.md

统一结果协议：

- summary；
- findings；
- evidence_refs；
- assumptions；
- counter_evidence；
- confidence；
- unresolved_questions；
- recommendations；
- changed_files / tests（Build 模式）。

评审流程：

1. 冻结四个 Worker 的第一轮输出。
2. 生成随机匿名映射。
3. Judge 输入中去掉 Agent 名称、模型、Provider 和路由信息。
4. ZCode 对照原始资料、代码 Diff 和测试记录核验。
5. 对高风险发现逐项记录接受、否决或待核实理由。
6. Deep 模式可选一轮匿名交叉质疑。
7. 保留少数意见和单一 Agent 独有但证据充分的发现。
8. 形成最终报告、评分卡和争议清单。

测试先行：

- Judge 输入中不出现候选 Agent 名称或模型 ID；
- 随机匿名映射在同一 run 内稳定；
- 一条发现可以关联多个证据位置；
- 无证据的结论不能被标记为已证实；
- 单个 Worker 独有且证据充分的发现可以被保留；
- 多数 Agent 共同提出但证据不成立的结论可以被否决；
- 失败 Worker 不计为零分的成功样本，必须单独标记失败。

### Phase 5：ZCode Skill 集成和自然语言触发

**目的：**让用户不需要理解脚本参数即可使用赛马。

计划文件：

- skills/universal-agent-arena/SKILL.md
- skills/universal-agent-arena/references/orca-integration.md
- scripts/arena.py
- 安装脚本（具体文件名按 ZCode Skill 规范确定）

Skill 应识别：

- “启动赛马模式”；
- “用四个 Agent 分别分析”；
- “对这个任务进行独立复核”；
- “创建四个 Worktree 并进行代码赛马”；
- “比较四个 Agent 的方案并由你裁决”。

默认规则：

- 用户没有指定模式时，根据任务类型选择 Standard 或 Build。
- 用户没有指定参赛数量时，使用本机可用的四个 CLI。
- 不允许把缺失的 Agent 伪装成已执行。
- 任务含糊到无法确定输入目录、目标仓库或验收标准时，只询问最关键的一项。
- 普通任务不展示冗长配置表单。
- 运行结束后给出简洁摘要，并链接到本机完整运行档案。

测试先行：

- ZCode 能发现并调用 Skill；
- Skill 能正确选择任务模式；
- Skill 能调用运行器并读取 run_id；
- Skill 不会把 Worker 失败误报为成功；
- Skill 的最终回答能区分事实、推断、待核实和争议。

### Phase 6：Orca 可选适配器

**目的：**复用已安装 Orca 的 Worktree、终端和 Diff 界面，但不把它变成强制依赖。

先做只读探测：

- command -v orca；
- orca status --json；
- 检查目标仓库是否已登记；
- 检查当前 Orca CLI 的 Worktree 和 Terminal 命令能力。

适配范围：

- 仅 Build 模式；
- 仅使用 Orca 已有 CLI 能力；
- 不调用 Orca 的 Coordinator 逻辑替代本项目的独立赛马；
- 仍由本项目传递同一任务简报、收集输出和执行 Judge；
- Orca 不可用时回退到内置 Git Worktree Adapter。

测试：

- Orca 关闭时，赛马仍可运行；
- Orca 可用时，Worktree 对应关系正确；
- Orca 版本不兼容时不破坏现有 Worktree；
- Orca 适配失败不会影响最终裁判流程。

### Phase 7：验收、回归和发布

**测试集：**

1. Fake CLI 测试：并行、退出码、超时、JSON 解析、进程清理。
2. 文件分析测试：合成合同、凭证和 Excel 样本，检查证据定位与输入保护。
3. Judge 测试：虚假发现、单一 Agent 独有发现、证据不足、冲突结论、模型失败。
4. Build 测试：临时 Git 仓库，四个 Worktree 从同一 Commit 起步，分别修改同一文件，比较 Diff 并验证融合。
5. 真实 CLI Smoke Test：四个 CLI 各执行一个无害任务，确认 Headless / YOLO 参数和输出解析。
6. ZCode 集成测试：用自然语言启动一次完整赛马。
7. Magpie 测试：验证四个 CLI 都使用当前本机路由；不修改 Magpie 配置。
8. Orca 可选测试：有 Orca 和无 Orca 两种环境都通过。

发布门禁：

- Critical = 0；
- Important = 0，或每个未解决项均有明确的用户批准和限制；
- 四个 CLI 的状态均真实可追溯；
- 输入资料没有被修改；
- 代码任务没有自动 push / merge；
- 匿名 Judge 和证据核验通过；
- 所有测试结果真实记录；
- README 和安装文档与实际实现一致。

## 5. V1 优先级与暂缓事项

| 优先级 | 内容 |
|---|---|
| P0 | 四个 CLI 预检、Headless / YOLO、Magpie 模型继承 |
| P0 | Python 标准库并行运行器 |
| P0 | Document / Research 隔离 |
| P0 | Build / Git Worktree 隔离 |
| P0 | ZCode 匿名 Judge 和证据核验 |
| P0 | 运行档案、失败和超时管理 |
| P1 | 历史战绩和固定 Track Benchmark |
| P1 | Orca Worktree / Terminal 可选适配器 |
| P2 | 多裁判、自动权重校准、可视化 Dashboard |
| P2 | Windows / Linux 跨平台安装体验 |

## 6. 风险与控制

| 风险 | 控制 |
|---|---|
| YOLO 执行危险命令 | 隔离工作区、禁止外部副作用、只对可信任务启用 |
| CLI 升级导致参数变化 | 版本探测、Adapter 测试、失败即停止 |
| Magpie 路由变化 | 模型继承，不硬编码模型；记录可验证的实际路由 |
| 四个 Agent 共享同一底层模型 | 可选检查 CLI / Magpie 元数据；无法确认时标记，不宣称模型多样性 |
| 模型输出被相互影响 | 第一轮完全隔离，完成后才匿名交叉评审 |
| Judge 被候选答案带偏 | Judge 先看原始资料，后看匿名候选 |
| 多数票产生共同错误 | 逐条证据核验，不以票数认定事实 |
| 原始企业资料被修改 | 每个 Worker 使用独立输入副本，运行前后哈希核验 |
| 代码互相覆盖 | 同一基准 Commit、独立 Worktree |
| 运行结果丢失 | 先创建 manifest，原始输出持续写盘 |
| 日志泄露企业资料或密钥 | 本机存储、日志脱敏、不提交 Git |

## 7. 实施顺序裁定

严格按照 Phase 0 → Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 7 执行。

Phase 6 Orca 适配器可以在 V1 核心流程通过验收后再做，不得阻塞核心赛马。

本计划只定义实施顺序和验收要求；在设计文档获用户审阅之前，不开始创建运行器或修改用户的全局配置。
