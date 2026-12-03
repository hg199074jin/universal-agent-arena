# T09–T32 文件级任务明细（Phase A，RED→GREEN）

canonical 模块路径见 g0-closure.md P1-01。每行任务含：RED（复现测试）→ GREEN（实现）→ 依赖。

## A03 — runtime/storage（T09–T16）

| ID | 文件 | RED | GREEN | 依赖 |
|---|---|---|---|---|
| T09a | runtime/events.py + runtime/locks.py + tests/unit/runtime/test_events.py | 双进程并发 append：重复 seq、乱序、断链、死锁、锁超时报错；强杀后锁释放 | companion `.write.lock` 不锁数据文件；短锁确认 committed byte boundary；append 幂等；校验最后 seq/hash | 无 |
| T09b | 同上 | 同 T09a 的 Windows 分支 | 同 T09a，平台接口隔离（WinError/句柄路径由单测覆盖） | T09a |
| T10 | storage/catalog.py + tests/unit/storage/test_catalog.py | 初始事件已写但注册前中断→重启不调度；同 create key 重试→原对象；不同 payload→409 | 全局锁→受控路径→初始事件 durable→RUN_REGISTERED durable→可调度；幂等键判等 | T09 |
| T11 | runtime/events.py(recover) + tests/unit/runtime/test_recovery.py | 尾部残片/完整行坏 hash/中间断链/artifact 缺失 | 残片仅独占锁下备份截断+RECOVERY_RECORDED；完整行损坏/缺引用 CORRUPT fail-closed 不跳过 | T09 |
| T12 | runtime/attempts.py + tests/unit/runtime/test_attempts.py | intent 已提交无 result（PID/start token 存在） | INTERRUPTED/unknown；不自动重发、不释放未知额度 | T10 |
| T13 | storage/catalog.py + runtime/recovery.py + tests | catalog 路径缺失/越界；tombstone 后残留 | 拒绝越界；缺失标阻断；tombstone 排除；未注册不调度；legacy 显式只读 | T10 |
| T14a | storage/projection.py + tests/unit/storage/test_projection.py | index_schema_version 不符/损坏/删 DB/重建中断→重放后语义等价（状态/槽/裁决/版本/墓碑）；原日志 hash 不变；rebuild 中查询返回 INDEX_REBUILDING | 关闭连接后重放；投影+checkpoint 同事务；INDEX_REBUILDING/lag；权威 CLI 不依赖 DB | T09 |
| T14b | 同上 | Windows 分支 | 同 T14a | T14a |
| T15 | runtime/telemetry.py + tests | 四 fake CLI 高频遥测+丢失；业务 seq 完整；丢遥测不误清理/重发 | 遥测独立文件、不逐条 fsync、无 durable seq；摘要进主链；吞吐/积压记录基线 | T09 |
| T16 | runtime/state.py + tests/unit/runtime/test_state.py | 三生命周期非法边→409；终态重开→409；冻结后 replay→409；提前 reveal→409；legacy AWAITING_JUDGE 映射 | state-machines.md 转换表驱动；expected_version=流 last_seq；idempotency 同 payload 200/异 409 | T09–T12 |

## A04 — 单槽/API（SSE/认证）（T17–T24）

