# T28 真实浏览器验收证据（GA-001）

日期：2026-12-03 · 平台：macOS 26.6.2 arm64 · 浏览器：Google Chrome（Playwright 驱动，headless）
服务：`create_server(root)`（`arena/web/app.py`）一次性交换码 → 会话，loopback only

## 方法与环境说明

- 沙箱会暂停/回收 Bash 工具派生的后台进程（实测：`arena.py web &`、双 fork daemon、`launchctl submit` 早期实例均无法跨调用稳定存活），且 60s 交换码窗口不足以覆盖跨调用启动延迟。
- 本次验收用 `launchctl submit` 启动真实服务进程（worktree root，真实 `runs/` 数据），Playwright 浏览器在码窗口内导航完成 boot；所有结果来自真实浏览器 DOM/网络行为，无 mock。
- 启动脚本（本次会话临时文件，未入仓库）仅调用产品公开入口 `create_server`/`issue_startup_url`；产品代码未为验收改动（服务端改动为 GA-003..009 的正规修复）。

## 浏览器实测结果（JSON，来自页面内 evaluate/网络监听）

```json
{
  "boot": {
    "page_url_after_boot": "http://127.0.0.1:<port>/#/task",
    "fragment_cleared": true,
    "authenticated_session_from_page": {"status": 200, "has_csrf": true},
    "cookie_attributes": "HttpOnly/SameSite=Strict/Path=/ 见 test_web_api + 早前 HTTP smoke（浏览器内未直接读 Cookie 属性）"
  },
  "t28": {
    "title": "Universal Agent Arena",
    "heading": "创建任务",
    "nav": ["任务", "评审", "历史"],
    "handle_label": "中文 输入 样例 (input)",
    "long_text_length": 600,
    "error_state": {"text": "MISSING_TASK: task_text or task_handle is required", "role": "alert", "visible": true},
    "keyboard": {"first_tab": {"tag": "A", "text": "任务"}, "enter_on_review_link": "#/review"},
    "narrow_375": {"innerWidth": 375, "scrollWidth": 375, "overflow": false},
    "status_badges_textual": true
  },
  "create_run_via_ui": {
    "run_id": "20261203-110904-cf40238f",
    "final_state": "AWAITING_JUDGE",
    "run_state": "JUDGING",
    "blind_state": "SEALED",
    "judge_packet_ready": true,
    "quorum": "DEGRADED_SINGLE_CANDIDATE"
  },
  "review_page": {
    "heading": "匿名评审",
    "cards": 1,
    "card_text_prefix": "匿名槽 A · 评分：待 ZCode 裁决 · fake complete",
    "identity_leak": false,
    "verdict_visible_after_cli_freeze": true
  },
  "history_page": {
    "heading": "历史运行",
    "index_state": "索引正常",
    "rows": 2
  },
  "console": {"favicon_404_only": true, "unauthorized_run_review_403_expected": true}
}
```

说明：
- `unauthorized_run_review_403_expected`：另一会话创建的 run 在评审页被 403 RUN_UNAUTHORIZED 拒绝（GA-004 运行中的新授权门），属预期安全行为。
- `favicon_404`：静态白名单有意不含 favicon，装饰性 404，不影响验收。
- 截图：`task.png`（任务页）、`task-narrow.png`（375px 窄屏）、`history.png`（历史，索引正常）、`review.png`（匿名评审，单候选+裁决）。

## 复现命令（不含一次性码）

```bash
# 服务（真实 launchd 进程，worktree root）
launchctl submit -l arena-web-gateA -- /path/to/run_server_launchd.sh
# 浏览器（Playwright，读取服务写入的一次性 URL 后立即导航）
node gateA_smoke.js
```

一次性交换码与 Cookie 未记录、未入库；截图仅含本地合成数据（fake CLI 运行）。

## 更新（2026-12-04，Gate F round-2）

四个新页面（#evidence/#delivery/#agents/#packs）的浏览器 DOM smoke **本轮未执行**——
Playwright 工具链在 Gate A 会话（2026-12-03）可用，当前会话环境不可用，如实记录。替代验证：
协议级渲染 smoke（tests/unit/web/test_new_pages_smoke.py，真实 socket + 真实 Web 创建的
session-authorized run）：SSE 命名事件（public_state/telemetry）wire 断言、/packs 与
/agents 响应可绑定键、verdict payload（verdict_markdown + scorecard）字段断言——
4 项全绿。浏览器 DOM 层待 Playwright 环境恢复后补测。
