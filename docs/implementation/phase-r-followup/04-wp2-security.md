# 04 WP2 · 真实跨进程预算、原子 CAS 与访问控制

覆盖 F-R05a、14–16，保护原 R01 权威事件及已修读路径竞态。先做 WP2-a 为 WP1 共享请求治理。当前静态风险不宣称已复现攻击；用独立进程、实际请求/文件 hash 负例核验。

## 1. F-R05a 预算不是线程内计数器
修改 review/budget.py、strategy/budget.py、runner.py、runtime/{locks,events,usage,lifecycle}.py、HTTP adapter。现有 threading.Lock 与 .tmp 原子替换无法保障多个 ledger 对象/OS进程读改写。record() 没有在锁内重读。worker 调用事后计数、Deep 只 logical charge 不能实现实际调用前置预算。
- 复用现有跨平台 companion OS lock（不锁会被 replace 的数据文件）；固定 lock order、超时、错误 fail-closed。每次 reserve/settle/inspect 在正确锁作用域重读最新权威状态；同一 run 的有效计划、cap、reserved、consumed、unknown、start/deadline 版本统一。禁止进程各自初始化重置、损坏 JSON 默默视0。派生账本可由权威 reserve/intent/result/settlement 重建；事件是权威。
- 事务设计：检查授权/有效版本/预算，生成 operation_id，原子持久 reserve+EXTERNAL_INTENT（可合成单一权威事件或按可恢复协议保证一致），release lock → 外部调用 → 重新入锁记录 durable result/settle。未知响应保留占用；确定未发出才能按证据释放；重复 operation_id 同 payload 幂等，未知不得发第二次。进程崩溃、文件写失败、账本缺失均不能重复扣/发。
- 计量 logical_stage_calls、api_requests、cli_invocations、tool_rounds、observed tokens、cost_status、wall、并发分别记录；实际 worker/adapter/tool 请求发送前 reserve，不是 finalize 才补数字。保留必要终审/合成资源；每个请求以剩余 wall time 限制 timeout；严格非负整数（bool 非 int）、有限时间值、非法持久化拒绝；多进程统一时钟基准（重启恢复 epoch，单进程 monotonic），时间异常保守。
- 实际核验“最后一额度”用两个独立 subprocess，各自构造 ledger，barrier 同时 reserve；只一个成功且 server 最多接一请求，重启后余额正确。测试两个 ledger 对象同进程、线程、进程、CLI/Web、临界崩溃，旧 threading.Lock 版本必须失败；不是只断言同一实例两个线程。临时文件 pid/uuid 唯一仅解决文件冲突，不代替 OS 锁。R-T23/30、S10–11。

## 2. F-R14 共享权威 CAS/幂等
修改 web/app.py 58–69、89–93、582–697、Core mutation 实际调用（runtime/events/lifecycle、runner、delivery/version、CLI）。
- 清点全部有副作用入口：cancel/replay/freeze/reveal/verify/decisions/deliver execute/export/apply/escalate/golden/pack/create。将版本+幂等检查移到真实 Core 写入/intent 边界，复用现有 run lock。Web per-instance mutex 只能作为性能优化，不可作为唯一保障。读 preview 不创建版本/事件，不要求写字段。
- existing resource expected_version 严格整数，idempotency_key/兼容 create_key 明确 scope；授权先于幂等缓存，重复合法同请求返回原有结果，异内容409；过期版本新写409。相同操作重复请求不能先因 seq 变化失去正确幂等语义；应先在权限与锁内查对应 key/request hash，再 CAS 新请求。CLI 无手填版本时从权威状态安全获取并事务提交，不绕过。
- 不能在 HTTP 层检查后 unlock 再写副作用；跨进程在同权威锁下 check+append 或 reserve intent，外部执行锁外，恢复未知拒绝。针对同版本两个 Web 实例、CLI 与 Web、两独立进程真实修改，至多一个冲突写成功，不重复版本/API/文件。测试跨会话/不同 root 重放无越权。保留 create_key 作用域、CSRF/Origin/Host。
- 原 R01 再测：read path 不写 manifest 字节/mtime，真实 producer 并行状态不回退；event corruption/torn tail/SQLite rebuild/tombstone/recovery 仍满足。不要为了 CAS 回到陈旧 manifest 权威。S12。

## 3. F-R15 scoped 数据读取
修改 web/auth.py/app.py、history/metrics、artifact preview、download、golden/read routes。当前 scoped_readonly 已保护实例级写，但不自动保证读 scope。
- 明确授权主体 scope：scoped Run 默认只读，仅允许该 Run 的状态、匿名候选、评审/证据/交付及可访问 artifact；全局 history/metrics/golden/oracle/agent 配置等根据权限过滤或拒绝，不能将“任意已登录”当全局权限。对允许的公共元数据明确白名单；禁止透露私有路径/身份/业务内容。
- Full operator 也仅在明确授权范围内查看相关 Run；重新授权支持历史 Run。增加明确可授权的必要 Document 写 scope（用户已裁定 Web Document 可生成导出），不把只读 token 自升为写；可信 CLI 签发/明确操作员确认、实例/Run/操作绑定、TTL、一次性、重启失效。保持原默认只读及 403。不要借新增 UI 删除原门禁。
- Run-scoped /artifacts/preview/download 绑定 run_id/artifact_id/anchor_id，两个已授权 Run 同名文件/同 file_id 不能从全局 glob 选第一份；全局旧接口仅无歧义兼容，否则409。校验 artifact/hash、真实 locator、安全路径、盲态。SSE 权限撤销/退出、切换停止流，避免无限旧连接。
- 验收以真实两个/三个不同 Run 的不同内容和敏感标记，scoped A 不能得到 B/C 的列表摘要、全局统计/Oracle、原文、文件下载、写结果，连两个合法授权的同名文件也正确区分。合法 full/granted write 可执行 Document 必要操作，不破坏只读负例。S13。

## 4. F-R16 真实 Build Winner→Plan
修改 runner/冻结 Winner 产出、delivery/build_apply.py、web/app.py 1398–1413、scripts/arena.py。确认 winner-binding.json 是否有生产写者；若没有，补真实绑定产物，不能手工 fixture 写文件充当 E2E。
- 从已冻结且 eligible、独立 postrun 验收通过的 Winner diff/文件快照生成 binding：winner public slot、result/diff/artifact hash、base HEAD、目标授权 repo/git-common-dir/HEAD、真实 changed_files/patches、测试证据。原快照 immutable，失败/ineligible/盲态不满足拒绝。
- Web plan/preview 读取真实 binding 并验证 hash 与裁决；展示真实非空差异，若确实空 diff 明确 no_changes；缺 binding 是未就绪，不以空计划冒充。Web 无目标写动作（含 approve/apply，可能写目标的 verify），后端 403 CLI_ONLY。
- CLI 计划/批准/应用绑定真实目标、审批有效期、HEAD/dirty/文件 hash、plan hash/交付版本；变更或人工改判后旧审批失效。合成临时 Git repo 测实际修改、独立测试、第二文件故障的真实部分状态和恢复说明；不自动 stash/reset/push/merge/覆盖真实用户仓库。
- S14 从实际 Build fake worker 生成 nonempty winner diff→真实 freeze→自动 binding→Web preview→Web写拒绝→CLI apply 在独立临时目标→独立验收；不能只手造 binding 或证明缺文件返回409。保持原合法 CLI 兼容及安全负例。
