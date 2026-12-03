# 05 代码规范与项目约定

- Python 延续现有风格：snake_case、PascalCase dataclass/class、明确类型/返回值、pathlib、UTC ISO timestamp；禁止隐式全局 HOME 修改、shell=True 拼用户输入、宽泛 except 后标成功。使用标准库优先，跨平台差异在 adapter/locks/process 内封装。纯 reducer/校验函数与 I/O 分离；错误使用明确类型和 code，不把 traceback/绝对路径暴露到 Web。
- JSON UTF-8，canonical 序列化仅由共享函数实现；严格拒绝 NaN/Infinity、重复键、无效类型、越界；hash sha256，版本化，不覆盖原始 event/artifact。金额未来用 Decimal；A 不引入领域计算库。注释说明不显然的安全约束、竞争条件、兼容缘由，不复述每行。
- 文件访问需 realpath 根目录约束、拒绝 symlink/junction 或验证不逃逸；原件只读，工作区新建、不同 attempt 独立。用参数数组启动可信命令；环境最小必要、秘密 denylist/allowlist 继承，不能日志打印 env。
- 日志：结构化 kind/run_id/slot/attempt/seq/level/error_code；权威与 telemetry 分轨，身份映射/配置/真实日志仅私有；日志大小及截断标记；没有精确进度不编造百分比。API 错误 message 安全简洁，详情本地私有。
- 依赖：Python 标准库/Git 优先；Web 选 FastAPI+轻量依赖，React/TS，简单文本和 Diff，不为 Phase A 引入 Docling、OCR、PyTorch、Docker、复杂图表/队列、数据库 ORM 大迁移、第二编排器。第三方依赖以可选 extra 方式锁定，记录版本、许可证、体积与安全影响；用户明确授权前不装全局软件或新订阅。不要复制参考仓库代码，License TBD 未解决不得宣称可商用。
- 前端：strict TS、组件/状态/服务调用分离、可访问性标签、中文友好；后端为唯一门禁，UI 禁用按钮不是安全校验；不注入 HTML，外部资源默认禁用；Cookie 不保存到 localStorage；所有 mutation 具备 CSRF/Origin 和 expected_version。
- 现状无既定 lint/format CI。基线命令：PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -v；python3 -m compileall -q scripts tests；git diff --check。Windows 用 python 和 $env:PYTHONPATH。新增 web 后固定 npm run lint/typecheck/test/build，新增 Python lint 如 ruff 仅获授权并锁版本，限定改动文件，不全仓格式化制造噪声。静态检查工具缺失如实标注。
- Git：独立分支/小 commit；不 rebase/force-push 他人分支，不自动 merge main。建议 Conventional Commit，例如 fix(runtime): unify candidate eligibility / feat(events): add durable run registration / test(runtime): cover crash recovery / docs(phase-a): record acceptance。每个小提交要能解释目的，至少有 RED/GREEN 或明确 doc-only。证据中注明提交 SHA。
- PR：同一开发分支可累积可审阅的逻辑 commits/PR 切片；不要求 20 个远程 PR 才算完成。每个切片包含需求/测试 ID、变更、依赖、失败/限制、回滚、隐私检查。禁止未经授权的远程 push、创建 PR 或合并；若 Goal 明确授权 push 开发分支，可推送该分支，不操作 main。提交前 git status/diff --check/secret scan；绝不提交真实 runs/、令牌、模型私有配置、.env、用户本机路径或企业资料。
