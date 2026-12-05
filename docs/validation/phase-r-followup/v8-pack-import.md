# V8 · Pack 受控导入（S20–S21）运行与证据

本切片把原来的"POST /packs 直接写盘"改成**强制两阶段**：preview（只读校验 +
一次性 token）→ confirm（消费 token、原子发布、注册事件）。Web 页面完成真实
文件选择 → 预览 → 确认 → 目录刷新 → 选择 Pack 创建任务；任务的 plan 与 run
manifest 引用**同一个 pack_hash**，Worker 工作区收到同一份 pack 文件。

## 1. API 契约（`POST /api/v1/packs`）

| mode | 必需字段 | 行为 |
|---|---|---|
| `preview` | `pack_bytes_base64`, `source_ref`, `authorization_ref`（+可选 `pack_id`/`version`） | 全程内存校验，不写 pack；返回 `manifest[]`（path/bytes/sha256）、`pack_hash`、`permissions`、`warnings`、`confirm_token`、`expires_at_epoch`（TTL 300s） |
| `confirm` | `confirm_token`, `pack_bytes_base64`, `idempotency_key` | 校验 token 绑定（instance/session/payload hash/TTL/一次性）→ 原子发布 → 写 `PACK_IMPORTED` 事件；返回 `pack_hash`、相对路径、`verified: true` |
| 其他/缺失 | — | `403 PACK_IMPORT_DISABLED`（不靠页面隐藏） |

错误：`422 PACK_IMPORT_REFUSED`（含具体原因）、`403 RUN_READONLY`（只读 scoped
session）、`500 PACK_REGISTRY_CORRUPT`（注册流损坏，不静默降级）。

token 只以 `sha256(token)` 落盘（`<root>/packs/.import-tokens/*.json`，0600），
确认时原子 rename 为 `.used`（重放拒绝）；失败后 token 保持已消费（fail-closed）。

## 2. 校验与硬上限

- 载荷 ≤ 512 KiB、≤ 64 文件、单文件 ≤ 256 KiB；路径 ≤ 200 字符、≤ 6 层。
- 路径：NFC、禁止控制字符/NUL、反斜杠、绝对路径、盘符/ADS（`:`）、空段/`.`/`..`、
  段尾空格或点、Windows 设备名（CON/PRN/AUX/NUL/COM1-9/LPT1-9）、大小写冲突。
- JSON 重复键直接拒绝（`object_pairs_hook`），不是 last-wins。
- 扩展名白名单：`.md/.txt/.json/.yaml/.yml/.csv/.tsv`；`oracle/`、`golden-cases/`
  目录拒绝进入外部 Pack（不泄露私有 oracle）。
- schema 白名单字段；unknown field/permission/limit 键、超硬上限的 limits 全部拒绝。
- 外部 Pack **不得请求 network/shell**——`authorization_ref` 只是审计引用，
  不是授权（旧实现把它当授权，测试已改写）。
- preview 返回 warnings：缺 task-template/worker-instructions、fixtures 会进入
  Worker 工作区、无权限请求。

## 3. 原子发布与注册

同文件系统下 `packs/.staging-<uuid>/` 写入（每文件 `O_EXCL` + fsync + 目录 fsync）
→ 重新计算 hash 与确认值比对 → companion lock 下 `os.replace` 发布 → 追加
`PACK_IMPORTED` 事件（含 manifest/permissions/confirm idempotency key）。任一步
失败：删除 staging/回滚已发布目录（含空的 pack_id 目录），不留半成品、不写事件。
重复 id/version（含大小写变体）拒绝；旧版本永不覆盖。

读回：`GET /packs` 对 runtime pack 重算 hash 并与注册事件比对，返回
`registration`（registered/unregistered/builtin）与 `verified`；不匹配时
`verified: false` + `issue`，页面禁用"创建任务"。`resolve_pack` 对已注册 pack
同样校验 hash，内容被改后 `PACK_NOT_FOUND`（"changed on disk"）。

## 4. 任务实际使用同一 hash

- `build_execution_plan(..., pack_hash=...)` 进入 canonical hash；CLI `plan`、
  CLI `start --plan-hash`、Web `/plans`、Web `/runs` 复用 plan 全部传入。
- `start_run` 只解析一次 pack，把 `resolved pack_hash` 同时用于 plan 与
  manifest/工作区注入，避免 plan 与 Worker 输入各说各话。
- 集成测试断言：`manifest.pack.pack_hash == preview.pack_hash ==
  manifest.execution_plan.pack_hash`，Worker 工作区有 `pack/RUBRIC.md` 与
  `task-template.md`，且**没有** `pack.yaml`（worker 视图不含 oracle/元数据）。

## 5. Web 实跑（2026-12-05，本机浏览器）

隔离 root 启动 `create_server`，一次性交换码登录，真实 DOM 操作：

1. `#/packs` 选择本地 JSON（`DataTransfer` 注入 `File`，等价用户选文件）→ 预览：
   `预览通过：3 个文件，214 字节`，manifest 三行、权限"无"、warnings 一条。
2. 确认导入：`已导入 p-browser@1.0.0，pack_hash 7c1f25a5…`；目录刷新后该行
   `source=runtime`、`校验=已校验`、`操作=创建任务`（截图
   `v8-pack-page.png`）。
3. 点"创建任务"→ `#/task`，`pack-select` 实际值为 `p-browser@1.0.0`
   （其余 6 个内建 Pack 也在列）。

同一流程的 HTTP 级集成测试还会真正启动 race run（fake worker），验证 hash 绑定
与工作区注入；浏览器验证的是真实 JS/DOM 路径，不是字符串断言。

## 6. 复现命令

```sh
PYTHONPATH=scripts python3 -m unittest tests.unit.taskpacks.test_loader -v
PYTHONPATH=scripts python3 -m unittest tests.security.test_web_c_contracts -v
PYTHONPATH=scripts python3 -m unittest tests.integration.test_v8_pack_flow -v
```

## 7. Falsifiability（逐项关闭 → 对应测试失败 → 恢复）

```
# A 去掉 confirm 的 payload hash 绑定
FAIL test_a_tampered_payload_is_refused
     'differs from the previewed payload' not found ... 'pack hash does not match ...'
# B 不消费一次性 token
FAIL test_replay_of_the_token_is_refused
     ... 'already exists — historical versions are immutable'
# C 去掉注册失败回滚
FAIL test_a_failed_registration_rolls_the_pack_back   AssertionError: True is not false
# D 去掉大小写冲突检查
FAIL test_case_insensitive_collisions_are_refused     AssertionError: PackError not raised
# E 去掉读时注册 hash 校验
FAIL test_a_pack_modified_after_registration_is_refused   201 != 404
# F 去掉 preview/confirm 硬门禁（默认按 preview 处理）
FAIL test_packs_reject_import_without_the_preview_protocol   200 != 403
```

## 8. 如实边界

- **文本型 Pack**：扩展名白名单只允许文本/数据模板；Office/PDF 模板不在本轮
  导入范围（避免宏/公式面），需要时再单独设计扫描。
- **Windows**：导入依赖 POSIX `fcntl` 锁；Windows 路径仍为 BLOCKED_EXTERNAL，
  未在本机验证。
- **未注册 runtime pack**：手工放入 `<root>/packs` 的目录仍可被旧 CLI 解析
  （hash 会重算并冻结），但 `GET /packs` 标 `unregistered`、`verified: null`，
  不冒充"已校验"；受控导入产生的 pack 才走注册校验。
- **真实企业资料**：页面只在本地读取所选文件并发给本机 loopback 服务，不上传
  外部；仍禁止把真实资料写入仓库/示例。
