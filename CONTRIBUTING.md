# 贡献指南

感谢参与遗脉（HeritageLink）项目。本文件适用于公开主仓库的代码、公开文档与配置贡献。

## 开始之前

- 阅读 [README.md](README.md) 与 [AGENTS.md](AGENTS.md)，了解项目目标、技术组成与目录结构。
- 使用本人 Git 身份（`user.name` 与 `user.email`）与平台账号提交，不共用账号、不代提交。
- 较大的改动请先通过 Issue 或讨论说明目标与范围，确认方向后再实现。

## 贡献方式

- 缺陷反馈：在仓库 Issue 中说明复现步骤、运行环境、预期结果与实际结果。
- 代码或文档改动：通过合并请求（PR/MR）提交，说明改动目的、主要变更与验证方式。
- 保持改动范围聚焦，不混入无关重构、格式化或临时调试内容。
- 合并前确认 CI（Gitee Go / GitHub Actions）检查通过。

## 提交信息

提交标题使用英文 `type(scope): subject`，正文使用中文说明修改原因与影响范围。

- `type`：`feat`、`fix`、`docs`、`style`、`refactor`、`test`、`chore`、`perf`
- `scope`：模块名，如 `api`、`agent`、`model`、`frontend`、`deploy`、`docs`
- `subject`：英文短句，不超过 72 字符，祈使语气，句末不加句号
- 不添加 `Co-authored-by`、`Signed-off-by`、`Generated with ...` 等 attribution trailer

示例：

```text
feat(agent): add craft classification tool

补充陶瓷与刺绣工艺分类工具，供作品分析流程调用，
并说明对现有工具编排的影响。
```

## 代码与注释规范

- Python：遵循 PEP 8，使用类型提示、Black（行宽 120）、isort、Ruff。
- TypeScript / Vue：遵循 Vue 3 官方风格指南，使用 ESLint + Prettier；组件名 PascalCase，文件名 kebab-case。
- 注释、docstring 与文档默认使用简体中文；变量、函数、类名、文件名与成熟英文术语保持英文。
- 注释说明意图、约束与原因，不逐行复述代码，不写变更日志式注释，不保留注释掉的废弃代码。
- 不在代码、注释、提交或文档中添加 AI 生成声明或工具签名。

## 测试与验证

- 接口测试：pytest，覆盖正常、参数异常、权限异常三类场景。
- UI 自动化：Playwright，覆盖至少两条核心业务流程。
- 性能测试：Locust，覆盖至少一个核心接口。
- 提交前运行与改动相称的检查，并在合并请求中说明实际执行结果；未执行的检查不得写成已通过。

## 安全要求

- 禁止提交密钥、令牌、证书、`.env`、原始数据、模型权重与大体积二进制文件。
- 敏感配置使用环境变量或平台 Secret 管理，仓库仅保留 `.env.example` 占位。
- 禁止提交内部过程材料、内部链接或其他不适合公开的内容。
- 发现泄露风险时停止提交并先联系团队负责人处理。

## 行为准则

- 尊重协作者，围绕事实与证据讨论问题。
- 评审意见对事不对人，提出修改建议时说明理由。
- 不提交他人未授权的代码、数据或素材；引用外部资料注明来源与许可。
