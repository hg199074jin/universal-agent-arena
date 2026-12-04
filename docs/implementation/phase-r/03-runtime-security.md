# 03 R1 权威数据、安全与写操作

## R01 权威事件源（专项核验；证实不一致后按 P0/P1）
相关：runtime/{events,lifecycle,recovery,locks,state,attempts}.py, runner.py, manifest.py, storage/{catalog,projection}.py, benchmark/backup.py。
现状：Grok 认可 events 的 hash 链/完整行损坏 fail-closed/torn-tail 恢复/幂等，以及 projection 可重建；ChatGPT 已见 load_run 直接读 manifest、refresh_run_state 修改 manifest。不能由此直接断言数据损坏，须追踪真实调用链。

实施：
- 列出每个外部可见状态和私有副作用的读写入口（start/status/wait/cancel/replay/freeze/reveal/verify/decision/deliver/apply/restore）。标明权威事件、派生字段、旧 V1 兼容读取路径。旧 run 不补造事件。
- 以原事件 reducer/生命周期为唯一业务事实。manifest 兼容视图须绑定已应用 seq/hash 或与权威流比对；缺失可从完整事件及冻结 artifact 安全重建，缺元数据不能凭空重建，标 CORRUPT/BLOCKED。
- 权威事件提交顺序：冻结 artifact 并 fsync → 在 companion lock 下校验当前状态/版本 → append 并 fsync → 更新可重建投影。不要锁正被替换的数据文件；锁顺序 global→run，短临界区。
- 对进程启动/HTTP/Apply 等不可重复副作用，先 durable intent，执行后 durable result；遇 intent 未决/进程退出不明，拒绝自动重发或释放未知预算；记录操作员核对入口。
- 冻结后不允许普通写入改候选/裁决 hash。恢复仅截断不完整尾行、完整行 hash/seq/版本错误 fail-closed；保存原证据。SQLite lag/rebuild/unsupported schema 明示，不能作为权威判断。
- 删除 catalog tombstone 生效；backup 先验证所有 stream/hash、路径及目标重叠，已有新事件/分叉拒绝，恢复后不复活墓碑。恢复前备份/独立目录，禁止覆盖当前活跃 run。

测试：制造 manifest 假 COMPLETED、假 REVEALED、假 RUNNING、删除 manifest、artifact 缺失、未决 intent、catalog 缺目录、并发 append、SQLite 删除及恢复分叉；调用实际 CLI 和 Web status/cancel/replay/freeze，而非只测 reducer；观察不执行额外子进程。参考 R-T03–07。

## R02 原子版本与幂等（P1）
相关 web/app.py, runtime/events.py, runtime/locks.py, delivery/version.py, CLI 写入口。
已见 _check_version 可省略；检查与写入分离；create_key 全局缓存命中直接返回已有 ID。修复目的不是强制所有 GET/预览加版本，而是防止写副作用重复及未经授权重放。

契约示例：
- 有现有状态的 mutation 要求 expected_version（权威 stream seq）与 idempotency_key（可兼容已有 key 字段，经明确映射）；严格整数，不接受 bool/浮点/空串。missing/invalid 422；版本漂移 409；无权限 403。
- create/pack import 没有已存在 run seq，使用作用域+内容哈希+注册幂等。权限检查先于幂等结果读取。key 作用域含 root/资源/操作/授权主体，不允许跨会话泄露；合法重新授权才可重放。相同请求在合法授权下返回原有结果；不同内容冲突。
- CAS 与 event append/副作用 intent 在同一权威临界区完成，不能先检查再解锁后写；外部请求在释放锁后执行，由已提交 intent 保证唯一。结果 append 校验 operation_id；未知 intent 拒绝再次发起。
- CLI/Skill 不一定要求操作者手填 seq，但必须经同一 Core 事务/版本约束；不能绕过服务端门禁。所有写路径共享 helper；只读 preview 无写事件或副作用。
- 返回的错误/结果不带私有路径、身份或令牌；对客户端提供 refresh 后重新确认流程。

RED：缺版本、同 key 异 payload、跨会话 key 重放、两个独立进程同版本、崩溃在 intent 之后、相同 export/decision 不重复版本、重复 pack 不注册两次。检查实际事件/文件/API 请求计数，不只 HTTP 状态。R-T08–11。

## R03 Build Apply 真实计划与 CLI-only（P1，ADR-R03）
相关 delivery/build_apply.py, web/app.py 1193–1264, scripts/arena.py, delivery/validation.py。
保留 Grok 认可的 repo/git-common-dir/HEAD、dirty 检查、预镜像与失败记录；确认真实行为。
- Winner 来自 eligible 且独立验收的冻结快照、diff、result hash；非冻结、未验收、盲审不满足时拒绝。真实计划绑定基准 commit 与明确目标 HEAD、目标 repo/git-common-dir、变更文件和 patch hash、结果 hash、测试摘要、危险变更及审批期限。预览不修改目标仓库；禁止 plan_apply(repo, files=[], patches={}) 冒充真实有变更计划。
- 空变更明确 no_changes；目标 HEAD 不一致不得隐式 rebase 或 merge。
- Web 允许只读 plan/preview/执行结果，必须真实读取已冻结数据，禁止 approve/apply 及任何可变更目标的 verify 模式（独立副本 verify 可在 CLI 执行，Web 只读结果）。API 明确 CLI_ONLY，不能靠隐藏按钮。现有 CLI approve/apply 流程保留。
- CLI 审批绑定精确 plan hash、HEAD、repo、result hash、期限；同样走 Core。再次核验 dirty/HEAD/文件 hash；拒绝任意路径、symlink、未批准变更。失败记录实际已写文件/预镜像/恢复步骤，不能谎称自动回滚；不自动 stash/reset/push/merge。
- 历史批准被人工新 decision/delivery version supersede 后失效；记录独立 verification/acceptance。
测试合成 Git 仓库，有一个真实 diff、目标 dirty、HEAD 漂移、过期、篡改、无审批、部分失败。直接构造已授权 Web 请求也必须拒绝 approve/apply；不能只是按钮消失。R-T12–14。
