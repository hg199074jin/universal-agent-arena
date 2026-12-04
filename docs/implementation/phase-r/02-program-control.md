# 02 执行管理、里程碑及工程纪律

## R0 启动清单
1. fetch origin；确认 branch/HEAD、worktree、用户未提交修改、并行分支状态。沿用 feat/arena-v3-program，不重做、不 reset、不强推。若本包 commit 尚未拉取，读取远程固定文档 commit，安全合并/快进；不覆盖本地未提交代码。
2. 完整阅读 README、01–10、原 V1.1/两轮裁定及阶段验收。冻结当前代码 SHA 和配置（脱敏），与审核 SHA 及 084fa83 比较。
3. 基线命令 `PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -v`；另 `python3 -m compileall -q scripts tests`、`git diff --check`。记录实际 Ran/skip/fail/error，不能把历史 631 当本次结果。
4. 建立 docs/validation/phase-r/；复制台账模板为 task-ledger.json，逐项核查更新。joint-review.md 引用本包固定 SHA；remediation-plan.md 细化实际文件、函数、依赖、测试；red-evidence.md、review-resolution.md、progress.md、evidence-index.md、unresolved.md、final-report.md。
5. 独立 reviewer 先看真实源码和 RED 计划；确认 J01–J18 状态、缺陷严重性、设计变更。可以提出更小且等价的实现方案，但不能削弱验收。不凭模型路由名宣称跨家族独立，记录真实可观测事实。
6. 首个最小提交：禁用固定评分的生产成功路径（未修完可 BLOCKED/REVIEW_INCOMPLETE），避免整改期间用户看到伪造结果；不丢失已有历史。

## 分任务与依赖

| Slice | 任务 | 依赖 | 退出证据 |
|---|---|---|---|
| R0.1–2 | 基线、台账、RED、独立预审 | 无 | R-T01/02 |
| R1.1 | R01 事件/manifest/恢复/索引 | R0 | R-T03–07 |
| R1.2 | R02 原子 CAS/幂等/权限 | R1.1 | R-T08–11 |
| R1.3 | R03 Build 计划/CLI-only | R1.2 | R-T12–14 |
| R2.1 | R04 关闭模拟；R05 真实基线 | R0/R1 | R-T15–18 |
| R2.2 | R07 HTTP/预算预留/只读工具 | R1 | R-T19–23 |
| R2.3 | R06 Review 1+1 | R2.1–2 | R-T24–25 |
| R2.4 | R08/R09 Deep/挑战/修正/仲裁/预算 | R2.3 | R-T26–30 |
| R3.1 | R10 持久映射与人工核对 | R1,R2 | R-T31–33 |
| R3.2 | R11 统一数据聚合及指标 | R3.1 | R-T34–37 |
| R3.3 | R12 三臂框架/合成实际比较 | R3.2 | R-T38–40 |
| R4.1 | R13 跨端授权与索引 | R1 | R-T41–42 |
| R4.2 | R14 Pack 导入 | R1,R4.1 | R-T43–44 |
| R4.3 | R15 证据中心/R16 交付 | R2,R4.1 | R-T45–46 |
| R4.4 | R17 Agent/模板/历史 | R3,R4.2 | R-T47 |
| R5.1–2 | R18/19 DOM、Office、真实模型 | R4/R3 | R-T48–49 |
| R6.1 | R20 汇总及最新 SHA 终审 | 前述 | R-T50 |

建议每 slice 小步提交，实质性代码及其测试一起提交；RED 实际失败命令/证据可在开发本地保留，不强制把红 commit 推到远端。任务可在不共享写路径且依赖满足时并行；统一集成分支，先审再合。模型调用成本不能靠增加无限轮评审解决。

## 关闭条件
每项：事实定位→RED（失败必须因目标缺陷，而非 import/fixture 误报）→修改→GREEN→独立 reviewer 读真实 diff/业务输出→全量或依赖回归→小提交→台账。已修复的旧问题以新 SHA 实际负例证明，不要求制造人为回退；不能将“已检查”当 PASS。未复现记录可证伪证据与风险边界。

同一问题两次失败，改用独立根因分析、不同方案或实现者；最多五轮有实质进展，五轮仍失败，暂停依赖链而继续独立工作。P0/P1 不降级逃门禁。P2 可最后集中处理。必须遵守本地全局规则；若项目授权允许五轮覆盖旧两次规则，仅本项目生效，不改全局。
Gate R0–R6 通过后自动推进，不等待用户逐阶段签字。外部阻断可推迟执行，不得降低门禁；缺陷未修不得标外部。最终停止在 Gate R6/PARTIAL，等用户明确批准合并。

## 状态及续跑
每项记录 status TODO/IN_PROGRESS/PASS_AUTOMATED/PASS_REAL_ENV/FAIL/INCOMPLETE_INTERNAL/BLOCKED_EXTERNAL/NOT_IMPLEMENTED_OPTIONAL/PARTIAL；代码实现与运行验收用两个字段，避免一个 PASS 混淆。记录 test_id、command、fixture_hash、expected、actual、exit_code、平台、commit、reviewer、blocker、next_action。敏感真实运行证据只本机留存，GitHub 仅脱敏索引。
上下文压缩/恢复先读台账、progress、git status/log、权威 intent/result 与真实进程；禁止依据 TODO 盲重发请求。原 docs/validation/program/ 状态同步更新，历史 gate 报告保留。
安装仅项目隔离依赖，依赖新增先说明许可、版本、环境；无授权不得安装全局工具、修改 Magpie 或额外付费。无真实模型授权只使用测试 server/fixture，明确模拟。无 Windows 环境只登记 V3 Windows BLOCKED。禁止真实企业资料/密钥入库。允许推送脱敏开发分支，禁止自动 main merge/PR/deploy/force push。
