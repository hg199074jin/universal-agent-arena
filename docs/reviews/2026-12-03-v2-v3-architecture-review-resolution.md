# Universal Agent Arena V2—V3 架构审阅裁定记录

- 日期：2026-12-03
- 原规范：v1.0 @ 571427491f1f22117820343d2d0abb3df6df606d
- 修订规范：[v1.1 产品架构设计规范与分阶段实施方案](../superpowers/specs/2026-12-03-universal-agent-arena-v2-v3-product-architecture.md)
- 修订正文提交：2dc1fc4dd63eebf6eb25dcc25a8929aab95a12d1
- 状态：设计裁定及文档修订；无新代码、测试或真实环境验收结论。
- 范围：保留已批准的 M01–M10，不纳入账户、订阅、计费等商业基础设施。

## 1. 核心审阅意见裁定

| ID | 审阅问题 | 裁定 | 修订位置与约束 |
|---|---|---|---|
| R01 | 双权威真相源、SQLite 损坏无法完整重建 | 采纳方案 A，拒绝方案 B 与双写 outbox | §4.1：每个 run 的 append-only events.jsonl + immutable artifacts 为真源；全局 catalog 持久化轮换、配置/黄金集等跨 run 业务事件；SQLite 纯派生索引，不能授权写操作或调度锁。补充单写者、跨进程锁、hash chain、fsync、截断恢复、外部 intent/result、重建及删除。Gate A 故障注入。 |
| R02 | 本地同账号无法防恶意访问与严格隐藏验收矛盾 | 采纳分级；进一步明确验收代码本身也不可信 | §9、§10、§14.1：Tier 1 防误读+post-run 独立验收，不声明严格 held-out；Tier 2 可选容器/VM/等价 OS 隔离，仅通过负例后标 verified。Active Judge 默认只读 API/MCP 工具，禁任意 Shell/文件读写；高风险必须 Tier 2 或阻断。网络访问与模型路由不能自相矛盾。 |
| R03 | LLM 不稳定输出 PDF bbox 等坐标、claim 粒度不一致 | 采纳逻辑锚点+多对多映射 | §5.1、§7.1、§8、§13：Ingest 冻结短锚点及原件映射、hash、可读包；Worker 引用 anchor_id；确定性预分桶后有限语义归并，保留歧义和原始命题。claim_id 只在本场/attempt 内唯一；跨 trial 以人工冻结 Oracle Point ID 去重统计，防拆分刷 TP。 |
| R04 | 先揭盲后融合及人工改判回环缺失 | 采纳，增加独立 BlindState | §5.2、§6.1、§9、§10：Run/DeliveryVersion/BlindState 分离；默认先盲态合成、核验、预览再揭盲；允许盲态交付及用户明确提前揭盲（仍须冻结）；改判新交付版本，旧版 stale，重新验收和批准，不回退 Run 或覆盖裁决。Direct/Review/Team 不伪造排名。 |
| R05 | Deep 调用数量爆炸与限流脆弱 | 采纳并量化初始护栏 | §8.1、§9：共享 Baseline Pass，Top-K=5、最多2名挑战者、单轮质疑、至多1次修正；默认4+1+2+1+2+1=11逻辑调用，预留1，总上限12；1800秒、并发4。实际 API 请求、CLI 外层 invocation、内部 turns/token 分别计量，未知不得宣称可硬控。预算不足保留未决，不跳过必要 gate，不自动重发未知请求。 |

## 2. 阶段范围裁定

