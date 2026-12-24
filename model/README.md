# model

图像模型训练、评估与独立推理服务（P2-06~P2-22 / P3-26）。模型权重、原始图片与处理后数据**不入库**，
通过权重清单（SHA-256）与数据集清单交付；本目录只提交可公开的代码、配置与说明。

## 目录结构

```text
model/
├── taxonomy.py               # 工艺大类/子类/风格标签与后端枚举一致（测试校验）
├── utils/
│   ├── image.py              # 解码校验、EXIF 校正、224×224 预处理、清晰度分数
│   ├── hashing.py            # dHash 64 位感知哈希与汉明距离重复组（P2-06）
│   ├── splits.py             # 按子类分层 70/15/15 划分（P2-09）
│   ├── metrics.py            # accuracy / macro-F1 / 每类指标 / 混淆矩阵 / 错误分析
│   └── weights.py            # 权重清单构建、SHA-256 校验与原子写入
├── data/
│   ├── annotation.py         # 标注校验、双人一致率与 Cohen's kappa（P2-08）
│   ├── augment.py            # 随机翻转/旋转/亮度对比度增强（P2-10）
│   └── pipeline.py           # 发现样本→质量过滤→去重→分层划分清单
├── baseline/hog_svm.py       # HOG + 线性 SVM 基线（纯 numpy，P2-12）
├── train/
│   ├── efficientnet_se.py    # EfficientNet-B0 + SE + 三头（craft/subtype/style）
│   ├── dataset.py            # PyTorch Dataset 与风格多标签映射
│   └── train.py              # 渐进式训练（先大类后子类）+ 困难样本加权采样（P2-13~P2-15）
├── evaluate/
│   ├── evaluate.py           # 测试集评估、基线对比、错误分析报告（P2-17/18/20/21）
│   └── gradcam.py            # 最后卷积层 Grad-CAM 热力图叠加（P2-19）
├── style/extract.py          # ViT + 512 维投影；未训练返回 STYLE_MODEL_NOT_READY（P2-16）
├── inference/
│   ├── backend.py            # ONNX Runtime / PyTorch / HOG+SVM 后端；权重校验不通过不就绪
│   └── app.py                # FastAPI：/health/live、/health/ready、/infer（P2-22/P3-26）
├── scripts/
│   ├── make_smoke_dataset.py # 合成冒烟数据生成（仅链路验证）
│   └── run_smoke_pipeline.py # 冒烟全链路脚本（真实结果，非真实指标）
├── tests/                    # pytest 测试（model/tests）
├── requirements.txt          # 推理服务依赖
└── requirements-train.txt    # 训练/ONNX 导出依赖
```

## 快速开始

在仓库根目录执行（Python 3.11+）：

```bash
pip install -r model/requirements.txt

# 1) 合成冒烟数据（仅验证代码链路）与数据流水线
python -m model.scripts.make_smoke_dataset --out model/artifacts/smoke_dataset --per-class 20
python -m model.data.pipeline --root model/artifacts/smoke_dataset --out model/artifacts/smoke_manifest

# 2) 基线：HOG + 线性 SVM 训练/评估
python -m model.baseline.hog_svm \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --output-dir model/artifacts/smoke_baseline

# 3) 主模型（需安装 requirements-train.txt 与 torch）：渐进式训练 + ONNX 导出
python -m model.train.train \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --output-dir model/artifacts/smoke_main --export-onnx
python -m model.evaluate.evaluate \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --weights-dir model/artifacts/smoke_main/weights \
  --output-dir model/artifacts/smoke_eval \
  --baseline-metrics model/artifacts/smoke_baseline/baseline_metrics.json

# 4) 启动独立推理服务（内部端口 8100）
INFERENCE_WEIGHTS_DIR=model/artifacts/smoke_baseline/weights \
INFERENCE_BACKEND=hog_svm \
INFERENCE_API_TOKEN=change-me \
INFERENCE_ALLOWED_HOSTS=backend,minio \
python -m model.inference

# 5) 运行模型测试
pytest model/tests
```

