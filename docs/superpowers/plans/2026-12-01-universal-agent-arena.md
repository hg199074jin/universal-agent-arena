# Universal Agent Arena 实施计划

- 对应设计：docs/superpowers/specs/2026-12-01-universal-agent-arena-design.md
- 日期：2026-12-01
- 状态：审阅修订版 0.2；本计划不代表已开始代码实现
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

- Python 3.11+ 标准库、JSON 配置、系统 Git。V1 正式宿主 macOS；Linux/Windows 仅做可移植设计和分支测试，后续真实 Smoke Test 再宣布支持。
- 所有命令探测统一 shutil.which()，解析可信绝对入口。Windows 若仅有 .cmd/.bat，不能假定 shell=False 可安全执行：优先原生 exe 或可信解释器+固定入口，未验证安全参数传递则标记不支持；不使用 shell=True 拼接任意内容。
- 每个 Worker 相同只读 TASK.md，argv 仅传固定短提示、无 TTY、stdin 关闭；CLI 原始信封和业务结果分离。
- 默认继承本机模型、Provider 和 Magpie 启动方式，模型不写死；默认环境继承加 denylist，严格 allowlist 需显式启用并验证必要变量；不记录密钥值、不修改全局配置。
- POSIX start_new_session=True；超时/取消先 killpg(SIGTERM)，5 秒宽限再 SIGKILL，并检查进程组及已知后代；逃逸进程不能保证清理，标记 CLEANUP_UNVERIFIED。Windows 预留 CREATE_NEW_PROCESS_GROUP + taskkill /PID <pid> /T /F（或经过验证的 Job Object），确认 PID 身份和树状态；仅 best-effort，不保证脱离进程组后代退出。未经验证不启用 Windows 正式执行。
- YOLO 按 CLI 选择并通过设计第 6.1 节运行门禁；无外部隔离的高风险全权限执行不得启动；不擅自提权或安装隔离软件。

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
          verification.py
          results.py
          judge_packet.py
          adapters/
            __init__.py
            base.py
            claude.py
            codex.py
            antigravity.py
            opencode.py
            orca.py               # Phase 6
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

文件：docs/validation/local-preflight.md（脱敏结果，不提交凭据/真实机器路径），后续 tests/fixtures/fake-cli。

- [ ] 用 shutil.which() 解析 claude/codex/agy/opencode；记录版本和 --help（包括子命令 exec/run），确认 CLI 启动入口、Magpie 包装器/环境、Python 与 Git。POSIX 检查非 root；ZCode Shell/Skill 路径及权限实测。
- [ ] 无害测试：各 CLI 在临时工作区读取 TASK.md、写 output/result.json、执行一个无副作用命令，验证终态、解析、无人工等待。先验证安全受限/隔离环境，不以测试为由解除全机保护。
- [ ] Codex 在非 Git 目录验证 --skip-git-repo-check；探测 --output-schema 与 --output-last-message。
- [ ] Claude 检查 --permission-prompts none（文档 v2.1.259+）及 --max-turns；不支持时实测旧版拒绝/无等待行为；不可用则停该适配器。
- [ ] agy 检查 --print-timeout、--json-schema、模式及 Artifact 审核；验证 WAITING/认证阻塞检测；不自动改全局策略。agy models 检查当前账号实际可用模型，不假设特定模型可用。
- [ ] OpenCode 检查 --auto、JSON 事件与明确 deny 的实际行为。
- [ ] 只读确认实际 Magpie 路由和不同模型/Provider（可可靠获取时）；不通过裸二进制绕过必要包装器；无法确认标记 model_diversity_unverified，重复标 MODEL_DIVERSITY_LOW。
- [ ] Orca 可选探测 shutil.which("orca") 与当前帮助、status 支持；不依赖 Orca。
- [ ] 记录各 CLI AVAILABLE / BLOCKED / MISSING / UNSUPPORTED 及证据。≥2 个可用可继续 Phase 1–5，其余用 fake-cli；不足 2 个只能继续离线单元开发、不能声明真实赛马可用。正式四 CLI 发布必须四个均通过实际 Smoke Test。

验收：记录命令、版本、可用参数、非交互/退出状态、路由证据来源和限制；不记录密钥或真实企业资料。

### Phase 1：配置、任务协议和运行清单

文件：scripts/arena/config.py、manifest.py；config/agents.example.json；schemas/run-manifest.schema.json、worker-result.schema.json；references/task-brief.md、worker-contract.md（均在 skills/universal-agent-arena/ 下）。

