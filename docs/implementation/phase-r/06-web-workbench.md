# 06 R4 完整 Web 工作台

沿用 loopback/实例 Cookie/Origin/CSRF/CSP/路径限制，不新增账户或公网服务。不只做页面结构，业务数据与操作必须实际接通。支持原七页；原 logs/SSE 作为辅助功能。

## R13 跨端授权（ADR-R01）
文件 web/{auth,app,handles}.py, storage/projection.py, scripts/arena.py, web/static/app.js。
现状 issue_code 仅 code→time；exchange 新 Session 无 run grant；create_run 才 grant。history 全索引详情403。保留 session 白名单，补可信 CLI 授权入口：
- 建议 `arena web --root ... --run RUN_ID` 或既有服务本地受限控制入口，具体 CLI 参数预审冻结（未实现不可写成当前命令）。签发前验证 run 注册/根目录/实例及可访问权限，code 128bit+、单次、TTL60、仅绑定实例与指定落地页/允许的 scope/Run，不能由浏览器 body 自授新权限。服务器仅受信本地 CLI 发码，不开放无认证 issue-code HTTP。
- 交换原子消耗 code，服务端校验 landing，绑定会话允许 read/cancel/replay/reveal/decision/deliver/export 等 scope，默认最小读权限，明确批准写；Cookie HttpOnly/SameSite Strict/Path=/，实例区分、退出/过期/重启撤销。重新授权合法历史；禁止在 localStorage/URL query/日志存 code/token。
- 列表过滤或安全元数据+授权提示，详情、SSE、artifact、review、metrics、delivery 使用一致的资源与操作权限。不得让创建来源决定权限，也不得删除 _require_authorized。跨端 create_key replay 遵守 R02。
- CLI 注册事件自动投影或 Web 读时按 catalog 增量更新；仍支持 doctor 恢复，不每次手工重建。历史跨会话 grant 受控；多实例不混淆。R-T41–42。

## R14 Pack 安全导入（ADR-R02）
文件 taskpacks/loader.py, strategy/taskpacks.py, web/app.py, web/static/app.js。
当前格式 JSON {path:text}，非 ZIP，不机械引入压缩库。保留既有 1MiB 限制/不可变版本及基础路径门禁，修补：
- 先限制原始 HTTP/body/Base64 解码尺寸、文件数、单文件、总大小、JSON 重复键；纯文本允许列表与目录结构，不允许任意后缀、设备名、驱动器/UNC、NUL、绝对路径、..、反斜杠/大小写/Unicode 规范化冲突、路径超长、保留 Windows 名字、symlink/reparse 逃逸。解析 JSON-subset YAML 不执行 tags/alias。真实 schema、id/version/min core、roles/rubric/assertions/output template、权限枚举及 manifest hash。
- preview 返回 normalized manifest/pack_hash/权限与警告；确认绑定同一 hash、来源、scope、实例、有效期、操作者确认。非空 authorization_ref 不能自动授权 Shell/network；外部 Pack 只能在既有用户/系统权限交集内运行；不执行任意脚本，私有 golden/oracle 禁止进 Worker view。
- 同文件系统安全临时目录，完整写/校验/hash/fsync，伴生锁防版本覆盖；发布目录+catalog/事件用可恢复注册协议，未注册半成品不可使用，失败清理或隔离；hash 不变、历史版本 immutable。避免 builtin/runtime 同 ID/version 静默覆盖。读时验证实际内容 hash。
- GET 目录展示版本/来源/权限/hash；Web 导入预览→确认→结果，合法 Pack 真实注入任务计划/Worker 输入；若门禁未完，POST 在 API 硬拒绝而非 UI 隐藏。R-T43–44。

## R15 证据中心
文件 web/static/{app.js,index.html,style.css}, web/app.py, evidence/{anchors,formats,ingest,checks,claims,groups}.py。
现有 renderEvidence 连接 /events，显示 seq/kind/slot；保留实时运行日志为可折叠区。真正证据工作区三栏：候选主张/争议（ID、主体、期间、金额、状态）→对应原始资料/锚点（文件、页/行/格/段、摘录、上下文、hash、限制）→L1存在、L2准确、L3支持、L4充分、反证、裁判意见、人工处理。无证据时显示原因；不虚造高亮/bbox/页。
- 接通 GET /runs/{id}/evidence、/review、POST /verify、/decisions。Artifact 预览绑定 run_id+artifact_id+anchor_id（建议 run-scoped API；旧全局 API 仅无歧义授权时兼容或返回409），不按全局 file_id 搜第一个授权匹配；两个已授权 Run 同 file_id 也不得混淆。验证快照 hash、真实类型/解析状态及授权；MD/CSV/XLSX/PDF/DOCX 按实际格式/范围提供受限结构化预览，不把所有非文本当 CSV。大文件分页/截断/unsupported。
- 证据与 ClaimGroup/CheckResult/Decision 双向追溯，L3/4 引用真实 refs；人工接受/拒绝/修订/待核实需要理由、权限、expected_version、幂等，触发新 delivery version/旧审批失效，旧数据不覆盖。盲态不显示身份映射。
- SSE 自动重连 Last-Event-ID，切换 Run/路由或重复点击关闭旧 EventSource；限量列表，避免泄露/无限累积，logout/权限撤销后终止或有界验证，错误文本真实。R-T45。

## R16 Document 交付/导出（ADR-R03）
文件 delivery/{version,synthesis,validation,export}.py, web/app.py, app.js。
- Web 真实 Winner/Fusion 预览、execute、历史版本、人工改判后重生成、Word/Excel/PDF 导出及安全下载；交付只用已裁定支持主张及原始证据，未决限制可见。保留盲态默认合成，早揭盲按原门禁。历史版本 stale/superseded 明示，批准绑定版本及 hash；新命题必须复验。
- 保留共享 validate_delivery_id、数值版本排序、指定版本不替换、拒绝覆盖/公式注入/路径逃逸/比例上限。检查导出文档 hash 与实际冻结版本一致，不依赖未校验文件；严格版本类型，拒绝 bool/浮点。下载用授权 run+artifact ID+允许范围/content disposition，禁止任意本地绝对路径；不公开私有文件名或路径。
- 输出来源统一 MD/JSON；实际 Word/Excel/PDF 解析与渲染测试见07。无可靠渲染证据 render_status=unmeasured_poc/unsupported，不能写 verified。Document 允许执行但仍需权限/版本/幂等。Build 只能读计划和结果，实际 approve/apply 硬拒绝见R03。R-T46。

## R17 Agent/模板/历史
Agent：生效配置（resolve_config）、启用、能力探测、requested/configured/observed、限制、验证范围和真实历史表现；敏感凭据不显示，不改 Magpie/全局。模板：六专业 Pack 的真实可选版本/权限/计划，导入后实际 start_run 同 hash；不能只展示目录。
历史：授权 Run/Track 分离、质量/耗时/成本/失败/降级、画像/排行榜/趋势、样本覆盖和推荐限制。使用 R11 统一聚合；点击指标溯源，JSON 可调试但非全部 UI。真实无数据展示 empty/N/A，不能静态示例。保留任务中心及匿名评审，补与 R2/R3/R15 的数据和状态联动。R-T47。
