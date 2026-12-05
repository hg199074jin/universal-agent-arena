# Phase R follow-up 独立终审记录

状态：**PASS — Gate R CODE PASS（内部工程标准）**；真实环境仍
PARTIAL / BLOCKED_EXTERNAL（真实模型/Windows/人工），整体不是 FULL PASS。

## 审查输入

- 原 50 项：`docs/implementation/phase-r/08-acceptance-matrix.md`、原 ADR-R01–03
- 本包 28 项：`docs/implementation/phase-r-followup/08-acceptance-proof.md`
- 竖切片/契约：`09-owner-self-review.md`、`10-core-contracts.md`、
  `11-data-web-contracts.md`、`12-vertical-slices-and-golden-output.md`
- 台账：`proof-ledger.json`、`progress.md`、`acceptance-evidence.md`、
  `red-green.md`、`v11-full-chain-and-final-review.md`
- 合成真值（仅 reviewer/外部评分者）：ORACLE O1/O2/O3、FP-X1/FP-X2；
  不进入 worker/裁判上下文
- 最终代码 SHA：`5708fa4395b9923dda2a41269a2a5ed1f57a3022`
- 报告提交：本文件所在提交（只改文档，不运行代码）

## 必查重点

1. 每个 S 项按实际输出抽查，不以测试数/哈希/函数存在/HTTP 200/DOM 字符串代替。
2. F-R01–F-R16（含 F-R05a）闭合；原 50 项回归仍有效。
3. S26：生产 runner 的 Standard/Deep 真实 local server；V2 被 judge 请求实际
   消费；5000/165 独立复算；C02/未审批断言未复活；三臂含真实 V1；同一 run 浏览器。
4. S27：Office 文件真实解析/渲染；真实 HTTP/Windows/人工逐项外部阻断是否具体。
5. 安全/权限/预算/CAS/intent/旧版本/路径遍历/凭据不泄露。
6. Rediscover：不只看末次补丁；检查生产调用者、失败路径、历史未完成项。
7. 最终代码 SHA 后是否只允许报告提交；若有运行代码改动，补审差异并复跑。

## Reviewer 记录

### Round 1 — SHA `a9630e14006179175857c7eee386307299ed680f`

Reviewer：`magpie/group/reviewer`（与主开发模型 `magpie/group/deepseek-pool`
路由标识不同；模型家族无法由本地日志进一步证明，独立性按路由标识核验）。

结论：**NEEDS_REVISION**；无 P0，五个 P1：

1. S05：工具轮只在测试 lambda 中存在，生产 evaluator 未传 tools/executor，无
   run_id/路径/Shell/越界白名单。
2. S06：`urllib.request.urlopen` 自动跟随 3xx，Authorization 会被转发到重定向
   host。
3. S11：worker spawn 无 `reserved`、ledger 在 finalize 逆补，超 cap 仍启动。
4. S12：`create_decision`/`create_delivery_version` 读 max+1 后直接写，无跨进程
   CAS；`expected_version` 是死参数。
5. S28：ledger 仍为 `PENDING_FINAL_SHA`/null reviewer，最终报告未绑定 SHA。

真实环境：**PARTIAL / BLOCKED_EXTERNAL** 分类正确（真实模型/Windows/人工外部；
Office PARTIAL，PDF 字体限制如实）。

### Round 2 — SHA `27979aee26821841b1e964bcba36edf62c5d7c8e`

Reviewer：`magpie/group/reviewer`（同上）。

逐项结论：

| P1 | 结论 | 关键复核 |
| --- | --- | --- |
| P1-1 S05 | **CLOSED** | 四工具白名单、run_id 服务端绑定、file_id→manifest sha256、路径/Shell/越界拒绝、16KiB 上限；生产 `HttpJudgeEvaluator` 真实传 tools/executor；OpenAI assistant tool_calls 与 Anthropic tool_use/tool_result 均回送；loopback 测试 2 请求、真实 excerpt、ledger 2/1/1 |
| P1-2 S06 | **CLOSED** | `_RefuseRedirects` 拒绝 301/302/303/307/308；重定向目标 0 请求；`known_failure/http_302` |
| P1-3 S11 | **CLOSED** | `on_launch` 紧邻 Popen；`reserve_external_call(kind=cli, reserved={cli:1,logical:1})`；cap 拒绝不启动/不写 spawn result；finalize 只汇总；2 worker/cap 1 → 1 launch/1 intent/1 result/1 refusal，ledger 1/1/0 |
| P1-4 S12 | **CLOSED** | decision/delivery allocation 在 companion lock 内；expected_version 生效；4 进程测试 decision v1 唯一、delivery 1..4 |
| P1-5 S28 | **STILL OPEN** | 台账/报告仍绑定 `PENDING_FINAL_SHA`；按指示不预填 PASS |

