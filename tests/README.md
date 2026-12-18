# tests

跨模块测试脚本目录。

- 接口测试：pytest，覆盖正常、参数异常与权限异常场景；脚本位于 `tests/api/`（见 `tests/api/README.md`）
- UI 自动化：Playwright，覆盖核心业务流程
- 性能测试：Locust，覆盖核心接口

各模块内部测试仍放在对应目录（如 `backend/tests/`）。
