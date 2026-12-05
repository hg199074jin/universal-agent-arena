# V9 / S22–S23 — 证据工作台与 READY 交付导出

状态：**实施完成，自动化全绿；独立复审待最终 SHA**。本文只记录可复现的业务事实，
不把“测试通过”等同于“业务已验收”。

## 1. 范围与业务结果

| 项 | 业务结果 |
| --- | --- |
| S22 证据工作台 | 左侧主张只来自冻结的 `ClaimSnapshot`；点击主张，中间返回该主张引用锚点在**本次 run 冻结副本**中的真实行/行上下文；右侧显示 L1–L4 检查、反证与版本化人工决定 |
| S22 人工改判 | 决定绑定 `snapshot_sha256` + `base_version` + `expected_version` + `idempotency_key`；同一 key 重试返回原记录，同 key 不同内容返回 `IDEMPOTENCY_CONFLICT` |
| S23 交付版本 | `preview` 不分配版本；`execute` 只有校验通过并写入产物哈希后才从 DRAFT 升为 **READY** |
| S23 导出 | Word/Excel/PDF/Markdown/JSON 全部从**已验证的 `v<N>.json` 产物**渲染；DRAFT、SUPERSEDED、哈希不符、缺记录一律拒绝 |
| S23 下载 | `GET /exports/<export_id>` 需 run 授权，读时校验导出文件 sha256；跨 run/未授权/路径逃逸均拒绝 |
| S23 版本选择 | `GET /deliveries` 返回版本清单（READY/SUPERSEDED/TAMPERED/DRAFT）；页面显示状态并允许显式选择整数版本；不静默替换 |

## 2. 旧行为（RED）

在改动前的代码上复现/阅读确认：

1. `_claims_payload` 回退 `workers/*/result.json` glob；没有快照的 run 也能“投影”出
   worker 原始主张 —— 违反 10 §4“不得回退 glob 原始 workers”。
2. 决定没有 `idempotency_key`；重试同一请求会被 run seq 的 CAS 挡成 409，而不是
   返回第一次的决定；同 key 不同内容也没有冲突概念。
3. 导出直接渲染调用方传入的 `delivery_doc`，不检查版本记录/状态/产物哈希；
   DRAFT 也能导出，内存里改一个字段即可让导出内容与验证产物不一致。
4. 三个导出器都不可用：docx 被 pandoc 判定 `DocxError`；xlsx 缺 Content_Types，
   openpyxl 打不开；PDF 是 HTML 打印 PoC（`read_text()` 才能读）。
5. 没有下载端点：导出记录只有文件名与 sha，浏览器无法在授权下取回字节并复核。
6. Web 交付页只有“加载裁决/预览”，`claims_preview` 只是 decisions 文件的摘要，
   不是真实交付正文；task 页 `claims_preview` 亦同。

## 3. 实装

### 3.1 ClaimSnapshot 是唯一主张来源（S22）

`scripts/arena/web/app.py::_claims_payload`：

- 只调用 `latest_snapshot(run_dir)`；快照哈希由 `load_snapshot` 重算，损坏 →
  `409 CLAIM_SNAPSHOT_INVALID`。
- 无快照 → `legacy_unverified: true`、`claims: []`、明确 reason；绝不读 workers。
- 每条主张附带：解析后的锚点视图（file_id/relative_path/locator/excerpt/content_hash）、
  rejected/unresolved refs、反证 anchors、L1–L4 检查（`check_existence`、
  `check_accuracy`、`check_support`、`check_sufficiency`）和决定历史。
- 预览按 run 作用域解析：同一 anchor_id 在不同 run 返回各自冻结副本的内容
  （跨 run 同名锚点测试覆盖）。

### 3.2 版本化决定（S22）

`scripts/arena/delivery/version.py::create_decision`：

- `expected_snapshot_sha256` 不匹配 → `SNAPSHOT_SUPERSEDED`。
- `base_version` 落后 → `BASE_SUPERSEDED`；超前 → `VERSION_CONFLICT`。
- `idempotency_key`：先查找已有记录；同内容返回原决定，不同内容
  `IDEMPOTENCY_CONFLICT`。Web 路由在 key 命中时跳过 run seq 的 CAS，重试不再 409。
