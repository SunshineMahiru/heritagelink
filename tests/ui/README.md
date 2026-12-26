# tests/ui — UI 自动化测试（P4-04）

对应测试计划 4.4、任务分解 P4-04（成员C 负责）。脚本放在公开仓 `tests/ui/`，不包含真实凭据。

## 两条核心流程

| 测试文件 | 流程 | 依据 |
| --- | --- | --- |
| `test_upload_analysis_flow.py` | 流程 1：登录 → 上传 3 张（第 1 张主图）→ 提交分析 → 进度展示 → 查看报告；低置信度确认分支单列用例 | 测试计划 4.4 / AC-02、AC-03、AC-04 |
| `test_market_to_publish_flow.py` | 流程 2：市场匹配 → 生成/确认定价 → 生成 ≥2 版文案 → 编辑保存 → 确认发布；另含买家浏览与提交意向用例 | 测试计划 4.4 / AC-06、AC-07、AC-08、AC-10 |

## 运行准备

```bash
cd tests/ui
pip install -r requirements.txt
python -m playwright install chromium
# 可选：Edge 兼容性（桌面 Chrome/Edge 为 P0 兼容范围）
python -m playwright install msedge

# 生成上传素材（不入库）
python ../fixtures/generate_upload_fixtures.py --clean
```

前端开发服务与后端按仓库 README 启动；测试账号密码与样图路径仅通过当前终端环境变量传入，**不得写入仓库**。

| 环境变量 | 说明 |
| --- | --- |
| `UI_BASE_URL` | 前端地址，默认 `http://127.0.0.1:5173` |
| `UI_HEADLESS` | `1` 无头（默认），`0` 显示浏览器 |
| `UI_BROWSER` / `UI_BROWSER_CHANNEL` | `chromium`（默认，对应 Chrome 内核）/ `msedge`；兼容性测试用 `UI_BROWSER=chromium UI_BROWSER_CHANNEL=msedge` |
| `UI_INHERITOR_USERNAME` / `UI_INHERITOR_PASSWORD` | 预置已认证传承人测试账号 |
| `UI_BUYER_USERNAME` / `UI_BUYER_PASSWORD` | 预置买家测试账号（含 `UI_BUYER_CONTACT` 联系方式） |
| `UI_UPLOAD_IMAGES` | 3 张测试图片路径（`os.pathsep` 分隔），默认 `tests/fixtures/out/` 下压缩图、webp、exif 样本 |
| `UI_LOW_CONFIDENCE_EXPECTED` / `UI_LOW_CONFIDENCE_IMAGE` | 启用低置信度 `<0.6` 分支用例：需固定样图或推理 Mock 保证可重复 |
| `UI_SEED_WORK_ID` | 流程 2 使用的已分析作品 ID（属于传承人测试账号）；发布后可用于买家用例 |
| `UI_PUBLISH_PLATFORM` | `heritage_link`（默认，站内发布）或 `external_manual`（外部手工复制） |
| `UI_ANALYSIS_TIMEOUT_MS` / `UI_COPY_TIMEOUT_MS` | 分析/文案生成等待超时，默认 150000 / 120000 毫秒 |

## 执行命令

```bash
# 流程 1（上传分析闭环）
UI_INHERITOR_USERNAME=... UI_INHERITOR_PASSWORD=... \\
pytest tests/ui/test_upload_analysis_flow.py -m flow1

# 流程 2（市场匹配到发布）
UI_INHERITOR_USERNAME=... UI_INHERITOR_PASSWORD=... UI_SEED_WORK_ID=123 \\
pytest tests/ui/test_market_to_publish_flow.py -m flow2

# 指定 Edge 渠道
UI_BROWSER_CHANNEL=msedge pytest tests/ui -m "flow1 or flow2"
```

失败时自动在 `tests/ui/artifacts/`（已忽略，不入库）保存整页截图与 Playwright trace（`*-trace.zip`）。

## 稳定性约定（对应测试评审 3.3 节建议）

- 核心流程使用预置传承人/买家账号登录；注册成功路径由接口自动化与手工/补充用例覆盖，避免验证码测试通道依赖。
- 低置信度分支需固定 `<0.6` 样图或推理 Mock，未提供 `UI_LOW_CONFIDENCE_EXPECTED=1` 时跳过并记录原因，不以不稳定结果冒充通过。
- 上传图片使用 `tests/fixtures` 生成素材，前端压缩后断言上传成功；不在仓库保存二进制素材。
- 文案确认前先保存编辑（页面要求保存后才能确认发布），旧确认失效 40903 以重新确认处理并记录原因。

## 当前状态（Day 12，2026-12-26 已执行）

- 已在真实端到端环境执行通过：本机 Vite 前端 + uvicorn 后端 + 真实 PostgreSQL 16.2(pgvector) + Redis + Worker + 真实 ONNX 推理权重（`efficientnet_b0_se-v3`）。Edge `159.0.4402.78` 与 Chrome for Testing `161.0.8219.4` 两个浏览器均为：流程 1 **1 passed**（低置信度分支按约定 1 skipped）、流程 2 **2 passed**。
- 执行记录、环境、修复的问题与数据库核对见 `docs/testing/P4-04-UI自动化执行记录-2026-12-26.md`，证据在 `docs/testing/evidence/P4-04-2026-12-26/`。
- 本轮补充的稳定性与执行约定：
  - 真实推理环境下 `UI_UPLOAD_IMAGES` 应传入真实作品图片（如 Met Open Access 图片，仅在当前终端指定、不入库）；合成占位图可能得到 `<0.6` 置信度并触发工艺确认中断。
  - Windows 运行后端/Worker 需使用 SelectorEventLoop（psycopg 异步驱动不支持 ProactorEventLoop，见 `backend/tests/integration/conftest.py`）。
  - 登录/刷新接口按 IP 限流 10 次/分钟；自动化多次整页刷新会触发 429，连续执行时在用例间清理 `rl:auth:login:ip:*`、`rl:auth:refresh:ip:*`（仅测试环境，不改产品限流配置）。
  - 文案生成会话停留在 `reviewing`（等待人工审阅）时会占用“高成本任务并发上限（3）”，重复执行前应完成或清理遗留的审阅中会话。
  - 本机未配置 LLM Key 时文案为模板降级（3 版草稿，`degraded=true`）；Grad-CAM/VL 与知识建议为真实降级占位，不作为缺陷。
