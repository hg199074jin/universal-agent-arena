# 10 参考实现、FAQ、术语、安全与发布回滚

## 可直接阅读的参考实现（仓库实际存在）

| 任务 | 推荐先阅读 |
|---|---|
| eligibility/结果 | [results.py](../../../scripts/arena/results.py)、[scheduler.py](../../../scripts/arena/scheduler.py)、[test_results.py](../../../tests/unit/test_results.py)、[test_regression_edges.py](../../../tests/unit/test_regression_edges.py) |
| 现有状态/CLI 生命周期 | [runner.py](../../../scripts/arena/runner.py)、[manifest.py](../../../scripts/arena/manifest.py)、[arena.py](../../../scripts/arena.py)、[test_runner.py](../../../tests/integration/test_runner.py) |
| 配置及模型预检 | [config.py](../../../scripts/arena/config.py)、[preflight.py](../../../scripts/arena/preflight.py)、[agents.example.json](../../../config/agents.example.json)、[test_preflight.py](../../../tests/unit/test_preflight.py) |
| 进程与工作区 | [process.py](../../../scripts/arena/process.py)、[workspaces.py](../../../scripts/arena/workspaces.py)、[test_workspaces.py](../../../tests/unit/test_workspaces.py)、[test_scheduler.py](../../../tests/unit/test_scheduler.py) |
| 盲审 | [judge_packet.py](../../../scripts/arena/judge_packet.py)、[test_judge_packet.py](../../../tests/unit/test_judge_packet.py)、[SKILL.md](../../../skills/universal-agent-arena/SKILL.md) |
| 模拟执行 | [fake_agent.py](../../../tests/fixtures/fake-cli/fake_agent.py)、[fake_cli.py](../../../tests/fixtures/fake-cli/fake_cli.py)、[worker-result schema](../../../schemas/worker-result.schema.json) |

