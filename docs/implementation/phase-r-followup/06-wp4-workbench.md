# 06 WP4 · 真正可用的 Web 工作台

固定 ADR-R01–03，不反悔。F-R10–12 及原 R17，依赖 WP2 scope/CAS、WP1/3 真数据。保持轻量现有 JS/HTML/CSS，不引入新前端框架/用户账户。现有 app.js +20/-3、index.html 未改不能证明业务已实现；本轮必须实际更改必要交互和后端。目标不是视觉重做，是可操作闭环。

## 1. Pack 导入（F-R10）
文件 scripts/arena/taskpacks/loader.py、strategy/taskpacks.py、web/app.py、web/static/{app.js,index.html,style.css}。先在 POST /packs 后端真正 fail-closed，直到受控导入完成；原 ARENA_DISABLE_UNVALIDATED_PACKS 默认0 是加载开关，不是 Web 导入门禁。保留已有可信内建 pack，不误伤原任务。
- 当前 JSON {path:text} 格式保留。预览解析大小/文件数/单文件/总量/重复键、规范化路径冲突/Windows 保留名、绝对路径/UNC/驱动器/..、NUL/符号链接/reparse、严格目录/扩展 allowlist、安全 schema、版本/rubric/权限。非空 authorization_ref 不能作为授权，外部 pack 不扩大 Shell/network/file scope，不执行任意脚本，不泄露私有 oracle。
- 设计 preview/confirm 两阶段（可沿用 POST mode 或明确契约）：preview 只读返回 normalized manifest、pack_hash、source、版本、requested permissions、warnings、确认 token；确认必须绑定内容 hash、instance/session、scope、有效期、操作员显式批准；篡改 payload/hash、过期、重放、不同权限拒绝。未通过门禁 API 直接 403/PACK_IMPORT_DISABLED，不靠页面不显示。
- loader 同文件系统安全临时目录完整校验写入/hash/fsync、伴生锁防覆盖，原子发布+可恢复 catalog/事件注册；中断无可用半成品，已注册读时验证 hash，旧版本不可覆盖；重复/大小写冲突拒绝。保留原 schema/权限防护。
- Web 文件选择（不上传真实企业资料至外部）、预览内容/权限、确认、错误/成功、版本列表、选择真实 Pack 创建任务；实际 plan 与 Worker 输入引用同 pack hash。不能只显示 pack_id/version/hash。
S20–21：真实合法 Pack Web preview→confirm→任务实际使用；拒绝非法路径/权限/篡改/无确认/重复版本/中途失败，检查无副作用；默认硬门禁状态负例。若尚未实现，继续 INCOMPLETE_INTERNAL，不以禁用当完成。

## 2. 证据工作台（F-R11）
文件 web/static/app.js 414–466、index.html、style.css、web/app.py _claims_payload/_evidence_payload/_review_payload/_preview_payload、evidence 格式适配/决策。当前 ul 文本非三栏；实际业务必须能从问题点击到原文。
- 三个可操作区：左侧问题/ClaimGroup/争议（标题、statement、主体/期间/金额、候选匿名 ID、严重度/状态）；中间原件预览（run+artifact+anchor ID、文件类型/实际页/行/格/段、摘录、上下文、来源 hash、限制）；右侧 L1存在/L2数值/L3支持/L4充分、具体理由、反证、裁判意见和人工接受/驳回/修订/待核实。
- 点击左侧加载实际关联 anchors/checks/decisions，而非数量；点击多个证据切换预览；支持多引用、证据不足、格式 unsupported、加载/错误/空状态。使用现有 /claims,/evidence,/review、补 run-scoped preview，后端返回真实 excerpt_or_value/locator_payload/check reason 与 claim version；同 Run ID 稳定，跨 Run 同 ID 不混淆（WP2）。不随意伪造 PDF bbox/Excel 格坐标，不把所有文件当 CSV。提供真实 text/table/range 预览，受限分页、原件不整个送模型。
- 人工操作仅在明确授权写 scope，理由/expected_version/idempotency，更新权威事件与新 decision/version；旧版本 stale/superseded，旧审批失效。只读 grant 显示禁用及原因，后端仍拒绝。人工新主张须复验。引用/主张来自 WP1 指定 V2 而非旧 worker glob，拒绝旧 hash。
- 保留 SSE 为可折叠日志，自动重连 Last-Event-ID；路由/Run切换 close 旧连接，有限事件列表/重试提示；退出/撤销权限不能继续读。所有用户/文档文本安全 textContent/受控渲染，防 XSS。
S22：真实点击 F001→P001/P002 证据及金额/反证→人工改判→实际事件与新版本；MD/CSV/XLSX/PDF/DOCX 按实际解析能力验证，跨 Run 同 ID 不混淆，unsupported 不假定位，测试真实操作。不是 assertIn("claims-pane")。

## 3. Document Web 交付（F-R12）
文件 web/static/app.js 468–503、index.html、web/app.py _deliver_impl/_export_impl、delivery/{version,synthesis,validation,export}.py。
- ADR-R03 已明确：Document 的人工复核、生成、导出、下载允许 Web；仅 Build 目标仓库真实 approve/apply CLI-only。删除过时 D43 “execute/export 全CLI”说明。允许经明确授予写权限的操作员执行；保持 CLI-only freeze 等原门禁，不擅自扩大。未冻结时给明确 CLI 冻结/合法入口提示。
- UI 完整 preview→选择 Winner/Fusion→确认 execute→查看真实内容/状态/版本→选择版本/格式→export→安全下载；人工改判后新版本与旧 stale 明示。后端真实 build_delivery，校验实际裁决、证据及 V2 hash、审批/version；同源 MD/JSON/Word/Excel/PDF。不允许只是 preview 或返回 DRAFT 即“成功导出”。
- 使用真实 artifact 下载接口（run scope、授权、hash、路径限制、content type/disposition、文件大小，禁止任意绝对路径/密钥/私有映射）。明确 v2/v10 数值选择，历史导出显示历史，拒绝公式注入/路径穿越/覆盖、未授权下载、旧审批。Office render_status 依据实际结果。Build 只读真实计划及验收结果（WP2）。
S23：实际 Web 请求（合法 write scope）从已冻结 Document 生成报告，下载有效 Word/Excel/PDF 并解析业务内容同源，V2撤回结论不出现；改判后版本变化；只读/未授权/旧版本/非法路径全部正确。保留原导出安全及 CLI。

## 4. Agent / 模板 / 历史（原 R17）
- Agent center 显示 resolve_config 的实际生效 Agent/模型/effort/能力/限制、requested/configured/observed 与真实验证状态，不凭目录或配置值宣称实际。不得显示凭据/私有路径，不修改 Magpie/全局配置。
- Pack/模板可按版本创建任务，任务计划实际包含 hash/规则。History 用 WP3 真实 cohort/画像/趋势/覆盖/失败/成本；空状态 N/A，低样本无推荐，点击/展开来源。至少任务/评审/证据/交付/Agent/Pack/历史七页之间实际联动，审计用户无需手工找 JSON 才能使用。保持原任务与评审基础功能。
- S24：真实选择 pack→plan/start→history 记录、Agent 生效配置、真实 profile/trend 分母与来源；Production 与 Track 不混。七页实际 DOM 验收见 WP5。不上收费、账号、云服务，不追求额外装饰功能。
