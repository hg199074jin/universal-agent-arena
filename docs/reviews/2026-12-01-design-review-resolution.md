# 2026-12-01 设计审阅裁定记录

状态：设计 v0.2；仅文档修订，尚无代码或本机测试通过的结论。

| 去重后审阅主题 | 裁定 | 修改位置及理由 |
|---|---|---|
| Codex 非 Git 与 output-schema | 采纳 | 规范 6、计划 0/2、兼容研究 1；仅可信副本，原生 schema 为增强 |
| Claude 权限与版本、agy 审核 | 修正后采纳 | 规范 6、计划 0/2、研究 1；Claude protected writes 可通过，但 ask/deny/关键操作仍可能拦截；agy 工具许可不等于 Artifact；不未经实测断言历史版本行为 |
| 自我破盲、原始日志、分支、自报 | 采纳 | 规范 4/10/11、计划 4/5；私有映射+脱敏包+裁决冻结后 reveal；同用户并非强制隔离 |
| Judge 上下文 | 采纳 | 规范 10、计划 4；基线+定向核验，分块索引 |
| CLI 信封/业务 JSON | 采纳 | 规范 6/11、计划 1/2/4；文件→终态 JSON→文本线索，schema_valid 独立，文本不计 quorum |
| 跨平台、.cmd、进程树 | 修正后采纳 | V1 macOS；shutil.which、POSIX TERM/KILL、Windows 预留 best-effort 分支；不假称 Windows 或脱离进程树的强制清理 |
| 大资料/CoW/symlink/随机目录 | 采纳 | 规范 8、计划 3；默认 1 GiB/2000 文件，CoW 普通复制回退，拒绝所有链接及特殊文件，源哈希；不是 OS 沙箱 |
| Build 依赖/dirty/测试/融合 | 采纳 | 规范 8/10、计划 3；可信 bootstrap/独立时限；V1 HEAD 或用户明确生成快照，不自动 stash；独立验收、测试/配置 Diff、独立融合重验 |
| 并发、轮数/预算 | 采纳 | 规范 7、计划 1/2；能力门控，不保证硬费用限制 |
| Deep 质疑隔离与归档 | 采纳 | 规范 10/11、计划 4；新会话/独立只读副本、受限权限及 round2-critiques |
| Quick 与 quorum | 采纳 | 规范 9、计划 1/4；配置优先/轮换；0/1/2+、PARTIAL_QUORUM |
| 长任务、短引导 TASK.md | 采纳 | 规范 5、计划 2/5；start/status/wait/cancel、原子状态、不泄露 argv |
| 环境继承冲突 | 修正后采纳 | 规范 7、计划 2；默认继承+denylist、显式 allowlist、Magpie 包装器实测；不视为秘密隔离 |
| 正交维度、模型名、Schema 漂移 | 采纳 | README、规范 7/9/11、计划 0/1/4、研究 1/2；无固定模型 ID |
| Orca 阶段与预检阻塞 | 采纳 | Phase 6 独立；≥2 实机可继续，其余 fake-cli，四 CLI 正式发布仍须四者实测 |
| License | 暂缓 | 开源授权须由所有者决定；保留 TBD，不代为授权 |

补充决策：明确 YOLO 外部隔离运行门禁、独立验证并非绝对证明、原生 Schema 能力按版本探测、固定 CLI 启动入口不能绕过 Magpie 包装器。所有新阈值为可配置设计默认值，不是性能实测。CLI 官方文档见兼容性研究。未确认的历史版本行为在 Phase 0 以实测解决。