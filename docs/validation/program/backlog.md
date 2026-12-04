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

## P2（Phase B-a 计划复核记录，非阻断）

- [ ] 六个新事件 kind 的幂等键/可见性/关系（DECISION_RECORDED vs DELIVERY_VERSION_CREATED/SUPERSEDED/approval 事件）。
- [ ] Anchor 派生细节（file_id/canonical locator/hash 长度/确定性测试）；ingest 读冻结 prepared 副本；read_range 从冻结 artifact 提供。
- [ ] 解析器细节：XLSX 日期/数字样式、inline strings、zip 成员/比率/数量上限、加密条目；PDF ObjStm/xref-stream、字符串转义、hex、TJ kerning、单流解压上限；fixture 生成器；extractor_version 策略。
- [ ] 文件清单补齐：config.py/config.schema.json/agents.example.json、worker-result.schema 1.0 兼容 ADR+回归、judge_packet legacy adapter、新目录 tests/__init__.py、verify CLI 兼容、verification.py 路径歧义。
- [ ] RED 证据格式（命令/exit code/失败名/HEAD）与 RED-commit-before-GREEN；BA-T01 字节不变断言；canary 环境注入；不删除既有测试。
- [ ] 流程：逐任务 ledger；独立 code/evidence 复审与 Gate 验收区分；Windows 子项 BLOCKED。
- [ ] 测试补充：BA-T04 合并单元格/缺页；BA-T10 409 版本冲突；BA-T09 traceability/unresolved/degradation 报告；blind_compromised 时拒绝合成。
- [ ] worker-result 1.0 schema 文件变更需 ADR + 旧结果仍通过校验的回归测试。
- [ ] review 策略执行者选择规则；未知 strategy → CONFIG_INVALID；strategy 写入 RUN_CREATED/replay；review 身份展示投影（非匿名 public_status）。
- [ ] gate-matrix B-a 行补 PARTIAL 规则（D18）（已补）；§12 "ledger" 指向六件持久化文件。
- [ ] Document 证据放置补充：plan L111 的"复制或只读链接"措辞已改为仅复制；BA01 必须刷新 prepared_hashes。
- [ ] `/verify` 版本冲突使用 VERSION_CONFLICT（与 web/_check_version 一致）；审批配置键名 `delivery.require_approval`。
- [ ] worker-result 1.0 schema 增加可选 `anchor_id`（additionalProperties:false）并加旧结果兼容回归。
- [ ] 公开 DECISION_RECORDED payload 在 SSE 前脱敏。

## P2（记录，不阻断 Phase A）

- [ ] 运行器被 SIGKILL 时 worker 可能成孤儿（TERM/INT/HUP 已处理）。
- [ ] Adapter 能力标志按 Phase 0 固定版本硬编码，不解析旧版 --help。
- [ ] 测试完整性固定路径启发式（后续 L1–L2 确定性验收）。
- [ ] 未实现：Review/Deep/严格隔离/多格式解析/融合（T33 deferred，B-a/B-b 范围）。
- [ ] Linux、Orca 适配器、Track Benchmark、Dashboard 暂缓。

## 浏览器验收（已关闭）

- [x] 完整会话 boot 的浏览器内演示：改用 `launchctl submit` 真实进程 + Playwright 在 60s 码窗口内完成；T28 三页操作证据见 `browser-smoke/README.md`。

## 明确不做

- 不建设账户、收费、订阅、商业计费、云端商业基础设施。
- 不安装全局软件/调度软件（MCO、AI Council 等）；不改 Magpie。
- 不自动合并 main / force push / 部署；不自动开 PR。
- 不上传真实企业资料、私有运行数据、API Key、用户配置到远端。

## Phase B-a residuals（2026-12-03）

