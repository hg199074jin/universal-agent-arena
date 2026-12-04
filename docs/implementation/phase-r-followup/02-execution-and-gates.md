# 02 五工作包执行协议：验收驱动，而非补丁数量驱动

## 0. 基线与范围冻结
- fetch，安全检查本地 branch/HEAD/未提交修改、worktree；不 reset、不覆盖、不 force push。原 13 文档、原 Phase R 50 测试、旧报告均保留。用户发 GOAL 即采用此有限计划。
- 当前代码 baseline 与 b70b215、5b570b7 比对，记录实际代码/报告 SHA。运行原全量测试 `PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -v`、compileall、node --check（实际可用才记录）、git diff --check。745 自报非本次结果。
- 创建 docs/validation/phase-r-followup/ 下 proof-ledger.json（复制模板）、progress.md、red-green.md、acceptance-evidence.md、review.md、unresolved.md、final-report.md。F-R01–16 每项有实际 finding、原 R/R-T、测试命令、实际结果、producer→consumer→业务输出证据、reviewer、commit、状态。F-R05a 单独子项。R01–20 仍同步原台账，不新造一套互相矛盾的 gate。
- 启动前独立预审：按 [08](08-acceptance-proof.md) 冻结期望及 fixture，列真正缺失与已修风险；不要求每次先读全部历史代码，按实际调用链复查。原 R04 P0 已修，不恢复固定评分。
- 如果发现新的直接相关 P0/P1 先处理；无关新功能/优化/P2 入 backlog，绝不扩大为 V4。禁止增加账户、计费、云端、通用 CLI 裁判（本轮只修现有 HTTP），不重构全 Runner/前端框架。

## 1. 实施依赖（实际工作顺序）
虽然用户看到 WP1–5，底层安全应先满足上层依赖：
1. Baseline/R0：现有功能矩阵、负例、现有 HTTP/Pack/写路径防误用（未完成路径 fail-closed）。
2. WP2-a：共享锁/CAS/预算/intent 权威事务（F-R05a、14），先用无网络夹具验证，供 WP1 使用。
3. WP1-a：HTTP 协议与受控工具、实际 usage；冻结 baseline 与 Standard Review。
4. WP1-b：V2 主张集、复验、Deep 仲裁和合成闭环。
5. WP2-b：scoped 授权、实际 Build 计划（F-R15–16），与 WP4 并行仅在不碰同一文件时。
6. WP3-a：持久 evaluation completion/试验级评分、cohort/事实聚合/画像；WP3-b 三臂原生适配及真实业务评分。
7. WP4-a：Pack 受控导入、Run 权限、证据定位；WP4-b Document 交付、Agent/模板/历史真实数据。
8. WP5：七页操作级浏览器、合成审计端到端、Office、授权后真实 Probe/Windows/人工，最终完整回归与独立终审。
各工作包允许小切片先行，但依赖缺失的上层不得标完成。跨进程/权威状态/敏感授权 fail-closed 优先。

## 2. 强制证据结构
每个发现必须具有：
- RED：在当前修复前源码或可隔离的旧版本上真实失败，原因必须是目标业务错误；如果已修/风险不可复现，真实负例和对照说明，不故意改坏产品。测试文件及方法、fixture hash、command、expected/observed、exit code、platform。
- GREEN：同一业务期望实际通过，记录精确 commit；不能弱化断言或只换 fake 输出。
- 调用链证明：实际入口→真实调用点→权威事件/不可变 artifact→下游消费→用户可见结果。每一步可查代码行与证据 hash。
- 外部依赖：缺真实模型/Windows/人工的具体原因和已就绪命令；不得把“接口存在”当准备完成。
- 独立复核：新上下文 reviewer 看 actual diff、原需求和失败/成功输出；不是阅读主 Agent 的 PASS 总结。审查整个 WP 的验收闭环，而非仅上轮问题列表。最后统一功能审查，不能只轮-2/3 子集 PASS。
不允许用 assertIn("claims-pane")、HTTP200、JSON 键存在、函数存在、事件数量、AWAITING_JUDGE 作为业务通过的唯一依据。真实 UI 使用 DOM 操作与实际文件/数据副作用；跨进程需独立 OS 进程；真实协议 server 捕获实际请求；三臂检查实际输出及复算。测试替身显式注入，仅证明合成链路。

## 3. Gate 判定与有限迭代
G-WP1：S01–09 + 原 R-T15–29，实际 Review/Deep 完整评分/主张版本/交付；无可用模型则用协议 server 证明链，真实 probe 分列。
G-WP2：S10–14 + 原 R-T03–14/23/30/41–42，真实跨进程和授权负例；保留 R01 回归。
G-WP3：S15–19 + 原 R-T31–40，真实持久数据→每 trial 评分→三臂报告。
G-WP4：S20–24 + 原 R-T43–47，真实 Web 导入、证据、交付、画像业务交互。
G-WP5：S25–28 + 原 R-T48–50 与所有旧必选回归。代码工程可 PASS_AUTOMATED，真实项独立 PASS_REAL_ENV 或 BLOCKED_EXTERNAL。最终只在所有内部要求通过且最新运行代码独立终审 0 P0/P1 时 CODE PASS。任何内部未完成=INCOMPLETE_INTERNAL/FAIL，不得转为可选、P2、外部。若原 Gate F 真实项未通过，只能 PARTIAL。

同一问题两次失败后换根因分析/实现策略、独立 reviewer，遵守原最多五轮有实质进展的项目级纪律及全局约束。不要无限循环：达到上限仍失败，保留失败证据，暂停依赖项，完成独立任务后明确 FAIL/未完成交付；不能宣布 PASS。无逐阶段询问；真实额外费用、未知授权、破坏性操作等仍需明确批准。完成或实质阻断后停止，不自动 merge。

## 4. 最终防止“自测通过”循环
最终 reviewer 先收到原 50 项 + 本包 28 项、原 ADR、合成真值（仅 reviewer/外部评分者，不给 Worker/裁判），再看代码及实际业务产物。按可复现输出逐项做独立抽查。任何只有哈希/结构/占位脚本/无生产调用者的验收判失败，不因多轮局部修复通过而整体 PASS。最终 code SHA 之后只允许报告提交；若再改运行代码，必须补审该差异并复跑相关与全量。
