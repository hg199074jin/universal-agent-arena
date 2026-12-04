# 02 Phase B-a / V2.0a 核心可用闭环

## 目标、范围与依赖

在已验证 Phase A Core/事件/盲审/三页 UI 上，交付高频 Review 1+1、可引用资料、L1–L2 证据核验、受控只读裁判、MD/JSON 简单成果及 Build Winner 独立验收。不是 Deep、多裁判团、DOCX复杂结构、OCR、Office/PDF 导出或 Apply。对应 M01/M03/M04/M05/M08；按冻结规范 §4.2、7、9–11、15 Gate B-a。依赖 Gate A 核心；跨平台未验证分开标记。

## 推荐拆解（每项细化为小 PR）

| ID | 任务与路径（建议，按 A 实际布局调整） | 验收 |
|---|---|---|
| BA01 | evidence/{ingest,anchors,manifest_summary}；schema v2 与 worker-result 1.0 兼容 | BA-T01/02 |
| BA02 | evidence/{checks,formats}；TXT/MD、CSV、XLSX、文本 PDF、Git/Test L1–L2 | BA-T03/04/05 |
| BA03 | adapters/http_api.py、review/{rule,evidence}；只读工具、Review 1+1、模型/usage | BA-T06/07/08 |
| BA04 | delivery/{version,synthesis,validation}；Winner/简单 Fusion MD/JSON、盲态预览 | BA-T09/10 |
| BA05 | workspaces/verification；Build Winner post-run、独立快照与测试 | BA-T11 |
| BA06 | 评审页内嵌锚点/预览及最小人工结构化/CLI 决策；真实 Review/Build 验收 | BA-T12/13 |

## 实现与契约

Ingest：相同冻结 snapshot 对所有 Worker；manifest_summary 包含 file_id,relative_path,type,size,hash,page_count/sheets/columns/rows,parse_status,coverage_limitations。生成有锚点的可读分页视图和 anchor dictionary，Worker 引用 anchor_id+摘录/值而不是拼 bbox。EvidenceRef={anchor_id,input_snapshot_id,source_hash,extractor_version,locator,content_hash}; locator 为按格式的 tagged union。Claim ID run/attempt 内唯一；保留 kind=fact/inference/risk、主体/期间/金额/单位、evidence_ids、反证和限制。V1 locator 适配为 legacy/unverified，不伪造精确坐标。大文件按页/表/区间读，有大小/覆盖限制；源 hash 变化 stale。优先标准库、openpyxl、pypdf/pdfplumber（PoC 确定），不装重型 Docling/OCR。数值 Decimal、可复算条件/舍入/单位；XLSX formula 与 cached value 区分，文本 PDF 页级可靠即可，不虚构 bbox。L1 existence 与 L2 accuracy 分开；L3/4 未完整实现，语义审查明确人工/模型性质。

HTTP Adapter：OpenAI-compatible/Anthropic-compatible profile 和显式 Magpie endpoint，模型/provider 配置不硬编码；凭据 env/安全存储引用，TLS/loopback、超时/取消、输出限制、错误分类、能力探测。禁止静默 fallback。真实 usage/估计/unknown 分开。只读工具 allowlist get_manifest/get_anchor/read_range/get_check_result，按授权 snapshot、分页/大小限制、匿名投影；不暴露 shell/fs/network/write。API 密钥缺失或无授权则规则+人工/legacy，标 Active Judge 未验证。与现有 CLI Worker 兼容。Review=一个执行者+Rule Judge+独立 Evidence/Domain Judge，无排名，缺复核不算完成；操作员可见唯一执行者，裁判仍匿名。Baseline 在候选进入裁判上下文前冻结，rubric 校验权重/锚点/否决，重大确定性失败不可投票覆盖。

DeliveryVersion 独立 Run：MD/JSON Winner 或简单 Document Fusion 仅已裁定主张、来源及证据，拒绝项不复活，新命题必须复验，未决保留；默认盲态合成与预览，后续用户揭盲；人工改判写新 Decision/DeliveryVersion，旧版 stale/审批失效。Build 默认 Winner，可信代码 Tier1 post-run：全部 Worker 清理后独立副本验证，夹具不分发给 Worker；不称严格 held-out，不自动 Apply。无验收不算 verified winner。

契约拟定：Event 增加 INGEST_FROZEN、CHECK_COMPLETED、REVIEW_COMPLETED、DECISION_RECORDED、DELIVERY_VALIDATED；artifact schema 版本化，原 hash 不变。GET /runs/{id}/evidence、POST /runs/{id}/verify（anchor/claim ID）、GET /artifacts/{id}/preview、POST /runs/{id}/deliver、/decisions；状态/幂等/认证沿用 A。API 对未支持格式明确 unsupported，不开放任意路径。Web 只在现有评审页内嵌，不先做全七页。实际 schema/OpenAPI、CLI/测试命令由预审冻结。

## 验收（必选；Given/When/Then）

| ID | 用例与预期 |
|---|---|
| BA-T01 | V1 结果导入→保持原 hash/legacy 状态，新 schema 校验，未知字段不伪造 |
| BA-T02 | 多文件/大表→相同锚点包、分页限额、覆盖/截断标记；错误或歧义 anchor 不自动通过 |
| BA-T03 | MD/CSV/XLSX/文本PDF/Git/Test 各正确引用→原件 hash/位置/值可追溯 |
| BA-T04 | 错页/格/主体/期间/金额、同名文件、原件变更、公式缓存、扫描件→fail/unresolved/unsupported；不得误判通过 |
| BA-T05 | Decimal 合计、过滤、单位、舍入及重复记录→可独立复算；同金额不能直接认定重复支付 |
| BA-T06 | API 真实授权/模拟错误、无 key、模型不一致、未知 usage→不泄密、不静默换 provider、明确降级 |
| BA-T07 | 恶意工具参数/路径/Shell/写入→只读工具拒绝；候选身份、操作员 Cookie 不进 Judge 上下文 |
| BA-T08 | Review 1+1→独立复核真实证据，无排名；缺复核未完成；操作员可见身份不破坏裁判匿名；Race 门禁无回归 |
| BA-T09 | Winner/Fusion 新命题或被拒项→复验或剔除，MD/JSON 结论一致、盲态可预览 |
| BA-T10 | 人工改判/过期版本→新 Decision/DeliveryVersion，旧产物仍在、旧审批失效 |
| BA-T11 | Build Worker 未退出/清理不明/测试失败→不得通过；成功独立后置测试仅标 isolated_post_run，禁止自动 Apply |
| BA-T12 | 真实合成 Document Review + Build Winner 各至少一场；独立人工核对关键结论、实际 model/usage/测试证据 |
| BA-T13 | A 全量回归、旧 CLI/Skill、Web 锚点预览与权限；无当前阶段 P0/P1 |

测试：沿用 A 的 unittest/fixture/CI，新增格式 fixture（含负例）、HTTP mock + 已授权真实 API（无授权标 BLOCKED）、独立 judge 记录；不使用真实企业资料。报告按 docs/validation/phase-b-a/。Gate B-a 与冻结规范同时满足后自动进入 B-b；不将未实现 L3/4 或严格隔离算 PASS。
