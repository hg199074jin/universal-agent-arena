# 04 首发、使用、回滚和最终交付

## 1. 产品与授权解释
用户要求两轮收口上线，并授予项目实施所需权限。技术负责人选择 Mac-first 可信本地 stable v3.0.0；保留原核心功能和架构、安全边界，不新增 SaaS/收费/多租户/Tier2。Windows 真机可访问时在同 SHA 并行验证，若没有则明确 unverified/not certified，不声称全平台支持。真实行业质量须独立人工黄金集，合成链不能作真实准确率宣传。Word/Excel/PDF 生成可用真实内容，Mac实际渲染，未经 MS Office/WPS 验证的版式不作保证；扫描PDF不承诺 OCR。 
用户允许必要 GitHub/项目操作；但不会自动开放 Web 外网、外传企业资料、购买额外费用、修改全局 Magpie 配置。现有本地订阅和已授权模型额度用于有限合成验收。不要把用户 broad permission 当成任意金钱或隐私权限。 
 
## 2. Mac 必验操作手册（本机执行，不用真实企业资料）
- 安全同步分支、确认本地改动、独立 checkout/worktree，记录 HEAD/Python/Git/Node/平台；依赖安装只在该项目 venv/浏览器局部目录，锁定依赖版本。记录真实 CLI 可用性，不写死模型 ID。检查现有 config 路径优先级；若本机已有 ZCode/Magpie 可用配置，用实际 provider/endpoint_env/api_key_env 名称，凭据不打印/不入库，不自行扫描/导出 token。能力/模型 preflight check-only，不变更全局设置。生成项目私有 agents.local.json 或 ARENA_CONFIG 指向配置（gitignored）；明确实际已授权 route 与可用额度，先 local protocol 再真模型。不存在明确可用现有配置、配额或凭据→实机 G11 blocked，不能 stable。禁止使用新付费 API；每真实 probe 一次，不自动重发 unknown。
- 真实 Document Standard：合成普通合同/付款+XLSX/PDF/DOCX 小文件，启动 Review，完成实际独立 HTTP 评审、freeze/reveal/交付；通过真实证据定位核对，输出可读报告。真实四Agent Deep：strategy debate / review-depth Deep，真实4 CLI同 frozen input，按计划≤11逻辑+1预留，实际挑战/修正/裁判和交付；真实模型可能未找到全部问题，不将智能差异当程序缺陷，但必须诚实报告不支持/未决、无虚假 accepted/无越权，必需角色失败则 G11 未通过。合成 oracle 可作为独立回算，真实模型质量不作外推。
- 真实 Build：独立临时 git repo，源冻结一个提交；明确 spec 要求改现有文本、增加一文件、删除一文件及实际测试；以现有允许的 CLI 执行、独立验证、冻结/揭盲、preview、批准**仅该临时仓库**的确切 plan、apply、verify；原仓库/主工作树不被触及；审阅不通过不得 apply。真实策略入口优先按已冻结设计，若需单次省额度用 Standard Race/Direct 仍需 G08 synthetic 全组合。真实 probe 合计上限以 G08 frozen plan/现有额度为准，不无限重试；测试失败定位软件修复后 Round2 一次复验，保持权限边界。
- Skill：真实 ZCode 自然语言发起“启动赛马，分析该合成文件夹，深度评审，生成报告”，验证 --strategy debate 与实际计划、结果一致，不手工代替 Skill。Web：真实浏览器七页 task/review/evidence/delivery/agents/packs/history，创建、已有授权 run、查看来源、改判、Word/Excel/PDF下载独立解析、权限负例、空状态、窄屏键盘/错误；不录屏真实凭据。既有 Playwright 测试工程需仓库可复现，命令按实际 README。
- clean install/upgrade/rollback：新 temp HOME，项目隔离依赖，安装 Skill 指向新 checkout；旧版本 run只读、备份/恢复同评价，启动退出/kill clean、重新打开、旧版本不能误写新 schema。回滚是切换代码+恢复先前兼容数据副本，不删除新事件、不自动 reset 用户 repo。Windows 可用时按同一 SHA 真实 Document/Build/锁/ACL/.cmd/Unicode/进程树/浏览器/备份/安装回滚，未认证不发布 Windows stable 声明。
 
## 3. 发布动作（仅在 G01–12 全部必验 PASS、独立终审 0 P0/P1 后）
1. 核对最终代码 SHA、full suite、实际 Mac probes、gate matrix、scope/已知限制、file-review 全覆盖。运行 git diff --check、compileall、实际测试命令，确认 sanitized 证据/无密钥/无企业资料/无实际私有路径。README/usage/API/Skill/示例配置/版本号一致（确认 scripts/arena/version.py 和实际发布版本，修改运行版本文件则计入最终 SHA）。更新 RELEASE_NOTES.md/安装及故障处理。原 Gate R/F 中真实 Windows/人工/Office 条件不得改成 FULL PASS；标 Mac release eligible 与 overall matrix 独立。
2. 在开发分支先制作 RC（git tag v3.0.0-rc.1 或 rc.2 可选，使用唯一不覆盖已有 tag；只推明确 sanitized 代码和证据）。若 Round2 NO_GO，不合并 main、不打 stable tag、不发布 stable，记录实际未满足门禁；可保留 RC 供测试。不要为了目标日期降低标准。
3. 若 GO，且 main 未变化/无冲突，按用户上线授权允许非 force 合并已核验 SHA 到 main，优先 fast-forward 或经正常 PR 合并（保护规则存在则遵守，不绕过）。若合并结果引入运行差异，复验合并后的真实代码；main 有新提交先对齐并补验，不能覆盖用户提交。创建唯一 v3.0.0 stable tag 指向已验收提交，推送正常 refs；制作 GitHub Release（权限允许时）含版本、SHA、安装方法、Mac 支持状态、Windows 未认证状态、真实模型配置说明、证据、已知限制、回滚方法及源归档 SHA256（若实际生成）。不能创建 release/权限不足时如实报告，不宣称已上线。仅版本 tag 不代表安装验证。禁止将本地 run/private config/环境日志纳入 release 包。
4. 安装入口：README 指明 stable tag 的 checkout、Python/Node/optional parser 依赖安装（项目级）、配置示例、doctor/preflight、Skill 指向项目、首次合成任务、Web loopback、Backup/Restore、CLI命令。提供真实命令/实际可执行路径（以现有 CLI --help 为准），不凭空发明子命令。新开机可从清洁环境复制安装指令跑通；普通用户不必手工调用十几个内部函数。
 
## 4. 回报给用户的唯一最终摘要
- Release verdict GO/NO_GO；代码 SHA、main SHA、tag/Release URL（实际存在才给），真实发布状态。
- RC01–11、G01–12 通过/失败、独立 reviewer 的真实记录；全量测试 ran/fail/skip（原因），不是只报数量。
- Mac真实 Document/Deep/Build/Skill/Web 操作的 run hash、实际输出，模型与实际费用 known/unknown；Windows/人工质量/专有Office 的单独状态及限制。
- 安装、正常使用的3个最小例子（Document/Deep赛马/Build）；备份与回滚命令。未解决的 P2 backlog，不能隐藏。第二轮未过时报告 NO_GO+明确最小剩余阻断，停止自行开启第三轮。 
