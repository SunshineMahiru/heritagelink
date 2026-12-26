# tests/performance — 性能测试（P4-05）

对应测试计划 4.7、需求文档 2.4 / 6.3 与任务分解 P4-05（成员C 负责）。脚本放在公开仓 `tests/performance/`，不包含真实凭据。

## 文件

| 文件 | 说明 |
| --- | --- |
| `locustfile.py` | Locust 场景：`--tags qps` 为 50 在线核心接口 QPS/错误率场景；`--tags long` 为上传、分析受理、首个进度、完整报告的长任务耗时场景（默认不发送长任务请求，需 `PERF_LONG_TASK_ENABLED=1`） |
| `mock_llm_server.py` | 仅标准库实现的 OpenAI 兼容 `/chat/completions` 打桩服务，可配置延迟与失败率，用于“模型调用打桩、只测内部链路”口径 |
| `requirements.txt` | Locust 依赖（`pip install -r tests/performance/requirements.txt`） |

## 模型调用打桩与范围

- P0 外部模型为智谱 BigModel 免费模型，经后端 P3-32 大模型网关访问；性能测试将 `LLM_BASE_URL` 指向本地 `mock_llm_server.py`，使文本/VL 调用走本地固定延迟 mock，不消耗外部额度、不受公网波动影响。
- 推理服务（EfficientNet-B0 + Grad-CAM，P2-22）契约与 Worker 节点执行器（P3-26~P3-28）尚未就绪，本脚本暂不 mock 推理服务；完整分析链路（上传/分析/报告）当前后端尚未全部合入，`--tags long` 在接口可用后执行，并在报告中如实注明 mock 范围与未覆盖路径。
- mock 不验证模型输出质量，只验证内部链路耗时、并发与错误率；模型效果由 P2 评估报告与 P3-30 复测负责。

## 运行前准备

```bash
# 1) 安装性能测试依赖（建议独立虚拟环境）
python -m venv .venv-perf
# Windows: .venv-perf\Scripts\activate    Linux/macOS: source .venv-perf/bin/activate
pip install -r tests/performance/requirements.txt

# 2) 启动 mock 模型服务（另开终端；delay-ms 可调整以模拟模型耗时）
python tests/performance/mock_llm_server.py --port 18080 --delay-ms 50

# 3) 启动后端并指向 mock（示例，仅本机 .env 或临时环境变量，不提交仓库）
#    LLM_BASE_URL=http://127.0.0.1:18080/v1
#    LLM_API_KEY=test-key
#    LLM_TEXT_MODEL=glm-4-flash-250414
#    LLM_VL_MODEL=glm-4v-flash
#    并按 .env.example 配置数据库/Redis 等依赖

# 4) 刷新码表与测试账号准备：通过后台初始化或注册接口创建已认证传承人账号（勿把密码写入仓库）
```

## 执行命令

```bash
# 场景 A：50 在线核心接口 QPS（核心接口 QPS >= 20、错误率 < 1%）
locust -f tests/performance/locustfile.py --headless -u 50 -r 10 -t 2m --tags qps \
  --host http://127.0.0.1:8000 --html perf-qps.html

# 场景 B：长任务耗时（建议 1~2 个用户串行执行，避免相互抢占）
# 需要已生成 <=1MB 压缩测试图：python tests/fixtures/generate_upload_fixtures.py --out tests/fixtures/out
PERF_LONG_TASK_ENABLED=1 PERF_UPLOAD_IMAGE=tests/fixtures/out/compressed_ok.jpg \
locust -f tests/performance/locustfile.py --headless -u 1 -r 1 -t 3m --tags long \
  --host http://127.0.0.1:8000 --html perf-long-task.html
```

环境变量（仅在当前终端设置，不写入仓库）：

| 变量 | 说明 |
| --- | --- |
| `PERF_BASE_URL` | 被测后端地址，默认 `http://127.0.0.1:8000` |
| `PERF_USERNAME` / `PERF_PASSWORD` | 已存在的测试账号（建议专用测试账号，密码走环境变量） |
| `PERF_ACCESS_TOKEN` | 可选：压测前单次登录取得的访问令牌。登录接口按 IP 限流 10 次/分钟，50 并发场景若每个虚拟用户都登录会触发 429；只读 QPS 场景可复用同一令牌（仅在当前终端传入，不写入仓库） |
| `PERF_UPLOAD_IMAGE` | 长任务上传的压缩测试图片路径（≤1MB，jpg/png/webp） |
| `PERF_WORK_ID` | 复用已有作品重新发起分析（不提供上传图时使用） |
| `PERF_LONG_TASK_ENABLED` | `1` 时 `long` 标签任务才发送请求 |

## 指标与记录口径

- **QPS 场景（`QPS ` 名称前缀）**：`/health/live`、`/works`、`/works/mine`、`/market/trends`、`/knowledge/search`；目标 50 在线用户、核心接口 QPS ≥20、错误率 <1%。长任务请求使用 `LONG ` 名称前缀，不纳入 QPS 统计。
- **长任务（`LONG ` 名称前缀）**：
  - 上传单张 ≤1MB 压缩图响应 ≤3 秒（需上行 ≥20Mbps、同地域，记录本机/云上与网络条件）；
  - 分析任务受理 ≤2 秒；
  - 首个进度 ≤10 秒：当前用 REST 轮询首次出现 `current_step` 或 `progress>0` 近似，WebSocket 精确首段口径待 P3-11 合并后补充；
  - 完整报告 ≤120 秒（脚本等待窗口 130 秒，超时提示 SLA 风险）；
  - 图像推理 ≤5 秒/次、单轮首 token ≤10 秒、页面加载 ≤2 秒由待接入的推理/前端自测记录补充。
- 报告必须注明：被测提交与分支、运行环境（本机/云上、CPU/内存、PostgreSQL/Redis/MinIO 版本、是否容器）、网络条件、并发模型（`-u`/`-r`）、数据规模、mock 范围（LLM mock；推理与对象存储是否真实）与实际覆盖范围。

## 当前状态（Day 12，2026-12-26 已执行）

- 场景 A（`--tags qps`，50 在线、2 分钟）：**3926 次请求、0 失败、合计 32.85 req/s**（≥20 达标）、平均 14 ms、最大 69 ms、错误率 0%；场景 B（`--tags long`，1 用户 40 秒、19 轮）：上传平均 53.6 ms/最大 80.1 ms、分析受理平均 19.4 ms/最大 30.1 ms、首轮询即见进度与完成（0.53～0.56 s），0 失败。
- 执行记录、环境（本机回环、真实 PG/Redis/ONNX 推理、无 LLM Key 模板降级、知识库关键词降级空结果）与瓶颈分析见 `docs/testing/P4-05-性能测试执行记录-2026-12-26.md`，证据在 `docs/testing/evidence/P4-05-2026-12-26/`。
- 本轮修复：`/health/live` 探针路径修正为根路径（原先请求 `/api/v1/health/live` 返回 404）；新增 `PERF_ACCESS_TOKEN` 以在 50 并发只读场景复用预签发令牌，避免触发登录 IP 限流（10 次/分钟）。
- 未执行：云端 ECS/HTTPS 网络条件、100/200 在线阶梯加压、真实 LLM 链路耗时。
