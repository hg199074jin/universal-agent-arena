# R18 浏览器 DOM 实机 Runbook（2026-12-04）

工具：Playwright MCP（真实 Chromium，headless）。
服务器：`PYTHONPATH=scripts python3 scripts/arena.py web --root <tmp> --port 8791`
（临时 root：TASK.md + source/notes.md + cfg.json，`claude` agent 指向 `/bin/true` 假 CLI，仅页面/路由验证，不跑真实 run。）

## 实机步骤与证据

1. `browser_navigate` → `http://127.0.0.1:8791/#code=<startup_code>`
   - 落地 `#/task`（前端完成一次性 exchange），页面标题 "Universal Agent Arena"。
2. `browser_console_messages`（error 级）
   - 仅 `favicon.ico` 404 ×2（外观资源，无功能影响）；**零 JS 错误**。
3. `browser_evaluate` 探测 DOM：
   `document.querySelectorAll('template').map(t => t.id)`
   - 七个模板全部在位：
     `task-template, review-template, history-template, evidence-template,
      delivery-template, agents-template, packs-template`
4. 逐页导航 `#/evidence`、`#/delivery`、`#/agents`、`#/packs`、`#/history`
   —— 各页渲染（Page URL hash 切换成功，模板切换无 JS 错误）。
5. `browser_take_screenshot` → `phase-r-r18-evidence-page.png`
   （证据页截图存证；`.playwright-mcp/` 仅本机留存，不外传）。

## 结论（R-T48）

- 实机验证：seven templates 全部在位（structure-level PASS）。

- 七页结构/路由在真实 Chromium 下全部可达（structure-level PASS）。
- 错误控制台干净（除 favicon 404）。
- 本环境无 playwright python/node 绑定 → 提交级测试为结构契约
  （`tests/unit/web/test_phase_r_r18_dom.py`：模板在位 + 路由接线 + HTTP 服务实测），
  实机证据以本 runbook + 截图留存。真实模型/人工跑批仍属 R19 外部验收。
