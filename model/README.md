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
│   ├── efficientnet_se.py    # EfficientNet-B0 + SE；工艺头 + 级联子类头（各工艺 2 类）+ 风格头；ImageNet 预训练权重映射
│   ├── dataset.py            # PyTorch Dataset 与风格多标签映射
│   └── train.py              # 默认预训练微调（--no-pretrained 可关）+ 渐进训练 + 级联子类 + 困难样本加权（P2-13~P2-15）
├── evaluate/
│   ├── evaluate.py           # 测试集评估（级联子类路由）、基线对比、错误分析报告（P2-17/18/20/21）
│   └── gradcam.py            # 最后卷积层 Grad-CAM 热力图叠加（P2-19）
├── style/
│   ├── extract.py            # ViT + 512 维投影；未训练返回 STYLE_MODEL_NOT_READY（P2-16）
│   └── train.py              # 风格投影层训练（style_meta: trained/projection_trained=true、vit_style.pt 与清单）
├── inference/
│   ├── backend.py            # ONNX Runtime / PyTorch 级联路由 + HOG+SVM 基线降级；权重校验不通过不就绪
│   └── app.py                # FastAPI：/health/live、/health/ready、/infer（P2-22/P3-26）
├── scripts/
│   ├── make_smoke_dataset.py    # 合成冒烟数据生成（仅链路验证）
│   ├── run_smoke_pipeline.py    # 冒烟全链路脚本（真实结果，非真实指标）
│   └── visualize_style_umap.py  # 风格特征 UMAP 降维可视化（umap-learn 按需依赖，缺依赖报错）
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

# 3) 主模型（需安装 requirements-train.txt：torch、torchvision、onnx 等）：默认加载 ImageNet 预训练主干微调 + 级联分类 + ONNX 导出
#    合成冒烟/离线无预训练权重时显式加 --no-pretrained（默认会加载 EfficientNet_B0_Weights.IMAGENET1K_V1，不可用时报错不静默回退）
python -m model.train.train \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --output-dir model/artifacts/smoke_main --export-onnx --no-pretrained
python -m model.evaluate.evaluate \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --weights-dir model/artifacts/smoke_main/weights \
  --output-dir model/artifacts/smoke_eval \
  --baseline-metrics model/artifacts/smoke_baseline/baseline_metrics.json

# 3b) 风格投影层训练（P2-16）与 UMAP 可视化（umap-learn 按需；未安装时明确报错）
python -m model.style.train \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --output-dir model/artifacts/style_main
python -m model.scripts.visualize_style_umap \
  --dataset-root model/artifacts/smoke_dataset \
  --manifest-dir model/artifacts/smoke_manifest \
  --weights-dir model/artifacts/style_main/weights \
  --output-dir model/artifacts/style_umap \
  --split validation --max-samples 8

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
- 主模型训练：按需求 §3.7.2 采用“EfficientNet-B0 + SE 微调 + 级联分类”——默认加载 ImageNet 预训练 EfficientNet-B0 主干后微调；工艺大类头先给一级分类，再按工艺结果选用对应子类分类器（陶瓷 / 刺绣各 2 类）；`--no-pretrained` 仅用于合成冒烟或离线调试。
- 基线模型：按 P2-12“SIFT/HOG + SVM”二选一，本项目基线为 HOG + 线性 SVM（不实现 SIFT），用于 P2-18 基线对比。
- 风格特征（P2-16 正式修订，2026-12-28）：定位为“基于 ImageNet-1K 预训练编码器（ViT-B/16 `IMAGENET1K_V1`）的风格特征向量提取与存储（512 维 `style_vector`）”；投影检索指标列为后续工作，未作为验收指标；不承诺 ImageNet-21k 对比学习，不重训当前风格向量。`model/style/train.py` 与 UMAP 脚本保留为现有实现与历史记录。
- 推理：独立 FastAPI，CPU ONNX 推理 ≤5 秒/次；只读权重，不访问业务数据库；权重未通过 SHA-256 校验则不就绪。
- 推理请求契约：仅主图参与模型分析；图片只从 `INFERENCE_ALLOWED_HOSTS` 白名单主机获取（未配置时 fail-closed），
  禁止重定向与任意外网 URL（SSRF 防护）。

