# tests

跨模块测试脚本目录。

- 接口测试：pytest，覆盖正常、参数异常与权限异常场景；脚本位于 `tests/api/`（见 `tests/api/README.md`）
- UI 自动化：Playwright（Python pytest），两条核心流程，脚本位于 `tests/ui/`（见 `tests/ui/README.md`，P4-04）
- 性能测试：Locust + 本地 OpenAI 兼容 mock 模型服务，脚本位于 `tests/performance/`（见 `tests/performance/README.md`，P4-05）
- 故障注入与架构验证：pytest，场景 FI-01~FI-09，脚本位于 `tests/fault_injection/`（见 `tests/fault_injection/README.md`，P4-16）

各模块内部测试仍放在对应目录（如 `backend/tests/`）。
