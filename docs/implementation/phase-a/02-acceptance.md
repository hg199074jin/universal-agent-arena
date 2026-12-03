# 02 验收标准与可执行检查表（Gate A）

本表是正式冻结规范 Gate A 的实现细化；每条必须关联 commit、用例路径、命令、exit code、实际输出/证据 hash 与状态。T00–T32 均为 Phase A 必选（平台相关按实际平台矩阵）；T33 为明确延期，不算通过。每条先 RED 证明能捕获错误，再 GREEN；单元+集成+故障注入+真实平台不得互相替代。用独立合成 fixture 和 fake CLI，真实 CLI 仅经授权使用。

| ID | Given（前置） | When（操作） | Then（验收） | 阶段/证据 |
|---|---|---|---|---|
| T00 | 干净基线 | 运行全部原测试 | 记录实际数量/失败；不得删/改真值规避；区分环境原因 | A01 baseline |
| T01 | valid JSON 但非零退出/cleanup uncertain/Build NOT_VERIFIED | finalize | 统一资格为 false；不得列正式赢家；0/1/2/4 quorum 分别失败/仅核验/排名/排名，缺员标 PARTIAL_QUORUM | A02 unit+integration |
| T02 | 显式、环境、本地、默认配置分别存在 | CLI/Skill/Web 同参数创建 | 显式 > 环境 > repo config/agents.local.json > 默认；来源可追踪；无效显式报错不静默回退；不泄密 | A02 |
| T03 | 模型期望不符 | 默认预检、显式授权 repair | 默认不改任何全局文件；报告差异并阻断不安全启动；授权修复备份/锁/原子写/回读，失败 exit 2；不改 Magpie | A02 临时 HOME |
| T04 | requested/configured/observed 不同或缺回执 | 结束 attempt | 三层分开，未知 null+reason，不伪称实际运行模型；匿名投影不暴露 | A02 |
| T05 | timeout、非零退出、PID 重用、残留子进程 | 取消/清理 | 只终止目标进程树且核对启动身份；不确定 INTERRUPTED/cleanup_uncertain、不可验收；不误杀 | A02 OS进程 |
| T06 | wait 超时或关闭浏览器 | 查询/重开 | wait 不取消；任务正常继续；已提交状态恢复 | A02/A04 |
| T07 | Quick 轮换、多选手准备顺序改变 | 比较/replay | 匿名 slot 稳定，轮换持久化；mapping 仅私有；后续顺序不能破坏 slot 引用 | A02/A03 |
| T08 | 超大 JSON、日志、文件、symlink/junction、路径穿越、hash变化 | 输入或冻结 | 按冻结限额拒绝/截断标记；越界拒绝；快照改变不得正式验收；不把截断 JSON 当 valid | A02 |
| T09 | 多进程 CLI/Web 写同一 stream | 并发 append/读 | 伴生锁不锁数据文件；无重复 seq、乱序、断链、死锁；完整行和已提交边界；锁超时有错误；强杀后锁释放 | A03 双平台真实进程 |
| T10 | 创建初始事件但注册前中断/重复 idempotency key | restart/重试 | 未注册不调度；相同请求返回原对象或明确待修复；不同 payload 409；不会启动两个 run | A03 |
| T11 | 尾部无完整换行/完整行坏 hash/中间断链/artifact 缺失 | recover | 尾部残片仅独占锁下备份截断并记 recovery；完整行损坏/缺引用 CORRUPT/BLOCKED；不跳过 | A03 |
| T12 | spawn 或模型请求 intent 已提交但无 result | restart | 标未知/INTERRUPTED；核对 PID 启动标识和真实结果；不自动重发，不释放未知额度 | A03 |
| T13 | catalog 注册的路径缺失/越界；删除 tombstone 后残留 | discovery/rebuild | 拒绝越界、缺失标阻断；tombstone 排除；未注册目录不调度；legacy 显式只读 | A03 |
| T14 | index_schema_version 不符/损坏/DB 删除/重建中断 | rebuild | 关闭连接后重放完整新 run+catalog；语义等价（状态、槽、裁决、版本、墓碑）；原日志/成果 hash 不变；显示 rebuilding/滞后，权威 CLI 不依赖 DB | A03 双平台 |
| T15 | 四 fake CLI 高频遥测+遥测丢失 | 压测/重启 | 高频事件不进入逐条主链 fsync；记录吞吐、锁等待、积压及基线；业务 seq 完整；丢遥测不误清理/重发；无伪完整回放 | A03 |
| T16 | Run 已冻结/终态；DeliveryVersion 发生变更；提前 reveal | 状态机测试 | 三生命周期独立；无 Run 回退，非法边 409；旧交付/批准不可复用；freeze/reveal 哈希门禁。仅骨架，不开发真实 Fusion/改判 UI | A02/A03 |
| T17 | A/B/C 成功，D 失败/超时 | replay D | 仅 D 新 attempt、新工作区；同 task/input/config 基准，原 A/B/C hash不变；旧 D 保留；冻结后拒绝原 run 替换；异配置不得冒充等条件 | A04 |
| T18 | 活跃 D、其他槽并行 | cancel D /重复取消 | 仅 D 清理，其他继续；幂等，未知清理不合格；队列竞争有锁；整场取消兼容 | A04 |
| T19 | 事件中断、断线、Last-Event-ID | 重连 SSE | 只重放已提交公共事件，去重、无私有身份；遥测独立不推进 durable cursor；过旧/非法游标提示快照/错误 | A04 |
| T20 | 候选含绝对路径、CLI/model、私有日志、Markdown注入 | API/DOM/下载 | 所有盲审投影/错误/事件均不泄露身份、路径和凭据；XSS 不执行；无任意读取/命令接口 | A04/A05 |
| T21 | 未冻结/scorecard被改/映射 hash 被改 | reveal | 明确拒绝，保持 SEALED；合法冻结后可揭盲且追加事件；不恢复假盲态 | A04 |
| T22 | 未认证、code 过期/重放/错误实例/Origin | exchange/API | 401/403/409 按契约；一次消费；fragment清除；Cookie HttpOnly/SameSite=Strict；不入 URL query/log | A04 |
| T23 | 从 run A 交换会话 | 返回历史、创建、读授权 B | 正常访问；另一实例 token 拒绝；未授权路径仍拒绝；退出/重启失效 | A04 |
| T24 | 恶意 Origin/Host、CSRF、外链跳转、任意路径 | 请求 mutation/preview | 拒绝；同源授权请求成功；不将远程服务暴露 | A04 |
| T25 | 浏览器创建任务、合法选择目录、现有配置 | 点击启动 | 调用同一 Runner，不造第二调度器；实际 run_id、状态和错误可见；缺输入/非法模式返回422；Deep明确不支持 | A05 |
| T26 | 多个匿名候选、文本与 Build Diff、零有效/缺员 | 打开评审页 | 可并排比较；显示真实评分/待裁判、缺席/错误状态；原有外部评审流程可用；不显示虚构进度/分数 | A05 |
| T27 | 新 run、旧 V1 run、索引重建 | 查看历史 | 新旧明确标识，旧仅只读，缺字段 unknown；索引重建非空成功假象；三页可导航 | A05 |
| T28 | 中文/空格路径、窄屏/键盘、长文本 | 操作三页 | 中文可读，键盘可用，状态不只靠颜色，错误/加载/部分成果清晰；无空壳第四页 | A05 |
| T29 | CLI-only 无 Web 依赖；Skill 发起任务 | 原命令流程 | start/status/wait/cancel/verify/freeze/reveal 兼容；Skill 不读私有映射；本地 config 自动加载一致；Web 不必须常驻 | A06 |
| T30 | macOS 真机、授权 CLI、合成 Document 和 Build | start→wait→评审/verify→freeze→reveal | 记录各 CLI 真实配置/观测、quorum、测试、清理及受限项；实际 Web smoke；不使用 fake 冒充 | A06 |
| T31 | Windows 真机、PowerShell/Git Bash、授权 CLI、合成 Document 和 Build | 同 T30，增加 .cmd、路径、伴生锁 | 同 T30；真实 Windows 进程/锁/cleanup/重建/浏览器认证；无环境 BLOCKED | A06 |
| T32 | clean install/升级/回滚 fixture | 按文档启动/停止/恢复 | 无自动修改全局/依赖安装；验证备份、旧版只读及运行隔离，撤销不覆盖新日志；独立审阅无未关闭P0/P1 | A06 |
| T33 | Review/Deep/严格隔离/多格式解析/融合 | 检查范围 | 明确 deferred/NOT_APPLICABLE，不声称通过未来功能 | 范围 |

补充：模型/费用未知必须保留 unknown；匿名 Candidate 单槽资格与 Run 裁决、Delivery 验证独立；V1.5 不需要实现真实 Delivery 生成器，但状态/版本/门禁可用合成事件测试。Windows 无法验证不能用 Linux 模拟代替。真正实际 CLI 失败如限流也要记录；只有独立完成有效任务的候选算通过。Tier 1 不是恶意沙箱；严格隔离不在 A。

## 门禁

- G0：T00、B01–B09 核查、独立实施预审，真实失败可归因，不擅改真值；无阻断方案问题。
- G1：A03 关键 PoC（T09–T16、T22/T23 最小认证握手）及并发证据；架构不可行则最小 ADR 提案暂停相依开发。
- Gate A：T00–T32 所有必选通过、当前阶段 P0/P1=0、独立验收报告与回滚说明齐全；不适用只可用于真实明确延后/平台未声称支持但双平台验收仍标 BLOCKED。若未全部完成，状态 PARTIAL/BLOCKED，不能宣告 V1.5 完成。