| ID | 建议 | 裁定与变更 |
|---|---|---|
| R06 | Phase A Web 从七页裁为三页；旧 run 不强制迁移 | 全部采纳。§6、§15：只做创建/实时进度、匿名并排评审、极简历史；其他页面延后。旧 V1 仅 legacy 只读展示，不造历史事件、V2指标。 |
| R07 | V2.0 拆分 V2.0a 与 V2.0b | 全部采纳。§2、§15：B-a 轻量 MD/CSV/XLSX/文本 PDF/Git/Test L1–L2、Rule+Evidence/Domain、MD/JSON Winner/简单 Fusion、Build Winner 独立验证。B-b DOCX、L3–L4、Deep、裁判团、Office/PDF 导出、人工复核及 Apply。严格隔离和代码 Fusion 作为独立可选能力，不阻断可信本地核心。 |
| R08 | Review 和通用 HTTP API Adapter 提前 | 全部采纳。§4.2、§9、§11、§15：V2.0a 实现 Review 1+1，不排名；支持显式 OpenAI/Anthropic-compatible profile、Magpie endpoint，能力探测、凭据保护、使用量来源及错误处理。不替换已有四 CLI，不新增付费服务依赖，不绕过供应商条款。 |

## 3. 工程细节裁定

| ID | 建议 | 裁定与变更 |
|---|---|---|
| R09 | 本地浏览器认证握手 | 采纳一次性交换码 + fragment 清除 + 同源 POST + HttpOnly/SameSite=Strict Cookie；§6.3。补充 TTL、原子消费、Host/Origin/CSRF、CSP/no-store、退出及重启失效、HTTP 不虚称 Secure，Gate A 验证重放/过期。 |
| R10 | 重型解析及跨平台中文 PDF | 采纳轻量解析优先，Docling/OCR 可选扩展进程；§4.2、§7、§10。Typst 与 HTML+浏览器打印/可选 Playwright 并列 PoC，未锁死具体渲染器；字体、表格、分页、安装、许可由实际验收决定。 |
| R11 | 大输入消费协议 | 采纳。§7.1：Manifest Summary、按文件/页/表/范围分页读取、字节/token限制、覆盖/截断记录、原件按需核对，不全量注入上下文，不把未查阅资料视为已覆盖。 |
| R12 | Build 全自动 Fusion 范围过大 | 采纳。§10、§15：Build 默认 Winner，B-a 提供独立验收与 Diff，B-b 才加审批 Apply；多分支代码 Fusion 仅实验性 opt-in（局部 hunk 或单 Agent 重写），融合后再验收，冲突失败保留 Winner。禁止自动全量 Merge。 |

## 4. 追加的设计决定与边界

- 事件日志需要保留非 Run 全局业务数据，否则 SQLite 删除后仍无法恢复；这不是新增第二权威 DB。旧 V1 不保证能恢复当时未记录的状态。
- 盲态不是安全隔离；Tier 1 的工具只读不能阻止同账号 CLI 恶意读取其他路径。Tier 2 不能仅靠 Docker 已安装来宣称验收通过。
- 12 次为逻辑模型任务预算，不能等同于 CLI 底层真实请求次数；1800秒、Top-K、并发、一次性交换码 TTL 为拟定默认值，不是实测指标。必须在开赛前冻结并通过 PoC 校准。
- 不强制在 Phase A 建全套后续实体、七页 UI、重型解析器或评测数据库。B07/B08 的未来能力不作为 A 的完整实现义务。
- 任何历史指标、许可证、真实 CLI 支持及供应商可用性仍需独立验证，本文未执行真实环境测试。
- 本次仅文档修订，不自动授权修改本机配置、安装依赖、推送开发代码、合并或部署。

## 5. 交接门禁

新实施顺序 A → B-a → B-b → C → D。每一阶段先锁定代码基准，独立审阅实施任务及验收矩阵。Phase A 首先验证事件持久化/锁/恢复与独立状态机，再做三页 MVP；对本阶段未关闭的 P0/P1 不得放行，后续明确推迟的功能不误判为 A 的缺陷。

必须新增 RED/GREEN：删除 SQLite 重建、事件中断/断链、artifact 缺失、未知外部 intent、并发幂等、一次性 code 重放、锚点错误、大文件分页、claim 拆分汇总、人工交付重生成、盲态融合、Deep 预算与限流、Tier 1/2 声明差异、未授权 Apply。按 Gate A/B-a/B-b/C/D 分配，不要求 A 实现未来全部验证功能。

最终批准的是修订后的技术方向与范围；实际开发前仍需 Phase A 独立预审、PoC 和基准测试。
