# 01 外部复审证据与处置要求

## 基准与可信边界
分支 feat/arena-v3-program；外部复审 SHA b70b215eab66e50140424a7c3b83b774cfface12。与上一轮源码基准 5232758a19406cf03d2e00fe14523053d7b464b0 相比新增21提交、67文件。5b570b7→b70b215 只改3份报告/台账。开发方自报 Ran 745、2 skipped；外部审核读取了关键源码和测试，未独立复跑全部套件（执行环境 GitHub DNS 不可用），不是完整动态安全审计。无需推定作者故意造假，按源码行为、验收事实和文档不一致处理。

下列位置均固定到复审 SHA，实际修改以当前 HEAD 搜索函数定位。源码链接前缀 https://github.com/hg199074jin/universal-agent-arena/blob/b70b215eab66e50140424a7c3b83b774cfface12/ 。未证实风险不能写成已复现漏洞。

| 发现 | 已见事实/证据（相对仓库路径） | 原任务/等级 | 必须闭环 |
|---|---|---|---|
| F-R01 | scripts/arena/review/evidence.py 95–144 只 Rule+确定性 refs；runner.py 1445–1508 evaluator 仅 Deep | R06 P1 | Standard 真实独立主张级评审；无 evaluator 明确非完整成功 |
| F-R02 | review/baseline.py 40–92 baseline_content 仅4个 hash/版本；deep.py 90–131 从候选后启动 | R05 P1 | 候选隔离的真实业务事实/检查/覆盖基线 |
| F-R03 | adapters/http_api.py 104–182 仍 urlopen 后 http-audit，header usage，model=config，无 tool loop；该文件本轮未改 | R07 P1 | 实际请求前 durable intent、真实 result、协议/usage/observed、只读工具、未知状态 |
| F-R04 | deep.py 584–644 只计算修正记录 hash；evaluators.py 248–308 仍遍历原 workers/result.json | R08 P1 | 不可变 V2 主张集+真实复验，后续裁判/仲裁/交付只用指定版本 |
| F-R05 | evaluators.py 92–107/197–215 仅数值/顶层类型检查；deep.py 176–237/729–759 角色统一 evaluator、通配裁决 | R08 P1 | 完整 rubric/范围/主张级支持性与否决；无 wildcard；真实裁决绑定版本 |
| F-R05a | review/budget.py 57–130 threading.Lock + 共享.tmp，只初始化读；deep.py 356–371 仅 logical charge；runner.py 1561–1605 worker 事后结算 | R09 P1（静态风险） | 两独立进程原子 reserve+intent，实际请求及未知预算治理 |
| F-R06 | benchmark/aggregation.py 81–179 cohort 只标签、全局 point 集合；web/app.py 1168–1182 两次同函数 | R11 P1 | 实际互斥 cohort、按 case/version/trial/candidate 计数 |
| F-R07 | aggregation.py 182–206 trend_buckets 无调用者；backup.py 43–89 仍旧 snapshot；画像/排名缺真实事实 | R11/R17 P1 | 统一 CLI/Web/export，真实画像和趋势接线，不输出虚构排名 |
| F-R08 | aggregation.py 129–140 只 any(confirmed/rejected) 就算 FN | R10–11 P1 | 完整评测事件/状态，部分映射 pending，全漏 recall=0 |
| F-R09 | benchmark/comparison.py 52–182 返回 state/strategy，未接 oracle；V1 由 v3_wait 等待，默认 /bin/true，未传同 config | R12 P1 | 真实旧 CLI start/wait、独立 root、完整标准化成果与质量比较 |
| F-R10 | strategy/taskpacks.py 73 默认 ARENA_DISABLE_UNVALIDATED_PACKS="0"；web/app.py 1066–1106 非空 auth 字符串；loader 未改 | R14 P1 | 未安全验收先在 API 硬禁用；完成 preview/hash/确认/原子导入/实际使用 |
| F-R11 | web/static/app.js 414–466 仅 ul 文本编号+SSE；tests/unit/web/test_phase_r_r15_r17.py 99–102 字符串断言 | R15 P1 | 点击主张定位原证据、L1–4/反证、人工改判、版本变化真实操作 |
| F-R12 | app.js 468–503 仍提示 execute/export CLI；final-report R16 明写只读 | R16 P1 | 按 ADR-R03 完成 Web Document execute/export/download；Build 实际写仍 CLI-only |
| F-R13 | tests/unit/web/test_phase_r_r18_dom.py 23–58 模板/路由/文档；无 tests/browser 新增 | R18 P1 | 仓库内真实操作浏览器工程；工具缺失只能阻断实际跑 |
| F-R14 | web/app.py 58–69/89–93/582–697 CAS+实例线程锁，未证实 Core 原子/CLI并发 | R02 专项/P1若复现 | 共享权威锁下 CAS/幂等/intent，无重复副作用 |
| F-R15 | web/app.py 627–651 指标/黄金集读取、1601– preview 全局遍历；scoped 只读≠仅授权资源读 | R13/R15 专项/P1若复现 | 列表/聚合/证据/下载授权一致，跨 Run 同 ID 不混淆 |
| F-R16 | web/app.py 1398–1413 plan 读 winner-binding.json，实际 producer 未证实；拒绝空计划有进步 | R03 专项/P1若缺失 | 真实冻结 Winner→非空计划→CLI审批→实际独立验收 |

注：F-R05a 是复审正文第4节预算问题，未另计17号；台账 F-R05 分两个子项，均必须关闭。完整源码路径在各工作包详述。可确认的核心缺失优先实修，专项项先做负例证明，未复现也必须有可审查的实际证据。

## 保留已有成果（不得回退）
- R04 固定评分删除、无 evaluator 时 INCOMPLETE；禁止恢复。
- 新 evaluators.py 及真实 HTTP Deep 接线、两挑战者实际请求、修正/挑战/少数意见落盘，严格顶层 JSON 校验、CR-001–005 畸形仲裁守卫。
- scoped grant 注册校验、一次性、默认只读、写 403/实例级门禁；已有盲审、Origin/CSRF/Host/Cookie 保护。
- Build approve/apply API CLI_ONLY（原 D43 前端隐藏问题修复方向正确）；目标绑定/dirty/HEAD/预镜像。
- 权威状态读取不写陈旧 manifest（已定位实际竞态）；终态恢复门禁、hash链/尾部恢复、派生索引。
- V1 无条件 skip 已替为条件探测，观察 Git HEAD；映射 append-only active projection、TP 与 oracle 交集；CLI/Web 开始共享聚合。
- 不否定上述阶段性修复；用原回归保护，避免重做。

## 文档自证冲突（必须更新，不能仅改文字）
开发方 final-report R16 与 ADR-R03 相反；R14 声称硬禁用，实际加载开关默认0且 POST仍注册；R18 结构通过而原要求交互脚本；unresolved O2/O3 自承 cohort 标签和趋势无调用者，但原 R11 明确要求，不能列“既有非阻塞”。task-ledger R13–18 多项 automated_status=NOT_RUN 却 code PASS，R07 code PARTIAL，仍宣告 CODE PASS。最终报告 726/736 与用户回报745 需保留时间线并明确当前值；不能只覆盖历史数值。重新打开原 R05–09、R11–12、R14–18 及待核验 R02/R03/R13/R10；R04 认可关闭，原 P0 不能随意重开或降级。