- [ ] RED：测试默认 4 选手、max_concurrency=4、quick_workers 优先/轮换、model_policy=inherit、model_override=null；不传固定模型参数；环境 denylist/strict allowlist 冲突拒绝；无效配置报错；密钥字段不落盘。
- [ ] RED：测试分阶段超时 900/300/300 秒（可配置）、max_turns/max_budget_usd 可空、输入限额 1 GiB/2000 文件；三维 race_type、workspace_type、review_depth 独立，Quick 只是数量预设。
- [ ] 实现配置校验和原子 manifest/public-status 持久化；私有 manifest 不存盲映射。先创建 run 再启动 Worker，异常可追踪。默认禁止秘密或个人模型配置进入仓库。
- [ ] 冻结设计第 11.1 节的 schema_version 及字段；实现标准库支持的 JSON Schema 子集，未知关键字拒绝；fixtures 覆盖合法、缺字段、错误类型、额外字段、路径越界。Phase 4 只消费该版本。
- [ ] GREEN：python3 -m unittest discover -s tests -v；本阶段测试通过后提交。

### Phase 2：四个 CLI Adapter、并行进程与长任务运行器

文件：scripts/arena/process.py、scheduler.py、adapters/{base,claude,codex,antigravity,opencode}.py、scripts/arena.py。

统一 Adapter 接口：probe() -> Capability；build_argv(task_path, workspace, config, capability) -> list[str]；build_env(parent_env, config) -> dict[str,str]；parse_output(stdout, stderr) -> Envelope（终态、最终消息、usage）；classify_exit(returncode, envelope) -> ProcessStatus。传固定短提示，业务文件不从事件流拼接。能力字段须包含 noninteractive/permission/structured_output/max_turns/budget/timeout 的支持证据。

- [ ] RED：四个 argv 与本机能力矩阵一致；Codex Document 加 --skip-git-repo-check，Build 不加；原生 schema 参数仅在能力支持时用；Claude --permission-prompts none 按探测，agy 非 plan 且 --print-timeout 不超剩余时间，OpenCode --auto 按探测。没有参数时不虚构支持、不回退交互。测试 Magpie 包装器/环境保留及不静默直连。
- [ ] RED：fake-cli 并发峰值 ≤ max_concurrency；四份 TASK.md 哈希相同，argv 无真实任务/源目录，cwd 唯一；无 TTY，stdin 关闭。测试退出码、WAITING、限流、超时、空/截断 JSON、压缩摘要及多个事件，只接受明确最终回复。
- [ ] RED：POSIX 子孙进程超时/取消时 TERM→KILL，检测残留及不可确认清理；Windows 分支 mock，.cmd 未经可信解析拒绝；父进程崩溃不自动重发。模拟大日志及预算/轮数上限，无法硬限制费用时报告 unsupported。
- [ ] 实现 start/status/wait/cancel：独立本机 runner 进程、原子心跳/终态、超时有界 wait（不取消任务）、公共 stdout 仅匿名/聚合状态与路径。取消只作用于本 run，校验 PID 和启动身份。start 不返回 Worker 真实映射，私有日志持续落盘。
- [ ] 实现按能力透传 max_turns/max_budget_usd、分阶段硬超时；遇到 WAITING/审批或认证失败标 BLOCKED，运行器不自动操作登录或改权限。进程树清理结果入档，日志体积有限、脱敏、权限保护。
- [ ] GREEN：python3 -m unittest discover -s tests -v；真实 CLI Smoke Test 独立记录。通过后提交。

### Phase 3：资料与代码工作区、独立验收

文件：scripts/arena/workspaces.py、verification.py；tests/fixtures/sample-documents/、sample-git-repo/。