## 当前完成状态与如实说明（2026-12-24）

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| 数据流水线（去重/质量/划分/标注一致率/增强） | 代码完成，合成冒烟执行通过 | `pytest model/tests`；`model/artifacts/smoke_run/smoke_summary.json` |
| HOG + 线性 SVM 基线 | 代码完成，合成冒烟训练/评估通过；基线为 HOG+SVM（P2-12 二选一，不含 SIFT） | `baseline_metrics.json`、`baseline_report.md`（合成数据，非真实指标） |
| EfficientNet-B0 + SE 预训练微调 / 级联分类 / 渐进训练 / 困难样本挖掘 / Grad-CAM / 评估 | 代码完成；合成冒烟真实执行通过（含级联推理、ONNX 导出与 ONNX Runtime 推理）；ImageNet 预训练权重映射由 torchvision B0 结构离线验证；2026-12-24 晚实测：`download.pytorch.org` 重定向至 `download-r2.pytorch.org`，以 curl 下载 `efficientnet_b0_rwightman-7f5810bc.pth`（21,444,401 字节，SHA-256 `7f5810bc...` 与 torchvision 校验一致）后，`load_imagenet_pretrained` 加载并映射 358 个主干权重键成功（torchvision 内置 urllib 直连下载曾报 WinError 10054，改 curl 下载至 TORCH_HOME 缓存后校验加载）；真实微调与指标仍未执行 | `model/tests/test_models_torch.py`；`model/artifacts/smoke_run/smoke_summary.json` |
| 风格向量（ViT + 投影）训练与 UMAP | 代码完成；`model/style/train.py` 训练输出 `vit_style.pt`+`style_meta.json`+清单；未训练仍严格返回 `STYLE_MODEL_NOT_READY`；UMAP 可视化需 `umap-learn`，缺依赖明确报错 | `model/tests/test_style.py` |
| 独立推理服务 | 代码完成，基线后端 + 契约测试通过；ONNX 后端已用冒烟导出权重实际推理验证 | `model/tests/test_inference_app.py`、`test_pipeline_baseline.py`、`test_models_torch.py` |
| 知识库切片（P2-11） | 脚本与测试完成；本地 31 篇 → 666 切片（正文不入库） | `data/scripts/build_knowledge_chunks.py`、`tests/data/` |
| 真实 550 张数据集与真实模型指标 | **未完成（外部阻塞）**：合规替代来源未确认、未下载/标注真实图片 | 见公开过程记录与交付报告，不编造数据与指标 |
| GPU 真实训练与 TOP-1 ≥80% 验证 | **未执行**：受真实数据集与 GPU 环境阻塞 | 不得将合成冒烟指标当作验收指标 |

> **2026-12-25 真实数据训练与评估（成员A）**：基于 `data/releases/2026-12-25/` 550 张（388/81/81）实跑：HOG+SVM 基线 test accuracy 0.4815 / macro-F1 0.4611；EfficientNet-B0+SE 预训练微调+级联（2 轮大类 + 8 轮子类，CPU，seed 20261224）test accuracy **0.6296** / macro-F1 **0.6041** / Top-2 **0.8148**；**未达 Top-1 ≥0.80 目标**（R-07 如实记录，不调整口径）。真实权重（PT/ONNX+SHA-256）、评估报告与 Grad-CAM 位于忽略目录 `model/artifacts/real_2026-12-25/` 与 `model/artifacts/weights/`；`style_tags` 为空，P2-16 风格投影未做有标签训练（返回 `STYLE_MODEL_NOT_READY`）。详见 `docs/testing/P2-12-P2-21-真实数据训练与评估记录-2026-12-25.md`、`docs/testing/P2-22-推理服务真实权重集成记录-2026-12-25.md`。
>
> 2026-12-24 晚队长整改验证环境：Windows 11 + uv 临时环境（Python 3.12）安装
> `torch 2.16.0+cpu`、`torchvision 0.29.2+cpu`、`onnx 1.24.0`、`onnxruntime 1.32.0`、`umap-learn`、`numpy`、`Pillow 13`；
> `model/tests` 全部通过（含预训练 state_dict 映射、级联推理、风格投影训练与 UMAP 可视化）；合成冒烟与旧记录同样
> **不代表真实工艺分类效果**。ImageNet 权重在线下载与映射加载已于 2026-12-24 晚实测（见上表），真实微调、真实数据集与 GPU 训练仍未执行，验收指标（子类 Top-1 ≥80%）保持未验证状态。
