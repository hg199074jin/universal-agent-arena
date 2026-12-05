# V10 / S24–S25 — Agent 生效配置、七页实际联动与仓库内浏览器验收

状态：**实施完成；Python 全量 983 tests / 0 fail / 1 skip；浏览器工程实际退出 0。**
独立终审仍待 V11 在最终 SHA 进行。

## 1. 范围与业务结果

| 项 | 业务结果 |
| --- | --- |
| S24 Agent | Agent 页显示 `requested / configured / observed` 三个独立事实；observed 只来自真实 attempt 的 CLI envelope；无运行证据时为 `configured_only`，不宣称已验证；不显示命令、凭据、私有路径 |
| S24 Pack → 任务 | 浏览器真实上传 pack → 预览 manifest/hash/权限 → 确认 → “创建任务” → 任务页选中 `browser-pack@1.0.0`；持久化 plan 与 manifest、工作区 `pack/RUBRIC.md` 三处 pack hash 与预览一致 |
| S24 History | 真实 run 经 `doctor --rebuild-index` 进入历史；production/track 两个 cohort 的 TP/FP/FN、分母、覆盖、画像与来源分列；点击“样本”展开 `hist-*` 溯源；低样本/缺维度如实显示未排名原因 |
| S25 浏览器工程 | 仓库内 `tests/browser/`：固定 Playwright 版本、fixture 生成器、server helper、真实七页流程、失败自动清理；实际命令写入 README，记录 exit 0 与截图 |
| S25 负例 | 未授权 run 读取拒绝；第二个实例的 cookie 不能读本 run；logout 后页面显示会话失效；375px 中文无横向溢出；SPA 路由切换关闭旧 SSE；刷新保留决定；旧版本导出拒绝 |

## 2. 旧行为（RED）

1. Agent 页只有一张“队员 / 启用 / 模型 / 限制”薄表：没有 `requested/configured/observed`，
   没有生效配置来源，也没有真实验证状态；模型值来自配置却被显示得像已观测。
2. 没有 `tests/browser/`；此前只有 MCP 手工截图/模板可达证据，不能重复执行，也没有
   真实下载解析、失败清理或七页联动。
3. 历史页依赖手动 `doctor --rebuild-index`，Web 创建的新 run 不会自动出现在列表；
   浏览器验收从未实际证明 pack → task → history 的同一 run 链路。
4. 历史指标页的 catch 分支引用了一个当前 DOM 中不存在的 `#metrics-panel`
   （异步失败时会抛 `Cannot set properties of null`，浏览器记 page error）。
5. 无 SPA 路由切换的 SSE 关闭证明；无 375px 溢出/键盘/跨实例/登出负例。

## 3. 实装

### 3.1 Agent 生效视图（S24）

`scripts/arena/web/app.py::_agents_impl`：

- `resolve_config(None, root=...)` 读取**生效**配置（explicit > env > repo-local > default），
  返回 `config_source`；读取失败返回 `config_error` 与安全默认值，不假装成功。
- 每个 Agent 分别投影：
  - `requested`：AgentConfig 的 model/effort 与 source；
  - `configured`：`model_expectations`、preflight 与 source；
  - `observed`：优先取 run manifest 中 **worker 的 attempt 级** `model_evidence`
    （run 开始时 manifest 快照里的 `observed` 仍是 `not_yet_observed`），没有 worker
    证据才回退 manifest 副本。
- `verification.status`：`observed` / `configured_only` / `unobserved`；只有真实
  envelope 暴露 model 才为 observed。
- 只返回 boolean/模型名/来源类别；命令路径、配置文件路径、凭据从不进入 payload。
- 前端 `renderAgents` 8 列展示，并在页首给出 source 与失败提示；无运行证据显示
  `仅配置，未观测` 与 `cli_envelope_not_exposed` 原因。

### 3.2 仓库内浏览器工程（S25）

`tests/browser/`：

- `package.json` / `package-lock.json`：Pin `playwright 1.65.1`；`npm ci` 可复现。
- `fixture.py`：
  - `prepare`：隔离 root、合成 ledger/contract/payment/approval、有效
    `config/agents.local.json`、input/config handles、合法 `pack.yaml` JSON 文件、
    合成 golden cases + mappings + evaluations、历史 run。
  - `serve`：真实 `create_server`，随机 loopback 端口、一次性会话 cookie；显式授权
    合成历史 run（scope 过滤仍生效）。
  - `finalize`：等待真实 worker/packet → 合法 CLI `arena freeze` → `snapshot_v1`
    → `doctor --rebuild-index`。
  - `cleanup`：先 chmod 只读 workspace 再删除，失败路径也清理。