- [ ] RED：输入 >1 GiB/2000 文件、空间不足、长路径、symlink（内外链均拒绝）、特殊文件、复制中变化及源哈希变化，须在合理时点阻断/标记异常；随机 cwd/只读 TASK.md 与 input/，不同副本哈希一致；CoW 不支持时普通复制、禁止 hardlink。
- [ ] 实现输入清单、短 UUID 目录、CoW 探测和回退、最坏空间检查、原件前后哈希；原件路径仅私有；只读不是安全沙箱。验证第 6.1 节外部隔离门禁，无法验证则受限执行或 BLOCKED。
- [ ] RED：Git Worktree 同 HEAD；dirty 默认阻断，明确选择 HEAD 才继续；V1 不自动 stash/快照/复制 untracked。测试缺失 node_modules/.venv、setup 失败及独立 setup 计时；共享可写依赖拒绝。
- [ ] 实现可信 bootstrap_argv、可选验证后的只读依赖复用及独立时限；保留候选 Worktree，失败只清理本次创建的资源。
- [ ] RED：Worker 篡改 tests/ 或配置、跳过断言、伪造 stdout；运行器独立 acceptance_argv 失败必须拒绝通过；未追踪变更须纳入 Diff；冻结后修改被检测。外部验收夹具与可信测试命令优先，测试不可信标 TEST_INTEGRITY_REVIEW_REQUIRED。
- [ ] 实现候选快照/哈希、独立验证副本、测试和配置 Diff、退出码与脱敏验收结果；不得依赖 Worker 自报。融合在独立集成工作区，由 ZCode 或独立 Synthesis 执行，完整重验。
- [ ] GREEN：python3 -m unittest discover -s tests -v；原始资料及主工作区完整性检查通过。提交。

### Phase 4：业务结果校验、盲审包、Judge

文件：scripts/arena/results.py、judge_packet.py；skills/universal-agent-arena/references/{judge-rubric,evidence-rules}.md；tests/fixtures/fake-cli/。

- [ ] RED：消费 Phase 1 冻结 Schema，不重复定义字段。合法 output/result.json 优先；文件缺失或非法 → 明确最终回复完整/唯一围栏 JSON（parse_degraded=true）；仍非法 → unstructured_fallback，schema_valid=false；无结果 NO_USABLE_RESULT。文件与 Markdown 冲突记错，以 JSON 为准。进程状态/parse/schema/verification/eligible 独立。
- [ ] RED：0 个有效候选 FAILED_NO_VALID_CANDIDATE；1 个 DEGRADED_SINGLE_CANDIDATE（仅核验，不排名）；≥2 正常比较，缺席标 PARTIAL_QUORUM。失败/文本降级不计 quorum 或胜率。
- [ ] RED：在 fake-cli 日志、结果、路径、分支、Co-Authored-By、自报身份及 Diff 注入身份标识；公共状态和 judge/packet 不泄露映射/原始信封；实质证据不能被误删；不可清洗则标 BLIND_COMPROMISED/residual_identity_risk。manifest 与 blind-map 分离；未冻结 verdict.md 和 scorecard.json 时 reveal 拒绝，冻结后才生成映射统计；改判留痕。
- [ ] 实现独立 workers/<worker_id>/ 私有档案与 judge/packet/index.md、分候选 JSON/Markdown/Diff/验收结果；匿名映射随机、稳定且仅私有。禁止 Judge 读取私有文件/真实工作区。通过匿名槽位请求脱敏复验。
- [ ] RED：定向回查证据（孤立有效发现保留、多数错误拒绝、资料缺失不定性、超长报告按索引分块）；大目录先基线后回查，不要求全量装入上下文。
- [ ] RED：Deep 质疑新会话、独立只读副本/受限权限；round2-critiques/ 原始与清洗归档，候选哈希不变；权限无法满足则显式跳过，不污染第一轮。
- [ ] 实现 Judge 指引、基线/核验记录、评分冻结与 reveal；如果上下文提前知道身份且无法新建干净 Judge，则明确非盲审。最终报告区分已证实、待核实、争议、否决、降级和独立验收不足。
- [ ] GREEN：python3 -m unittest discover -s tests -v；记录盲审泄漏回归与证据反例。提交。

### Phase 5：ZCode Skill 集成和自然语言触发

文件：skills/universal-agent-arena/SKILL.md、references/（任务/裁判规范）、scripts/arena.py；按实机确定 Skill 安装入口。

- [ ] 使用 Superpowers writing-skills 的 RED/GREEN/REFACTOR：先运行未加载 Skill 的压力场景（提前泄露、跳过证据、失败当成功），记录基线；再编写 Skill 并用同场景验收。
- [ ] RED：自然语言“启动赛马”“四个 Agent 分析”“同一需求独立开发”可触发；默认 Mission/Document 或 Build/Standard，Quick 轮换；输入不明确只询问必要项，风险与授权门禁不跳过。
- [ ] RED：长任务 start 后只读 public status/wait，等待超时可恢复，不重复启动；Judge 先基线后按包索引查证，拒绝提前 reveal 或读取私有身份；失败按 quorum 报告。
- [ ] 实现 Skill 精简入口、命令用法、分块审阅、裁决后揭盲、异常和手工恢复指引。安装只在本机用户授权目录，不改 Magpie/CLI 全局设置。Orca 说明移至 Phase 6。
- [ ] GREEN：本机 ZCode 真正触发、收集、裁决至少两名；四 CLI 全量正式门禁另在 Phase 7。提交。

