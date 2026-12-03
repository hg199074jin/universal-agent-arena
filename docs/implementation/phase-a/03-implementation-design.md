# 03 技术设计与实现指导

## 基线模块地图（已存在，先读再改）

| 现有路径 | 当前职责/切入点 | Phase A 改造 |
|---|---|---|
| scripts/arena.py | argparse: start/status/wait/cancel/preflight/verify/freeze/reveal/_run | 保持参数及兼容输出；新增最小 web/doctor/replay/slot cancel 拟议命令 |
| scripts/arena/config.py | ArenaConfig、AgentConfig、load_config、select_workers | 单一配置解析、来源、限额与 Quick 轮换 |
| scripts/arena/preflight.py | 模型期望检查/修复 | check 与 repair 分离，默认不写全局，opt-in备份 |
| scripts/arena/manifest.py | Run、create_run、save_manifest/save_public_status、update_worker_status | 以权威事件为写入口，manifest/status 作派生兼容文件 |
| scripts/arena/runner.py | start_run/load_run/refresh_run_state/run_existing/cancel_run | 统一 Core 状态转换、注册、attempt、replay/recovery |
| scripts/arena/scheduler.py | WorkerSpec/WorkerResult.eligible、Scheduler | 单槽调度/取消、进程意图与结果、限额 |
| scripts/arena/results.py | parse_worker_result、determine_quorum、finalize_results | 单一 eligibility，不覆盖先前清理/验证失败 |
| scripts/arena/process.py | pid_start_token、cancel_process、terminate_process_group | 进程身份/树清理及 Win/POSIX 验证 |
| scripts/arena/workspaces.py | 输入快照、独立目录、Git worktree、验收 | 同基准重跑、原候选不可变、限制及 hash |
| scripts/arena/judge_packet.py | 匿名 packet、verify/freeze/reveal | 稳定 slot、投影门禁及哈希；保留外部裁判 |
| scripts/arena/adapters/*、opencode_worker.py | 既有 CLI 能力 | 不改模型路由；仅必要事件/能力和错误记录 |
| scripts/arena/schema.py、schemas/worker-result.schema.json | business JSON | V1 schema兼容；大小/深度/路径限制 |
| skills/universal-agent-arena/SKILL.md | 自然语言宿主入口 | 新入口提示、配置一致、不能读私有 mapping |
| tests/unit、tests/integration/test_runner.py、tests/fixtures | 原测试与 fake CLI | 扩展回归，不删原负例 |

建议增加 scripts/arena/runtime/{events,locks,state,attempts,recovery,telemetry}.py、storage/{catalog,projection}.py、web/{app,auth,views,sse}.py；可按现有布局微调，避免全盘搬迁。web/ 放静态前端及构建；schemas/ 新增 event/config/API schemas，tests/security 与 e2e 用于负例。A 不预建 evidence、benchmark、Task Pack、合成模块。建议 FastAPI + React/TS 最小实现，轻量文本/Diff；第三方依赖需 PoC 与明确授权/锁版本，CLI-only 不 import web 依赖。可选技术替代须记录理由，不改变冻结边界。

## 数据/调用链

```mermaid
flowchart TD
 U[Skill / CLI / Web] --> C[Core command handler]
 C --> L[伴生锁 + 状态版本校验]
 L --> A[artifact 原子落位]
 A --> E[权威 events.jsonl / catalog]
 E --> R[Runner / Scheduler / adapters]
 R --> E
 R --> T[有界遥测 / lease]
 E --> P[SQLite projector]
 E --> S[匿名 SSE 投影]
 T --> S
 P --> W[三页 Web 只读查询]
 S --> W
```

Web mutation 只调用 Core，不直接改 SQLite 或 legacy manifest；CLI-only 共用 handler。Core 命令执行先持久化 intent，外部副作用在锁外执行，结果再写入权威事件。前端查询从投影获得列表，关键审批/状态读权威日志，不受过期索引授权。

## 关键实现伪代码（非现有函数，供参考）

```python
def append(stream, command):
    with companion_lock(stream):   # 独立 .write.lock
        state = replay_or_verified_checkpoint(stream)
        existing = state.find_idempotency(command.key)
        if existing:
            return same_payload_or_conflict(existing, command)
        check_expected_version(state, command)
        validate_transition(state, command)
        ref = publish_immutable_artifact_if_needed(command)
        event = make_event(state.last_seq + 1, state.last_hash, command, ref)
        append_complete_line_flush_fsync(event)
    notify_projector_best_effort(event)
    return event  # only after durable commit
```

canonical serialization、写入/读边界详见 06；不在锁内执行 CLI、网络、耗时索引或遥测。完整行 CRC/hash 错误 fail closed，只有最后不完整行可在独占锁下备份修复。读者拿短锁确定 committed byte boundary 后释放再解析；snapshot checkpoint 必须验证最后 seq/hash。哈希链非防同账号恶意篡改保证。

注册：全局锁→受控 run 路径→初始事件 durable→RUN_REGISTERED durable→可调度；catalog 不复制 run 状态。重试用创建 key/摘要判等；未注册残留只能 doctor/recovery 显式处理。删除先 tombstone 后清理，失败可重试。只从 catalog 发现新 run；legacy 通过明确路径的只读适配。

单路重跑：冻结候选前，校验 slot/attempt 状态→同一 task/input/配置 hash 的新 attempt→独立工作区→仅该槽排队；原 attempt immutable；冻结之后拒绝原场替换（子 run 后续能力，A 允许明确拒绝）。同一槽不并行两活跃 attempts。取消 PID+start token，不能仅靠 heartbeat。进程不明不重发。全局调度协调和 slot 互斥由权威事件及锁决定，SQLite 不承载租约/锁。

eligibility = 进程成功且 returncode=0 且 cleanup_verified 且 business schema valid 且 source/snapshot integrity valid 且（Build 时独立验收 PASSED）；其他理由逐一记录，不在 finalize 重算覆盖上游失败。文档模式按适用条件判断，不能硬套 Build gate。0/1/2+ 有效候选遵循 V1 quorum；不将 Quick 少一候选标四选手成功。

状态机骨架：Run、Attempt、DeliveryVersion、BlindState 为独立实体，详见 06。A 的正式 workflow 只到 V1 既有裁决/揭盲；DeliveryVersion 只做 reducer/schema/fixture，不实现合成、导出器或人工改判 UI。不得引入第二 Runner 或将未来 Review/Deep 用占位页面假装可用。

## 三页 UI 约束

- 任务页：显式授权的本机目录、task 文本或文件、Document/Build、Quick/Standard、配置引用、任务状态/真实时间/槽状态、整场与单槽取消及失败重跑；不接受任意 shell。缺少安全目录选择器时使用 CLI 授权 handle，不默认遍历 HOME。
- 评审页：匿名候选卡+并排文本/Diff、真实已有评分、原 V1 packet 与证据结果的安全投影；没有裁判输出显示等待 ZCode。允许既有 freeze/reveal 后查看；不让浏览器直接读取 judge 私有目录、raw log 或任意路径。Diff 做内容安全渲染，不宣称 HTML sanitized 就能阻止模型身份泄漏，加入身份标记负例。
- 历史：注册 run 列表、过滤状态、跳转，旧 V1 显式只读，索引重建提示。无第四页面、Agent 配置编辑器或图表。中文、空/错误/缺席、窄屏及键盘验证。

## ADR 速查

ADR-001 日志唯一真相源，R13–R15 分轨/重建/伴生锁；ADR-002 三独立生命周期；ADR-003 锚点（B-a）；ADR-004 Deep 预算（B-b）；ADR-005 Tier1/2 隔离（A 仅 Tier1，不宣称 strict）。R16 会话作用域 A、Review 身份体验 B-a。禁止通过“更简单”改回 SQLite 权威、数据文件锁、先揭盲后融合、全局自动修复或不留痕重试。

PoC 必须小：临时目录、合成事件、fake CLI、最小本地 HTTP 握手，测试 G1 后重用可用代码；不要在 PoC 阶段实现全部页面。详见 09。