真实数据集到位后，把 `smoke_dataset` 换成按 `<root>/<craft>/<sub_type>/*.jpg` 放置的数据集，
或通过 `--annotations` 传入标注 JSONL；所有输出（权重、评估报告、热力图）默认写入
`model/artifacts/`（已忽略，不入库）。权重与评估结果通过清单与报告随交付物提交。

## 数据集与验收口径

- P0 规模 550 张：青花瓷 150、粉彩瓷 150、苏绣 150、湘绣 100；每子类 100~150 张。
- 标注：工艺大类 + 子类 + 风格标签；20 张校准、双人交叉校验，子类一致率目标 ≥90%（`model/data/annotation.py` 计算真实值）。
- 划分：按子类分层 70/15/15，测试集只用于最终评估。
- 模型评估：子类 Top-1 ≥80%、macro-F1、混淆矩阵、基线对比与错误分析；不达标按 R-07/RSK-03 如实报告。
- 推理：独立 FastAPI，CPU ONNX 推理 ≤5 秒/次；只读权重，不访问业务数据库；权重未通过 SHA-256 校验则不就绪。
- 推理请求契约：仅主图参与模型分析；图片只从 `INFERENCE_ALLOWED_HOSTS` 白名单主机获取（未配置时 fail-closed），
  禁止重定向与任意外网 URL（SSRF 防护）。

## 当前完成状态与如实说明（2026-12-24）

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| 数据流水线（去重/质量/划分/标注一致率/增强） | 代码完成，合成冒烟执行通过 | `pytest model/tests`；`model/artifacts/smoke_run/smoke_summary.json` |
| HOG + 线性 SVM 基线 | 代码完成，合成冒烟训练/评估通过 | `baseline_metrics.json`、`baseline_report.md`（合成数据，非真实指标） |
| EfficientNet-B0 + SE / 渐进训练 / 困难样本挖掘 / Grad-CAM / 评估 | 代码完成；合成冒烟真实执行通过（含 ONNX 导出与 ONNX Runtime 推理） | `model/tests/test_models_torch.py`；`model/artifacts/smoke_run/smoke_summary.json` |
| 风格向量（ViT + 投影） | 代码完成；未训练时严格返回 `STYLE_MODEL_NOT_READY`，不写随机向量 | `model/tests/test_style.py` |
| 独立推理服务 | 代码完成，基线后端 + 契约测试通过；ONNX 后端已用冒烟导出权重实际推理验证 | `model/tests/test_inference_app.py`、`test_pipeline_baseline.py`、`test_models_torch.py` |
| 知识库切片（P2-11） | 脚本与测试完成；本地 31 篇 → 666 切片（正文不入库） | `data/scripts/build_knowledge_chunks.py`、`tests/data/` |
| 真实 550 张数据集与真实模型指标 | **未完成（外部阻塞）**：合规替代来源未确认、未下载/标注真实图片 | 见公开过程记录与交付报告，不编造数据与指标 |
| GPU 真实训练与 TOP-1 ≥80% 验证 | **未执行**：受真实数据集与 GPU 环境阻塞 | 不得将合成冒烟指标当作验收指标 |

> 2026-12-24 本机验证环境：Windows 11 + Python 3.13 临时虚拟环境（不在仓库内），已安装
> `torch 2.16.0+cpu`、`onnx 1.24.0`、`onnxruntime 1.32.0`、`numpy 2.5.5`、`Pillow 12.3.0`。
> 合成冒烟全链路（80 张合成图、基线、主模型 1+1 轮训练、评估、Grad-CAM、ONNX 导出与推理）真实执行通过；
> 该链路仅验证代码可运行，合成数据上的数值（含主模型 0.25 准确率）**不代表真实工艺分类效果**。
> 真实数据集与 GPU 训练仍未执行，相关验收指标（子类 Top-1 ≥80%）保持未验证状态。
