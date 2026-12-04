# 08 追加验收证明矩阵（S01–S28）

以下是验收要求，不是测试结果。原 R-T01–50 仍全部有效，追加 S01–28 用于防止形式化替代。同一 S 项可有多个真实测试。实际证据至少含生产入口、fixture hash、真实业务结果、失败反例、命令、exit code、代码 SHA、独立 reviewer。原测试已覆盖的可复用，必须证明等价；不要求机械新增28个测试函数。

| ID | 发现 / 原 R-T | 真实操作与不可替代断言 | 不接受的替代物 |
|---|---|---|---|
| S01 | F-R01 /24 | Standard runner→HTTP server；实际独立主张级支持/充分性/反证，错误证据不通过 | 确定性引用存在检查 |
| S02 | F-R01 /25 | Standard adapter 不可用/非法输出/小预算；无完整评审不能 freeze，无 rank | completed 布尔或角色名称 |
| S03 | F-R02 /17–18 | 独立 baseline 含业务事实/165差额/真实 refs；两候选同输入相同，捕获请求无候选/oracle | 四个 hash 相同 |
| S04 | F-R03 /19–21 | local server 捕获 OpenAI/Anthropic 实际协议、body usage/observed、请求到达前权威 intent | mock Envelope 或 header-only |
| S05 | F-R03 /22 | 真实 tool round 读取正确 anchor/range；非法 Shell/跨 run/越界拒绝，实际调用数 | 工具白名单字符串 |
| S06 | F-R03 /20/23 | 断线/超长/非法JSON/401/429/重定向/无权请求；durable result/unknown、无重发 | 普通 http-audit |
| S07 | F-R04 /28–29 | V1撤回X+合法新增Y→实际V2 snapshot→judge请求→最终报告无X有Y；无关新anchor拒绝 | correction hash 或新 refs 数 |
| S08 | F-R05 /15–16/26 | 实际 rubric、合法全维度；缺/越界/NaN/bool/通配/无关refs拒绝；少数正确保留 | 任意有限 accuracy |
| S09 | F-R05 /27–29 | 两独立挑战者、真实 Chief 具体争议、真实合成；未决限制，Rule veto不可覆盖 | adjudicated 事件存在 |
| S10 | F-R05a /23/30 | 两独立 OS 进程最后额度，仅一 reserve且实际 server 只接一次；重启读取正确 | 同一对象线程锁 |
| S11 | F-R05a /23/30 | 请求/worker/tool预留、未知/崩溃恢复、实际 usage/超限/剩余 wall | finalize 计数、原子 replace |
| S12 | F-R14 /03–11 | 独立 Web实例/CLI同版本真实 mutation，至多一次；幂等重放、无越权、旧 read不写 | 实例 mutex/HTTP409单测 |
| S13 | F-R15 /41–42/45 | scoped A/B/C 不同内容、全局指标/Oracle/预览/下载隔离，同ID正确、合法Document写授权 | 仅写403 |
| S14 | F-R16 /12–14 | 实际 Build winner→真实非空 binding/plan→Web写拒绝→CLI独立repo apply及验收 | 手工写 binding 或缺文件拒绝 |
| S15 | F-R08 /31–34 | 10真值2部分确认→pending；完整全漏→recall0；跨case/trial去重正确 | any verdict即算FN |
| S16 | F-R06 /34–37 | production/track不同实际数据，互斥分母、失败保留、两个 cohort 不同 | cohort 标签差异 |
| S17 | F-R07 /35–37 | 权威落盘事实→真实画像/趋势/排名；CLI/Web/export同口径；低样本/unknown正确 | helper 单测/未调用函数 |
| S18 | F-R09 /38 | 固定 full SHA、clean V1 独立root、原生CLI start/wait与标准化输出；条件缺失真实 | v3_wait 或 /bin/true |
| S19 | F-R09 /39–40 | 三臂实际冻结/交付，独立 oracle 评分/报告 TP FP FN 可复算；V3退化如实 | AWAITING_JUDGE 对比 |
| S20 | F-R10 /43 | Web Pack preview→hash确认→原子注册→实际任务使用，版本不可变 | GET目录或非空授权 |
| S21 | F-R10 /44 | 默认未就绪硬禁、非法路径/权限/hash/中断/重放，实际无可用半成品 | 加载开关/隐藏按钮 |
| S22 | F-R11 /45 | 点击问题→真实原件/定位/检查理由/反证→授权改判→新版本；跨格式与同名 | ul/claims-pane 字符串 |
| S23 | F-R12 /46 | Web Document execute→真实文件导出下载/解析、版本/改判、权限；Build写拒绝 | preview 200/DRAFT |
| S24 | R17 /47 | Agent实际生效配置、Pack建任务、历史实际画像和溯源，空/低样本诚实 | 配置目录/JSON dump |
| S25 | F-R13 /48 | 仓库内可复现浏览器脚本实际操作七页、SSE/权限/下载、自动清理 | 模板、路由、截图 |
| S26 | WP1–4 /24–47 | 统一合成审计任务，从执行到最终报告/评分/三臂/浏览器；独立复算5000及165 | 分散 unit 测试 |
| S27 | WP5 /49 | 真实HTTP/模型/Office/Windows/人工逐项执行或具体外部阻断；合成不冒充 | 仅列待办/真实企业文件前提 |
| S28 | R20 /50 | 最终SHA全量回归+独立产品验收、原50矩阵证据更新、一致台账/报告 | 历史review PASS或测试总数 |

S01–24 工程/合成业务必选；S25 浏览器工程必选，实际运行仅真实缺环境可阻断；S26 合成完整闭环必选，V1历史环境不可用只阻断真实旧臂，须有真实可执行契约及显式限制；S27 真机/真人/授权可外部阻断，工程必选；S28 必选。不得将 S25–26 整项以模型授权不足跳过。

## 每项证据样式（示意，不是结果）
```json
{"test_id":"S07","original":["R-T28","R-T29"],"finding":"F-R04","code_sha":null,"status":"NOT_RUN","command":null,"fixture_sha256":null,"red":{"expected":"judge and delivery consume revised content","observed":null,"exit_code":null},"green":{"observed":null,"exit_code":null},"producer_artifact":null,"consumer_evidence":null,"output_evidence":null,"reviewer":null,"blocker":null}
```
真实报告填写实际值。最终 reviewer 可从任意 S 项沿 artifact hash、请求/事件、业务输出定位；无法定位或只引 final-report 文本不得 PASS。