- `run_workbench.mjs`：真实 Chromium；每一步断言实际 HTTP/文件内容/事件，而不是
  DOM 存在：
  - Pack 预览 3 文件、hash；确认后行显示 `已校验`；创建任务后 pack select 值正确。
  - task plan 预览产生真实 `plan_hash`；run manifest、`plans/<hash>.json`、
    工作区 `pack/RUBRIC.md` 的 pack hash 与预览一致。
  - fake worker 从 `input/ledger.csv` 派生真实 anchor ID，生成 `A:F-1`；freeze 后
    snapshot 哈希固定。
  - 证据页点击 → P001/P002 行上下文与 5000.00 → L1–L4 → 页面 accept → 刷新后
    `v1 accept` 仍在。
  - 交付 v1 READY → v2 READY、v1 SUPERSEDED → 选择 v2 导出 Word/PDF → 浏览器
    下载 → 字节 sha256 与导出记录一致 → pandoc/pdftotext 解析出 P001/P002/5000.00；
    选择 v1 导出得到 `EXPORT_REFUSED ... superseded`。
  - Agent 页 observed 原因/请求模型；History 两 cohort 数字与样本展开。
  - 375px、未授权、跨实例、logout、SPA 路由关闭 SSE、刷新。
- 失败时 `finally` 关闭 browser/server 并清理 root；`ARENA_BROWSER_KEEP=1` 可保留现场。

### 3.3 其他修复

- `renderHistory` 的错误分支改为 optional 查找，消除 null page error。
- 浏览器二进制是外部前置条件：脚本优先 `ARENA_CHROMIUM_EXECUTABLE`，否则探测本机
  `chromium_headless_shell-*`；README 记录本机实际版本与安装命令，不把“已安装浏览器”
  写成仓库内保证。

## 4. 实际运行证据

命令（最终代码）：

```sh
cd tests/browser
npm ci --offline
node run_workbench.mjs
echo $?   # 0
```

最终一次运行（`docs/validation/phase-r-followup/browser-v10/run.log`）：

- preview pack hash `eb8f1cc7209c92da52924e10322a2a0ece1fd22bf9d2817ec598dfd264924fcc`
- run `20261205-084108-f994b663`，worker `AWAITING_JUDGE`，manifest/plan/workspace
  pack hash 同值
- snapshot `ac0297f3077a40b442eb6d1bb7076b855dbdc86a5d359175607fa1ecfd009b78`，
  claim `A:F-1`
- Word 下载 sha256 `af61e9132d5adc4383a718f0ff4d87554f90dca1638c99e8d1256b4bbde2f7a0`
- PDF 下载 sha256 `8693c5502570ad7f96bdb7c43584cc625b754ff57bd01cce88a74301e9b99506`
- History：production `TP 1 / FP 0 / FN 2`，track `TP 2 / FP 0 / FN 1`，Run 分母分列
- 375px `overflow: false`；logout 204；最终 `PASS`，exit 0

截图：`browser-v10/01-task.png` … `08-evidence-narrow.png`（七页 + 窄屏）。
Python 全量：**983 tests / 0 fail / 1 skip（278s）**；skip 仍为 Windows ACL 用例。

## 5. Falsifiability

```
H Agent 状态永远写 observed
FAIL test_no_run_evidence_never_claims_verified        observed != configured_only
I 不读 worker attempt 级 model_evidence
FAIL test_attempt_evidence_wins_over_the_run_start_snapshot
                                                       not_yet_observed != cli_envelope_not_exposed
J 路由切换不关闭/不广播旧 SSE
FAIL 浏览器 old SSE stream was not closed on route switch (null)
```

## 6. 如实边界

- 全部数据为合成；fake worker 只证明软件链（workspace → result → snapshot →
  evidence → delivery → export），不证明真实模型能力。
- History 的 golden/mappings 明确 `synthetic: true`；数字证明聚合/页面路径，不是模型质量。
- Word/Excel 是最小有效包，PDF 是文本层 PDF，不做视觉/版式保真声明；真实 Office
  应用渲染仍属 S27 范围。
- 浏览器二进制未 vendored；README 给出实际版本与覆盖方式，离线无法安装时属环境前置
  条件（不因此把工程测试标记通过）。
- 跨实例测试使用同机第二个隔离 root 的一次性会话；未做真实多租户部署。
- `doctor --rebuild-index` 仍是显式操作；浏览器 fixture 按操作员会执行的方式调用，
  未改成 Web 自动重建（保留原门禁/索引语义）。
