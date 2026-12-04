# R19 真实验收准备与外部项分类（2026-12-04）

R19 的边界：**准备与结构化登记已完成**；真实执行属于外部验收（operator 授权/环境）。
内部实现缺口（HTTP 适配器接线、真实模型调用链）不得伪装成外部 BLOCKED——
凡属 INCOMPLETE_INTERNAL 的仍须实现；本文件只登记真正需要外部资源的项。

## 外部项（ BLOCKED_EXTERNAL，未经授权不执行）

| 项 | 依赖 | 现状 | 准备状态 |
|---|---|---|---|
| Windows V3 真机验收 | Windows 主机 + 冻结 SHA 环境 | 未执行 | 就绪：Windows 可靠性 5 缺陷已由 main 同步修复（merge 3a5e045），V3 分支验证清单见 docs/validation/windows-v3-checklist.md（真机项如实 BLOCKED，不用 Linux/mock 冒充） |
| 真实模型调用（评审/Deep/挑战） | 明确授权的模型订阅额度 | 未执行 | 就绪：R04 fail-closed 已就位——无真实评估器时 DEEP_REVIEW_INCOMPLETE，绝不伪造评分；HTTP 适配器（R07）协议层本地测试服务器已验证，真实 probe 需授权后单独记录 |
| 三臂真实模型对照（Arm B 真实 V1） | ARENA_V1_BASELINE worktree + 真实模型 | 未执行 | 框架就绪（comparison.py + 结构化 env 探测）；worktree 提供后不改源码即可运行；真实模型试验另行授权 |
| 人工黄金集/映射核对 | 人工 TTY/会话 | 已冻结流程 | 就绪：propose→pending→确认（TTY 门禁）；AI 建议默认 pending，不冒充人工 |
| Office 真实文件交付 | 真实企业 docx/xlsx/pdf 样例 | 未执行 | 生成器已实现（formats/docx 等）；真实企业资料不外传，合成样例验证完成 |
| Tier2/Fusion 实验特性 | 未冻结设计 | 不实现 | NOT_IMPLEMENTED_OPTIONAL，不阻断可信核心 |

## 内部已实现（不是外部阻断）

- HTTP 适配器协议适配（OpenAI/Anthropic 兼容路径、tool loop、usage 分类、intent/result 事件）→ 本地协议服务器测试覆盖（R07 工程面），真实端点 probe 属外部。
- 评审/Deep/挑战/仲裁真实链路 → fail-closed + 测试替身显式注入；真实模型probe属外部。
- 映射/聚合/三臂工程面 → 合成 E2E 全绿。

## 结论（R-T49）

R19 准备完成：外部项全部结构化登记、依赖与就绪状态明示；内部缺口已按
INCOMPLETE_INTERNAL 实现到工程面。未授权不执行任何真实模型/Windows/人工项，
不伪造任何 PASS。