新 P0/P1：**无**。新 P2：tools 缺 sha256 时 fail-open；git locator 可读任意历史
commit；api_requests cap 与 tool_rounds 的默认关系；socket warning；锁父目录
权限；heartbeat 启动仍在 try 外。

Verdict：**NEEDS_REVISION（仅文档）；code: PASS_PENDING_DOCS.** 代码侧无阻塞，
补齐台账/报告到 `27979ae` 并在同 SHA 复跑即可记 Gate R CODE PASS。

### Round 3 — SHA `5708fa4395b9923dda2a41269a2a5ed1f57a3022`

Trigger：P2-A/B/E/F 加固提交（`27979ae` → `5708fa4`）与 P1-5 台账/报告回填。

Reviewer 结论：**PASS**。P1-5 CLOSED；P2-A/P2-B/P2-E/P2-F CLOSED；P2-C
（api cap 与 tool_rounds）和 P2-D（测试 socket warning）明确接受为非阻断并登记
`unresolved.md`；无新 P0/P1。**Gate R CODE PASS（内部工程标准）成立**，前提是
报告提交只改文档且不再改运行代码。Reviewer 未执行命令（无 shell）；其审计基于
worktree 中的 1002/0/1 全量日志、S26/浏览器日志和代码/台账对读；最终 SHA 的
`git rev-parse HEAD` 与全量命令由主 Agent 在提交前复核。

Reviewer 指出的 S28 残余（已在同一报告提交修正）：

1. 11 个 finding 的 `reviewer` 仍为 `self (pending…)`、V3–V10 slice 同样待复核、
   多条 `next_action` 仍写 “re-verify at final SHA” → 已统一回填 `5708fa4`
   的 PASS 记录。
2. F-R05 仍写 “8 Deep intents reserved={}” → 已改为 `api_requests=1` 每请求、
   logical 只在编排器计一次。
3. F-R03 `next_action` 仍写 “freeze business RED” → 已改为 closed at final SHA。
4. 原 50 项矩阵路径误写 `docs/validation/phase-r/08-acceptance-matrix.md` → 实际为
   `docs/implementation/phase-r/08-acceptance-matrix.md`；已修正 `review.md` 与
   `final-report.md`。
5. `final-report.md` 的 pending 标签和 “no PASS before reviewer” 句已替换为本轮
   实际 verdict，同时保留真实环境 PARTIAL 的边界。
6. 独立性 caveat 保持原文：routing id `magpie/group/reviewer` vs
   `magpie/group/deepseek-pool` 不同；本地日志不能证明模型家族不同，故该 PASS
   带此 caveat。

最终事实（主 Agent 复核）：

- `git rev-parse HEAD` = `5708fa4395b9923dda2a41269a2a5ed1f57a3022`；随后在该
  SHA 上执行全量 1002 tests / 0 fail / 1 skip（295.021s）；S26 standalone OK
  （6.624s）；七页浏览器 exit 0（run `20261205-102713-07c26c9f`）；S27 PDF
  10 页；compileall/node --check/git diff --check 通过。
- `proof-ledger.json` 无 `PENDING_FINAL_SHA`/null reviewer；V11 slice
  `commit=5708fa4 / ran=1002 / skipped=1 / failures=0 / errors=0`。
- 报告提交只改文档；`5708fa4` 后无运行代码改动。

Gate R 判定：**CODE PASS（内部工程标准）**。真实模型/Windows/人工仍
**PARTIAL / BLOCKED_EXTERNAL**，整体 Gate R / Gate F 不是 FULL PASS。
