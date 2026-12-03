# Backlog — Universal Agent Arena V1.5→V3.0 全周期

## P0/P1（Phase A 必须修复）—— 全部完成 ✅

- [x] B01 资格判定重复：`arena/eligibility.py` 单一资格函数（process/cleanup/schema/integrity/verification vetoes；Build 无 PASSED 不得标正式）；scheduler 第三处判定删除（WorkerResult.eligible 移除，只留事实）。RED：B01a/B01b 探针 PASS。
- [x] B02 配置优先级：显式 > ARENA_CONFIG > repo agents.local.json > 默认；`config_source` 记录；无效显式报错不静默回退（test_config_resolution）。
- [x] B03 preflight：默认 check-only（差异 exit 2 阻断且不写）；`--repair` 须显式（锁+时间戳备份+原子写+回读）；不改 Magpie。
- [x] B04 模型三层证据：requested/configured/observed 分离；未知 null+reason；匿名投影不暴露；真实 E2E 仅 claude 信封可见、其余 `cli_envelope_not_exposed` 诚实记录。
- [x] B05 进程/恢复/日志：PID+启动身份 cleanup 校验；不确定→INTERRUPTED/cleanup_uncertain；残留告警；有界 I/O 双向（写侧截断+marker、读侧 tail only、超限拒绝）。
- [x] B06 Quick 轮换持久化（allocation_key catalog 世代）、稳定匿名槽creation→packet 一致、blind-map 仅私有 0600。
- [x] B08a（A 范围）结果体积/路径/限额：schema maxBytes/maxProperties、结果 8MiB/深度 64、日志 10MiB 截断、路径穿越/symlink 拒绝；截断不当 valid。
- [x] B09 Mac E2E 两场真实通过（Document PASS_WITH_NOTES 3/4；Build PASS 2/4；诚实降级记录）；Windows T31 BLOCKED（无环境）。

## P1（Phase A 地基，PoC 验证）—— 全部完成 ✅

- [x] events.jsonl 追加式事件日志 + hash 链（seq/prev_hash/sha256）+ OS 级伴生锁 + flush/fsync + torn-tail 恢复 + 损坏 fail-closed（两真实进程验收）。
- [x] catalog 注册/tombstone/终态/未注册残留告警/跨运行事实；symlink 逃逸拒绝。
- [x] SQLite 派生索引（schema_version、原子重建、INDEX_REBUILDING/MISSING/STALE/OK、并发串行、缺失≠空历史）。
- [x] R13 遥测分流（非权威、无 fsync、无 seq、8MiB 截断、丢失不影响发现）。
- [x] Run/Attempt/DeliveryVersion/BlindState 状态机 + 非法边拒绝 + Blind 不可逆。
- [x] 单槽 cancel/replay（attempt 保留、冻结后拒绝、基准校验）；API /api/v1 + SSE（公共事件）+ 一次性交换码认证（128bit/60s/单次/实例绑定）。
- [x] 三个 Web 页面（无构建、textContent-only、严格 CSP、CSRF/Origin/Host 门）；CLI-only 兼容；clean install/rollback。

## P2（记录，不阻断 Phase A）

- [ ] 运行器被 SIGKILL 时 worker 可能成孤儿（TERM/INT/HUP 已处理）。
- [ ] Adapter 能力标志按 Phase 0 固定版本硬编码，不解析旧版 --help。
- [ ] 测试完整性固定路径启发式（后续 L1–L2 确定性验收）。
- [ ] 未实现：Review/Deep/严格隔离/多格式解析/融合（T33 deferred，B-a/B-b 范围）。
- [ ] Linux、Orca 适配器、Track Benchmark、Dashboard 暂缓。

## 浏览器验收残项（Gate A PARTIAL，遗留）

- [ ] 完整会话 boot 的浏览器内演示：沙箱进程控制阻断（60s 码窗口 vs server 存活）；HTTP 级等价行为已全过。可在普通终端（非沙箱）手动 `arena.py web` 后浏览器打开 URL 补验，不影响 Gate A 其余结论。

## 明确不做

- 不建设账户、收费、订阅、商业计费、云端商业基础设施。
- 不安装全局软件/调度软件（MCO、AI Council 等）；不改 Magpie。
- 不自动合并 main / force push / 部署；不自动开 PR。
- 不上传真实企业资料、私有运行数据、API Key、用户配置到远端。