- 决定写入 `snapshot_sha256`，合成阶段拒绝把针对旧快照的 accept 转移到新文本。

### 3.3 READY 交付（S23）

`scripts/arena/delivery/synthesis.py`：

- `assemble_delivery`：只组装，不分配版本（preview/plan）。
- `build_delivery`：分配版本 → 写 `v<N>.json`/`v<N>.md` → 计算
  `delivery_json_sha256`（排除自身字段）→ `mark_delivery_ready` 记录
  `json_file_sha256`/`md_file_sha256` + validation → `state=READY` → 发
  `DELIVERY_VALIDATED`。
- `create_delivery_version` 对同 delivery 的旧版本写 `-superseded.json` 标记；
  旧产物保留不覆盖。

### 3.4 导出只读已验证产物（S23）

`scripts/arena/delivery/export.py::export_delivery`：

- 目标名与版本记录分离：JSON 导出用 `<id>-v<N>.export.json`，避免覆盖
  `<id>-v<N>.json` 版本记录。
- 依次校验：版本记录存在 → 未被 supersede → `state == READY` → `v<N>.json` 与
  `v<N>.md` 的 sha256 与记录一致 → 解析 JSON 并确认 delivery_id/version 匹配 →
  **用解析后的已验证文档渲染**（调用方 dict 不参与渲染）。
- 路径逃逸、公式注入（`=`/`+`/`-`/`@` 开头单元格）、控制字符、覆盖已存在文件、
  导出体积 > 3× 源证据均拒绝；比例检查在写文件之前。
- Word：显式 `w:` 命名空间 + `sectPr` + rels + 合法 Content_Types，pandoc 可解析。
- Excel：合法 Content_Types（`Default` 带 ContentType + worksheet override），
  openpyxl 可读，表头/值与 Word/PDF 同源。
- PDF：真实文本 PDF，Type0 `STSong-Light` + `UniGB-UCS2-H` + ToUnicode CMap；
  `pdftotext` 按源顺序提取中文/金额。字体不内嵌，属已知限制，记录在
  `coverage_limitations`，不声称视觉保真。

### 3.5 下载与清单（S23）

- `GET /api/v1/runs/<run>/exports/<export_id>`：run 授权 → 记录存在 → 产物在
  `deliveries/` 内 → 读时 sha256 校验 → `Content-Disposition: attachment`。
- `GET /api/v1/runs/<run>/deliveries`：只读清单；对每个版本重新校验两个产物哈希，
  不符显示 `TAMPERED` 且 `exportable: false`；supersede 标记优先于记录状态。
- CLI `arena deliver --mode plan/preview` 改为真实 `assemble_delivery` 输出
  `body_claims`/validation/markdown；`--mode execute` 输出真实 `state` 与
  `artifact_hashes`，`preview_ref` 指向实际 `v<N>.json`。

## 4. 业务输出证据（浏览器实跑）

隔离 root + 一次性交换码 + 真实 HTTP；run 由真实 ingest → 锚点 → `snapshot_v1`
→ 冻结候选构造，人工接受 `A:F001`。浏览操作与结果：

1. 证据页加载 `run-browser`：`snapshot v1 · 41450a48c9a4f3e5… · 1 条主张 · 已决定 1`。
2. 点击主张：`ledger.csv · csv · row_hash 3b32ac02…`，预览显示
   `header: id,date,...`、`> r1: P001,2025-01-10,C01,INV001,5000.00,paid`、
   `r2: P002,...`；L1–L4 全部 verified，L3 `support: supported`，L4
   `sufficiency: sufficient`。
3. 页面提交 `amend`：决定历史出现
   `v2 amend — 浏览器复核后修订理由：P001/P002 两行均已定位`。
4. 交付页加载：预览 `正文主张 1 条；未解决 0 条`、`校验：通过`，正文
   `A:F001 · P001/P002 重复支付 5000.00 元。 · 5000.00`。
5. 生成交付：`交付 run-browser v1 · READY`，artifact sha `eddd7f5a55d0…` /
   `4fcfd96645d5…`；再次生成得到 v2，清单显示 `v1 · SUPERSEDED`、`v2 · READY`。