历史参考：[Windows 兼容提交](https://github.com/hg199074jin/universal-agent-arena/commit/98426f8)、[模型预检提交](https://github.com/hg199074jin/universal-agent-arena/commit/c21fa6d8aebb46ae879a934607cb14a7e0b292e4)、[历史验收](../../validation/core-acceptance.md)、[V1 使用指南](../../usage.md)。短 SHA 为已知历史提交标识，实际开发先 git show 验证；不把历史报告当本轮实机验证。旧 save_manifest/atomic JSON 可参考原子写方法，但不能继续作第二真相源。既有测试中对 AWAITING_JUDGE 等 legacy 状态的断言要兼容，不盲改 oracle。原 V1 设计与二审 ADR 是主要参考；外部 Promptfoo/Parallel Code/Orca 仅作为评审交互参考，不要求复制代码或重新研究全部竞品。

## FAQ / 常见陷阱

| 问题 | 处理 |
|---|---|
| DB 更容易写，能否直接更新状态？ | 不可；权威事件唯一，投影可删除。 |
| 日志每条都 fsync？ | 只对业务事件；遥测独立、有界、允许丢失。 |
| 已有 .write.lock 文件就是锁住？ | 否，依 OS 锁状态；禁止删除锁文件来解锁。 |
| events.jsonl 可直接排他锁吗？ | 禁止；伴生锁，Windows 真实读写验证。 |
| 心跳过期就是退出？ | 否，核对 PID+启动身份、intent/result，未知不重发。 |
| 创建目录就启动？ | 否，初始事件和 catalog 注册同时有效才可调度。 |
| valid JSON 就是有效候选？ | 否，进程/cleanup/Schema/完整性/适用独立验收。 |
| 单槽重跑能改模型或替换冻结候选？ | A 不能；新 attempt 同基准，冻结后拒绝原 run 变更。 |
| 浏览器能直接读取 runs/ 吗？ | 禁止，只能 Core 的授权公共投影。 |
| Cookie 用端口区分？ | Cookie 不按端口隔离，需实例区分与服务端校验。 |
| 无裁判可否给演示评分？ | 不可，显示等待外部裁判。 |
| 旧 run 要补全事件吗？ | 不可，legacy 只读、缺字段 unknown。 |
| macOS 通过能算 Windows 通过？ | 不可，真实平台阻断明确记录。 |
| Tier1 等于 OS 沙箱？ | 否；可信本机防误读，严格隔离延期。 |
| 能不能同时实现 Review/Deep/多格式？ | 不，本轮不做。 |
| model observed 缺失能用 configured？ | 不可，三层独立，unknown。 |

## 术语

Run=一次任务执行与裁决；Slot=稳定匿名候选编号；Attempt=同槽一次实际执行；Replay=新尝试而非 token 级续跑；Catalog=跨 Run 注册及全局业务事件；Artifact=带 hash 的不可变对象；Projection=派生查询视图；Quorum=有效候选数与降级；BlindState=独立身份封存/揭盲；DeliveryVersion=独立交付版本骨架；Intent/result=外部副作用前后证据；Legacy=旧 V1 只读适配；Tier1=本机防误读非恶意隔离；SSE=服务端事件流；Gate=可核验退出门禁；P0/P1/P2=阻断/重要/一般风险。

## 安全与合规

- 仅明确授权资料及模型提供商；local-first 不意味着推理数据不离机。真实企业审计资料不用于默认测试。CLI/API secret 通过环境引用或安全存储；日志脱敏；不打印实际 config/环境。
- Worktree/同账号目录不是 OS 隔离；不可信仓库、脚本或高风险资料禁止在 Tier1 默认执行，需后续经验证的严格模式。A 不自建沙箱，不虚称 held-out。CLI restricted-unattended，禁止默认 YOLO 或自动批准权限。
- 文件与事件大小、路径、解析及日志限额；输入/输出/Markdown/Diff 一律不可信；受控目录、拒绝穿越、无任意 Shell/文件浏览接口。Host/Origin/CSRF/session/code/实例、CSP/no-store/no-referrer；只监听 127.0.0.1，拒绝公网/任意转发。
- 盲审前私有 mapping、真实身份、原始日志、模型用量关联、路径不得进入公开投影；用户显式提前泄漏记录 compromised，不假装恢复。既有 V1 自动 global repair 要改 check-only；批准 repair 仅明确键/备份/锁/回读。
- License TBD；新增依赖需许可证及供应商条款清单，不擅自宣布商业分发。不要自动安装工具、购订阅、提交凭据或真实数据。

## 发布/回滚（A06）

1. 开发分支构建验证、测试及证据审阅；记录 HEAD、Python/CLI/Web 依赖版本、支持平台和已知限制。不自动 tag release/main merge/deploy。
2. 安装说明写清 CLI-only 与可选 Web；新协议使用独立数据目录或明确升级选择，旧 run 只读不原地迁移。升级前备份全部权威 events/catalog/artifacts 和必要配置（秘密不复制入 repo），确认没有活跃/未知外部 intent；停止 service/runner 后操作。
3. 验证备份可读、引用 hash、恢复新协议索引；DB 可删除重建。未完成注册/未知进程不得自动重发。
4. 回滚代码使用独立旧版 worktree/原 V1 数据目录；不得用旧版程序写新协议日志或覆盖冻结数据，不能假设旧版可读新 schema。必要时停用 Web、保留新数据、使用新版本只读工具导出诊断；用户确认后按备份恢复（不丢后续事件）。
5. Windows 关闭连接后才能清理索引；停止进程核对身份；模型 repair 备份只在用户批准且验证目标未被他人改变时恢复。禁止 reset --hard、force push、删除用户源资料或擅自卸载。
6. 汇报发布限制：未实测平台/CLI/费用、可选依赖、遗留 P2；Gate A 不满足即 PARTIAL/BLOCKED。等用户审阅决定合并。