### Phase 6：Orca 可选适配器（V1 核心验收后）

文件：scripts/arena/adapters/orca.py、skills/universal-agent-arena/references/orca-integration.md。

- [ ] 探测 shutil.which("orca")、帮助、版本及可用状态接口，不猜测固定 flag；仅 Build 工作区/可视化复用。
- [ ] RED：Orca 未运行/版本不兼容，启动前回退内置 Git Worktree；候选已启动后失败则保存状态，不重复执行。
- [ ] 实现可选 Orca Worktree 管理，仍由 Arena 统一短提示、独立执行、状态/盲审和裁判；评审前不向 Judge 显示真实 Worktree/终端。用户人工查看可能导致自我破盲，明确记录。
- [ ] GREEN：有/无 Orca 的测试；不可用不阻断核心。真实接口验收通过后再发布。

### Phase 7：验收、回归和发布

- [ ] 执行完整单测与 fake-cli 集成：CLI flags、长任务生命周期、进程树、并发/预算、三层解析、quorum、输入完整性、盲审泄漏、拒绝早期 reveal、测试防篡改和独立融合。
- [ ] Document 合成审计夹具（唯一有效发现、多数错误、证据缺失）；Build 临时 Git 仓库（同 HEAD、dirty、依赖初始化、篡改测试、冻结验收）。不使用未授权企业资料。
- [ ] macOS 四个真实 CLI Smoke Test（含非 Git Codex、Claude 版本、agy Artifact、OpenCode --auto、Magpie 路由、受控无人值守）；真实 ZCode 自然语言端到端；无 Orca 核心验证。Orca 后续单独验收。
- [ ] 审查所有设计第 14 节要求与测试证据；Critical/Important 未关闭则不发布正式版；缺失 CLI 或平台只能报告受限状态，不能虚报通过。Windows/Linux 真机未验收则标未支持。
- [ ] 验收报告记录实际命令、结果、失败与未验证项；源码和文档一致，无真实资料/密钥；用户确认前不自动合并、push 或部署候选代码。

## 5. V1 优先级与暂缓事项

| 优先级 | 内容 |
|---|---|
| P0 | macOS 预检、四 CLI Adapter、模型继承/权限门禁、非 Git Codex |
| P0 | 运行器、并发/超时/取消/长任务、隔离和独立验收 |
| P0 | 业务 Schema、降级/quorum、盲审分层、证据回查、Skill |
| P1 | Track Benchmark、历史战绩、Orca 可选后端 |
| P2 | Windows/Linux 真实发布验收、多裁判、Dashboard |

## 6. 风险与控制

| 风险 | 控制 |
|---|---|
| YOLO 破坏宿主/其他候选 | 外部隔离门禁，副本/Worktree 仅防误操作，未验证则受限或停止 |
| CLI 参数/路由漂移 | 本机帮助+Smoke Test，继承配置，记录实际模型；不支持明确标记 |
| 大资料/链接/磁盘 | 数量及字节阈值，空间预算、CoW 回退、拒绝链接、前后哈希 |
| 长任务/孤儿进程/费用失控 | 持久状态、进程树清理、并发、轮数/预算能力、分阶段超时；限制不支持时披露 |
| 盲审自泄密 | public/private 分离、匿名包、先冻结裁决后 reveal、泄密标志 |
| 结构化输出错误 | 文件优先、合法 JSON 兜底、文本仅线索，状态与 quorum 独立 |
| 测试伪造/融合污染 | 独立验证副本、冻结验收、测试配置 Diff、独立融合重验 |
| 数据外传 | 授权、最小凭据、私有档案、禁止自动上传；不宣称本地 CLI 等于本地模型 |

## 7. 实施顺序裁定

严格按照 Phase 0 → Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 7 执行。

Phase 6 Orca 适配器可以在 V1 核心流程通过验收后再做，不得阻塞核心赛马。

本计划只定义实施顺序和验收要求；尚未实现或在真实本机验收。设计审阅后从 Phase 0 开始，不擅自修改全局配置。