6. 导出 Word v1 并点击下载：文件 `run-browser-v1.docx`，
   sha256 `f0d61d950e0c365aa8b929863a85037cf18bc876ed45668cf647bdc82f1f09ce`，
   与页面记录一致。`pandoc -f docx -t plain` 输出：

   ```
   run-browser (v1)
   A:F001 | included | P001/P002 重复支付 5000.00 元。 | 5000.00
   证据: Ad14822e54cc64e11 (... "row_id": "r1") 「P001,2025-01-10,C01,INV001,5000.00,paid」;
         Adce3a1fadbe05f7d (... "row_id": "r2") 「P002,2025-01-20,C01,INV001,5000.00,paid」
   限制/建议: none; 复核理由: 操作员核对 P001/P002 后接受
   ```

7. 选择 `v1 · SUPERSEDED` 导出 Markdown：页面显示
   `EXPORT_REFUSED: export refused: delivery version is superseded`。
8. 导出 PDF v2 并下载：sha256
   `5bb8e47bc803cc4ed6d254a7c4bca8483b00a1e477d54e2b07c4db9446d30abc`，与记录一致；
   `pdftotext -layout` 输出 `run-browser (v2)`、`A:F001 | included`、
   `金额: 5000.00` 及两行 P001/P002 证据；`pdfinfo` 显示 1 页 A4、未加密。

截图：[v9-evidence-page.png](v9-evidence-page.png)、
[v9-delivery-page.png](v9-delivery-page.png)。

## 5. 自动化验收

- `tests/security/test_web_v9_evidence.py`（6）：快照 claims/真实金额/锚点、
  P001/P002 预览与上下文、L1–L4 原因、决定版本化/幂等/事件、PDF/XLSX 不支持如实、
  跨 run 同名锚点不串内容。
- `tests/security/test_web_v9_delivery.py`（6）：preview 不分配版本 → execute READY v1
  且哈希与磁盘一致；Word/Excel/PDF 下载字节 sha 一致，分别用 pandoc、openpyxl、
  pdftotext 解析出 P001/P002/5000.00；第二版 supersede 第一版且旧版导出 422；
  DRAFT 不可导出；下载/清单未授权 403、篡改导出 409、版本产物篡改显示 TAMPERED；
  伪造 `../../escape.bin` 导出记录 404。
- `tests/unit/delivery/test_export.py`（14）：READY/DRAFT/superseded/tampered/调用方
  篡改 dict、Markdown/JSON 复制字节、回读 docx/xlsx/PDF 文本层、公式注入/比例/
  路径/覆盖。
- 全量：**979 tests / 0 fail / 1 skip（277s）**；skip 仍为 Windows ACL 用例。

## 6. Falsifiability（逐项关闭 → 对应测试失败 → 恢复）

```
A 去掉 READY 状态判断
FAIL test_a_draft_version_is_refused                    ExportError not raised
B 去掉产物 sha256 校验
FAIL test_a_tampered_artifact_is_refused                ExportError not raised
C 用调用方 dict 渲染 Excel 而非已验证产物
FAIL test_export_renders_the_verified_artifact...       'c1' not found in sheet
D 清单不再把哈希不符标为 TAMPERED
FAIL test_download_is_authorized_and_hash_checked       'READY' != 'TAMPERED'
E 路由不再先查 idempotency_key
FAIL test_a_decision_is_versioned_idempotent...         409 VERSION_CONFLICT != 201
F 去掉 superseded 标记检查
FAIL test_a_second_version_supersedes...                status 201 not in {409,422}
G 无快照时回退一条 worker 原始主张
FAIL test_a_run_without_a_snapshot_projects_no_worker_claims
```

## 7. 如实边界

- PDF 只保证**文本层**可提取与源顺序；不内嵌字体、不做版式/分页保真，不声称与
  Word/Excel 视觉一致。
- Word/Excel 是结构化最小文档（表格 + 文本），不是企业模板排版。
- 导出记录/产物放本机 run 目录；没有对象存储、保留期或远程分发。
- `GET /deliveries` 全量扫描单 run 的 `deliveries/`；未做大目录分页。
- Windows 文件锁/权限未验证（沿用 POSIX 现状，BLOCKED_EXTERNAL）。
- 浏览器实跑使用合成 run/候选（隔离 root），不是企业真实资料；真实模型/真实企业
  资料验收仍需操作员授权环境。
