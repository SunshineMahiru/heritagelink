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

## 当前状态（Day 9）

- 脚本与夹具已实现；尚未在真实端到端环境执行（依赖 P3-29 前后端联调、作品上传/分析接口、P3-10 发布管理与 P3-11 WebSocket 合入，以及可访问的测试环境）。
- 执行记录须写明：被测分支与提交、前后端地址与环境（本机/云上）、浏览器版本（Chrome/Edge 最新版，1920×1080）、所用测试账号来源（不记录密码）、mock/固定样图范围与跳过原因；结果如实写入测试报告。