| ID | 文件 | RED | GREEN | 依赖 |
|---|---|---|---|---|
| T17 | runtime/attempts.py(replay) + runner.py + tests/integration/test_replay.py | 冻结后 replay→409；A/B 成功 D 失败→仅 D 新 attempt、同基准、原 hash 不变、旧 D 保留；同槽双活跃→409 | replay 前置校验 slot/attempt→新 attempt→独立工作区→仅该槽排队；异 config 不得冒充 | T16 |
| T18 | runner.py + runtime/attempts.py + tests/integration/test_slot_cancel.py | 活跃 D 取消→仅 D 清理其他继续；重复取消幂等；未知清理不合格 | PID+start token 双校验；cancel 意图先持久化；队列竞争锁 | T17 |
| T19 | web/sse.py + tests/unit/web/test_sse.py | 断线重连 Last-Event-ID；遥测无业务 id；过旧游标 | 只重放已提交公共事件、去重、无私有身份；遥测独立不推进 cursor；过旧→snapshot/错误 | T16 |
| T20 | web/views.py + tests/security/test_projection.py | 候选含绝对路径/CLI/model/私有日志/Markdown 注入→API/DOM/下载无泄漏；XSS 不执行；无任意读取/命令接口 | 全部盲审投影/错误/事件脱敏；渲染层转义；CSP | T16 |
| T21 | judge_packet.py + web/views.py + tests/security/test_blind_gate.py | 未冻结 reveal→拒绝保持 SEALED；scorecard/映射 hash 改→拒绝 | freeze/reveal 哈希门禁；合法揭盲追加事件；不恢复假盲态 | T16 |
| T22 | web/auth.py + api-contract.md + tests/security/test_auth.py | 未认证/码过期/重放/错误实例/Origin→401/403/409；一次消费；fragment 清除；Cookie HttpOnly/SameSite=Strict/Path=/；不入 URL/log | api-contract.md 冻结的握手实现 | T19 |
| T23 | web/auth.py + tests/security/test_session_scope.py | run A 会话访问 run B→拒绝；退出/重启失效 | 实例级会话+授权 run 集 | T22 |
| T24 | web/app.py + tests/security/test_csrf_host.py | 恶意 Origin/Host、CSRF、外链跳转、任意路径→拒绝；同源授权成功 | CSRF token+Origin/Host 严格；不暴露远程服务 | T22 |

## A05 — 三页 Web（T25–T28）

| ID | 文件 | RED | GREEN | 依赖 |
|---|---|---|---|---|
| T25 | web/views.py(创建页) + tests/e2e/test_web_create.py | 点击创建→调用同一 Core（同一 run_id/状态/错误）；缺输入/非法模式 422；Deep 明确不支持；目录经 CLI 注册 handle | 无构建前端三页；HTTP 层与 CLI 共享 handler | T22 |
| T26 | web/views.py(评审页) + tests/e2e/test_web_review.py | 并排比较、真实评分/缺席/错误状态；无虚构进度/分数；不读私有目录 | 匿名候选卡+安全 Diff；等待 ZCode 显示明确 | T20 |
| T27 | web/views.py(历史页) + tests/e2e/test_web_history.py | 新旧 run 标识、旧只读、缺字段 unknown、重建提示、三页导航 | history 页+legacy 标记 | T14 |
| T28 | tests/e2e/test_web_accessibility.py | 中文路径/空格、窄屏、键盘、长文本 | 中文可读、键盘可用、不只靠颜色、错误/加载/部分成果清晰；无第四页 | T25–T27 |

## A06 — 兼容/实机/安装（Gate A）（T29–T32）

| ID | 文件 | RED | GREEN | 依赖 |
|---|---|---|---|---|
| T29 | tests/e2e/test_cli_compat.py | 七命令 CLI-only 流程；Skill 不读私有映射；Web 不必常驻 | arena.py 新命令 smoke；无 web 依赖 import 检查 | T17–T24 |
| T30 | tests/e2e/test_mac_e2e.py + 实机记录 | Mac 真机四 CLI Document/Build：start→wait→评审/verify→freeze→reveal；模型三层记录；quorum；清理；真实 Web smoke | 实机证据记录（不使用 fake 冒充） | T17–T29 |
| T31 | tests/e2e/test_windows_e2e.py | **BLOCKED**（本机无 Windows 环境） | 真机待环境；不降标准 | — |
| T32 | tests/e2e/test_install_rollback.py | clean install/升级/回滚 fixture：无自动修改全局、无依赖自动安装、备份/旧版只读/运行隔离、撤销不覆盖新日志 | 安装文档+fixture | 全 |

T33（Review/Deep/隔离/多格式/融合）= deferred，不实现不声称通过。
