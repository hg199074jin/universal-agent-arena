# 09 任务拆解、依赖与里程碑

以下 0.5–2 人日为建议任务大小（非固定工期、Agent 完成时间预测或用户截止）；实际可按 PoC 拆分，不能删验收。每个切片对应小 commit/可审阅 PR；独立任务可并行，涉及同一权威 writer/状态契约的改动串行整合。

| ID | 子任务（建议大小） | 依赖 | 主要文件/交付 | 验收 |
|---|---|---|---|---|
| A01.1 | 代码/历史测试/平台基线 0.5 | 无 | baseline.md、版本/命令/实际结果 | T00 |
| A01.2 | B01–B09 RED 核查、细化计划 1 | .1 | preflight.md、traceability.md；明确延期 B07/B08 | T01–08计划 |
| A01.3 | 独立架构/安全/QA 预审 0.5–1 | .2 | review disposition；G0 | G0 |
| P01 | 单写者/伴生锁/canonical hash/读边界最小 PoC 1–2 | G0 | 临时 stream、真实并发/崩溃夹具 | T09/T11 |
| P02 | 注册/墓碑/intent 与索引重建最小 PoC 1–2 | P01 | catalog/replay、恢复负例 | T10/T12–14 |
| P03 | telemetry 四路压测及 reducer 骨架 1 | P01 | T15 基线、独立状态机 | T15/T16 |
| P04 | 一次性 code/实例会话最小 PoC 0.5–1 | G0 | 本机 HTTP 测试、跨页/实例 | T22/T23 |
| A02.1 | 单一候选资格、quorum、体积限制 1 | G0 | results/scheduler/runner/schema | T01/T08 |
| A02.2 | config precedence、check-only preflight、模型 provenance 1–2 | G0 | config/preflight/CLI/Skill | T02–04 |
| A02.3 | 进程/cleanup、稳定匿名 slot、状态 reducer 1–2 | P01/P03 | process/scheduler/state/judge_packet | T05–07/T16 |
| A03.1 | 整合 durable events、artifact 发布、catalog 注册/锁 1–2 | G1/A02骨架 | runtime/storage/manifest/runner | T09–13 |
| A03.2 | SQLite 只读投影、版本重建、legacy adapter 1–2 | .1 | projection/catalog/doctor | T14/T27 |
| A03.3 | 权威/遥测分轨、intent/result、恢复对账 1–2 | .1 | telemetry/recovery/runner | T12/T15 |
| A04.1 | 单路 cancel/replay/幂等及 CLI兼容 1–2 | A02/A03 | runner/scheduler/workspaces/CLI | T17/T18/T29 |
| A04.2 | 最小 API、SSE、匿名/冻结投影 1–2 | .1/A03 | web/app/views/sse | T19–21 |
| A04.3 | 认证、目录授权、Cookie/CSRF/错误 1–2 | P04/.2 | auth/安全测试 | T22–24 |
| A05.1 | 任务页 + 实时运行 1–2 | A04 | web/任务组件 | T25/T19 |
| A05.2 | 匿名评审页文本/Diff/现有裁决 1–2 | A04 | web/评审组件 | T26/T20/T21 |
| A05.3 | 历史页、中文/键盘、构建打包/Skill入口 1–2 | .1/.2/A03 | web/历史、静态资源、usage | T27–29 |
| A06.1 | 全量自动化/故障注入/安全独立复核 1–2 | A05 | 测试报告、必要 CI | T00–29 |
| A06.2 | macOS 真实 CLI Document+Build/浏览器 1–2 | .1 | 实机报告、受限项 | T30 |
| A06.3 | Windows 真实 CLI Document+Build/锁/浏览器 1–2 | .1 | 实机报告、受限项 | T31 |
| A06.4 | clean install/回滚/最终审阅、Gate A 0.5–1 | .1–.3 | acceptance/traceability/release/unresolved | T32/Gate A |

G1 在 P01–P04 完成且独立核验后（必要 A02 PoC 可并行）；正式 A03 不在 G1 前大规模改造；A02 的无关可独立修复项可先做。A03/A04 必须共享唯一 Core 写入和配置来源；A05 不提前建完整 UI。A06.2/.3 可并行实机，由实际具备环境的执行者运行；无环境时记 BLOCKED，不能用模拟平台冒充。测试基线与最终 fixture/验收口径冻结，后续变更经独立审阅。

每个子任务退出：需求与验收 ID 明确、RED/GREEN 证据、变更范围、测试/限制、commit、回滚；P0/P1 当前范围关闭。交付分支保留小步提交；Gate A 后停止，用户决定合并与 B-a。若完整实机被阻断，完成其余任务、发布诚实的 PARTIAL 报告，等待真实环境补验收。