- BA-T06 真实授权 HTTP API 子项：BLOCKED（无授权记录，D18）；rule+human/legacy 已覆盖。
- BA-T12：真实 Document Review + Build Winner 各一场自动化部分已完成（CLI/Web E2E）；关键结论/model/usage 证据的操作员独立人工核对仍未完成——完成前不自证 PASS。
- BA03 RED commit 缺失（测试随 GREEN 提交，负例直接覆盖）——Gate B-a 审阅时请独立复核。
- DOCX/OCR、L3–L4、ClaimGroup、Deep、multi-panel、arbitration、预算、导出、Build Apply：按计划属 B-b/B-c，未在 B-a 声称。

## Gate B-a 复审残余 P2/P3（非阻塞，随 B-b 处理，2026-12-03）

- deliver 端点：验证失败/未冻结的 RuntimeError → 409 STATE_CONFLICT（非 BLIND_COMPROMISED）；invalid decision_type → 422 INVALID_SCHEMA（**已在本加固 commit 修复**）。
- execute 响应 preview_ref 指向 deliveries/<id>/v<N>.json（**已修复**）；runner postrun TIMEOUT 标签 acceptance_timeout（**已修复**）。
- HTTP adapter（BLOCKED 路径）：EXTERNAL_INTENT/RESULT 事件未发（仅成功审计行）；body usage 未采用；run_review 用 default_config() 预算；blind 事实（active_judge_unverified/judge_identity_sealed/operator_identity_visible）未记录；baseline_hash 恒 None —— 随真实授权或 B-b 处理。
- BA01 加固：evidence/ 目录未进 RUNNER_OWNED_FILES 冲突检查；_copy_tree(exclude={'evidence'}) 仍为全深度排除；_walk_prepared 无敏感名过滤；ingest 超时抛错而非 unsupported(coverage)。
- record_check 非原子重写 manifest-summary.json（checks.jsonl 为真实记录）；ingest DEFAULT_LIMITS['max_view_bytes']未用（执行用 anchors.MAX_VIEW_BYTES）；version.py 死循环已清理。

## Gate F（2026-12-04，F13 终审 + round-2/3 P2 清单）

- evidence 页 onerror 后关闭流，无自动重连/Last-Event-ID 续读（网络抖动需手工重开）。——**已修复 018d9d8（不关闭，浏览器自动 Last-Event-ID 续读）**
- smoke SSE_MAX_SECONDS 恢复为硬编码 60（应保存原值）。——**已修复 018d9d8（保存/恢复原值）**
- agents 页读 default_config 而非生效配置（既有 P2）。——**已修复 018d9d8**

- restore 只对 tombstone 分叉拒绝（备份后的确认/trial 事件可被静默覆盖）——建议对任何分叉拒绝或显式告警。——**已修复 018d9d8（任意分叉拒绝）**
- 导出别名无盐可链接（sha256 前缀无 per-run 盐）；backup_root rmtree 无重叠防护。——**已修复 018d9d8（per-report 盐 + 重叠拒绝）**
- agents 页读 default_config() 而非生效配置；restrictions 为硬编码常量。——**已修复 018d9d8（读取生效配置；restrictions 保留为 UI 安全说明）**
- show(version=None) 偏好旧确认；test_web_d_contracts 用例名与实际路径不符；test_web_pages.py `or True` 死断言已随本轮修复复核。——**show 已修复 018d9d8（最新事件优先）**
- track.schema.json 未约束 split 取值集。——**已修复 018d9d8（enum）**
- Web 历史索引对 CLI 创建的 run 需手工 doctor --rebuild-index（文档已写明）。
- evidence 页英文错误文案；<noscript> 在 template 内永不显示的文案位置。
- traceability.md 引用不存在的 scripts/arena/model_evidence.py；phase-d-plan.md 引用不存在的 test_split_integrity.py——文档漂移修正随本轮处理。
- M07 画像/趋势/Pareto PARTIAL（见 final-report §5）。
- F11 "clean 环境实测" 仅为临时 HOME 模拟。
