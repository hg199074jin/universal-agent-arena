# Backlog — Universal Agent Arena V1.5→V3.0 全周期

## P0/P1（Phase A 必须修复）

- [ ] B01 资格判定重复：runner.py 与 results.py 各自重算 eligibility；统一单一资格函数 `arena/eligibility.py`（覆盖 scheduler 第三处判定：WorkerResult.eligible 属性删除，只留原始事实）；Build 无验收不得标 PASSED/正式胜者。RED：B01a/B01b。
- [ ] B02 配置加载未实现优先级：`start` 仅 `--config` 或默认；实现显式 > ARENA_CONFIG > repo agents.local.json > 默认，记录来源，CLI/Web/Skill 一致；无效显式报错不静默回退。
- [ ] B03 preflight 自动修复全局配置：改为默认 check-only；授权 repair 走锁/备份/原子写/回读；报告差异并可阻断不安全启动（exit 2）；不改 Magpie。
- [ ] B04 模型证据不足：requested/configured/observed 三层分开记录，未知 null+reason；不伪造实际运行模型；匿名投影不暴露。
- [ ] B05 进程/恢复/日志：PID+启动身份、心跳租约、恢复扫描、残留告警；**有界 I/O**（读分块超限拒绝、写侧截断+marker，g0-closure.md P1-04）；不声称同账号进程已强制隔离。
- [ ] B06 Quick 轮换不持久化、匿名槽不稳定：冻结稳定 public slot + 独立私有身份映射；轮换持久化；裁判顺序另行随机。
- [ ] B08a（A 范围）结果体积/路径/日志/输入限额与快照完整性：超大 JSON、日志、文件、symlink/junction、路径穿越、hash 变化按冻结限额（g0-closure.md P1-07 阈值表）拒绝/截断；截断 JSON 不得当 valid。
- [ ] B09 Mac/Windows 两模式单独 E2E；Windows T31 无环境 BLOCKED。

## P1（Phase A 地基，PoC 验证）

- [ ] events.jsonl 追加式事件日志 + hash 链（seq/prev_hash/sha256）+ 伴生锁 + flush/fsync + 损坏 fail-closed。
- [ ] catalog/events.jsonl 注册/tombstone/跨运行业务事实；未注册不调度；tombstone 排除。
- [ ] SQLite 派生索引（index_schema_version、关闭连接后重放、INDEX_REBUILDING/lag、缺失索引≠空历史）。
- [ ] R13 遥测分流（R01 主链之外，高频可丢可采样，不得授权清理/预算释放/重放）。
- [ ] Run/Attempt/DeliveryVersion/BlindState 三（+Blind）状态机与非法边 409。
- [ ] 单槽 cancel/replay；API /api/v1 + SSE + 一次性交换码认证（R16）。
- [ ] 三个 Web 页面 MVP；CLI-only 兼容；clean install/升级/回滚。

## P2（记录，不阻断 Phase A）

- 运行器被 SIGKILL 时 worker 可能成孤儿（TERM/INT/HUP 已处理）。
- Adapter 能力标志按 Phase 0 固定版本硬编码，不解析旧版 --help。
- 测试完整性固定路径启发式（后续 L1–L2 确定性验收）。
- 未实现：Review/Deep/严格隔离/多格式解析/融合（T33 deferred）。
- Linux、Orca 适配器、Track Benchmark、Dashboard 暂缓。

## 明确不做

- 不建设账户、收费、订阅、商业计费、云端商业基础设施。
- 不安装全局软件/调度软件（MCO、AI Council 等）；不改 Magpie。
- 不自动合并 main / force push / 部署；不自动开 PR。
- 不上传真实企业资料、私有运行数据、API Key、用户配置到远端。
