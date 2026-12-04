# 07 R5 可复现实测与外部阻断分类

## R18 七页浏览器
历史 Phase A DOM smoke 有截图，临时 launchctl/Playwright 脚本未入库；新增四页协议 smoke 不等于 DOM。新增 tests/browser/README.md、隔离依赖版本/lock、fixtures、start_test_server、七页交互测试、清理脚本。选 Python 或 Node Playwright 之一，按本机现有工具/许可，避免全局安装。可选测试 runner 不影响 stdlib CLI 默认安装。实际命令在实现后确认，例如 `python -m unittest discover -s tests/browser -v` 或 `npm run test:browser`，未实现前不得宣称可执行。
启动临时 root、合成输入、fake CLI/judge、随机 loopback port、真实一次性交换、独立浏览器 profile；等待实际 ready、自动关闭浏览器/service/worker，失败也清理，防止端口/进程遗留。真实 DOM 断言：
- 任务：选择 pack、计划 hash、创建、状态/错误；
- 评审：CLI 授权 Run、候选比较、裁判与揭盲门禁；
- 证据：点击主张→正确文档锚点→反证/核验→人工改判；
- 交付：preview→execute→版本→export→下载并核对文件；Build 写接口拒绝；
- Agent：生效配置、unknown 能力；
- Pack：预览/确认/导入/实际任务使用，非法拒绝；
- 历史：真实指标与溯源、empty/unknown。
覆盖会话/CSRF/Origin、SSE 断线恢复与路由切换 cleanup、中文、375px 窄屏、键盘、加载/错误/大文件。禁止仅断言一行、HTTP200 或 HTML 字符串。截图与 DOM/网络记录脱敏，真实进程/测试命令及 commit 绑定。缺浏览器时脚本/依赖/启动/清理工程仍必须完成，实际运行可 BLOCKED；无需改源码的补验收命令。R-T48。

## R19 真实模型
先检查用户此前 Round-4 指令的实际授权及本机已配置 Magpie/CLI/模型订阅；用户发本 Goal 仅允许既有已授权额度内测试，不授权额外费用或新数据外传。无法确认授权才阻断相应调用。分离：
1. BA-T06 真实 HTTP adapter（模型/usage/只读工具）；BA-T12 Document Review 与 Build Winner 真机；
2. BB-T15 Document Deep 与 Build Deep，各实际完成完整必要评审、证据/冻结/交付；真实 CLI fixture 与真实模型不能混写；
3. C 六策略/pack 核心真实或合成验证按冻结要求；
4. D/F12 三臂真实对照，预先冻结 oracle/规则/预算；人工未批准则保持待核对；
5. 实际货币费用未知，不因 provider 只给 token 就阻断功能试验，也不要求 cost_status=actual 强填。
记录命令、输入/配置 hash、实际 observed model/usage、授权范围、调用/耗时、结果与人工待核对表。无授权不发送；网络不可用不重试未知；真实费用未知显示 unknown。真实 API 接线与测试 server 必须在内部完成。测试材料默认合成，不发送真实企业文件。

## Office/PDF
复用现有 export，使用同一合成中文报告（标题、长段落、金额、跨页长表、多工作表、公式注入负例），核对 MD/JSON/Word/Excel/PDF 数据一致、指定版本、可打开、中文字体、分页、文本提取/页面渲染。文件存在不等于实测；render_status 按实际测量。优先已有本地工具；新依赖项目隔离、版本/许可证/实际命令锁定，缺授权/环境记录。Mac 可用则完成，不笼统外部；Windows 在真机验证。R-T49。

## 阻断分类与补验收
| 项 | 内部先完成 | 实际外部项 |
|---|---|---|
| Windows V3 | 跨平台代码/fixture/真实命令，不能仅 Document | 同一最终 SHA 真机 Document/Build/Web、锁、ACL、进程树、恢复、install/rollback |
| 真实模型/费用 | 接线、协议测试、预算、usage、可运行合成任务 | 实际授权/供应商/额度，真实货币费用可能永久 unknown |
| 人工核对 | 待核对表/证据/确认流程、合成 oracle E2E | 用户或专业人士实际核对，禁止 AI 自证 |
| V1 对照 | 三臂 adapter/harness/条件 skip、基准 SHA | 实际旧环境/授权不可用才 BLOCKED |
| DOM | 七页脚本/依赖/启动清理 | 实际浏览器环境不可用 |
| 质量映射 | 持久映射/评分/真实聚合及合成 E2E | 真实业务真值与独立人工评测 |
| Office | 可复现导出与渲染检查 | 真实渲染工具/授权不足 |
| Tier2 / 实验代码 Fusion | 明确可选未实现，高风险任务 fail-closed | NOT_IMPLEMENTED_OPTIONAL，不是必选阻断 |

Windows 补验：在真实 Windows 11 clone/checkout 最终 SHA，`$env:PYTHONPATH="scripts"; python -m unittest discover -s tests -t . -v`，另按最终实现的 CLI/browser/Office harness 文档实际执行；V1 main 历史实机不能冒充 V3。F 报告不能只写一条 Document 命令。每项给实际可复制命令、前提、预期、证据目录、操作者和状态。
