# v3 数据集重训与校准证据（2026-12-28，成员 A）

- 数据集：`data/releases/2026-12-28/`（v3 清洗版，train/validation/test = 388/81/81；原始图片按 B 提供包解压至 `data/raw/`，不进 Git）
- 训练配置：`python -m model.train.train --dataset-root . --manifest-dir data/releases/2026-12-28 --output-dir model/artifacts/real_2026-12-28-v3/main --epochs-craft 2 --epochs-subtype 12 --batch-size 8 --learning-rate 0.001 --seed 20261224 --device cpu --export-onnx --model-version efficientnet_b0_se-v5`
- 模型版本：`efficientnet_b0_se-v5`（与 v2 数据训练的 v4 区分）；best epoch=6，验证集级联子类准确率 0.8272
- 测试集（81 张）真实结果（`model_evaluation.json`）：
  - 子类 Top-1 **0.7901**（64/81，未达 ≥0.80 / 冲刺 ≥0.85，如实记录）
  - macro-F1 **0.7746**；Top-2 **0.9753**；工艺大类准确率 **0.9630**
  - 子类：青花 P 0.9524 / R 0.9091 / F1 0.9302；粉彩 P 0.9545 / R 0.9545 / F1 0.9545；苏绣 P 0.6667 / R 0.6364 / F1 0.6512；湘绣 P 0.5294 / R 0.6000 / F1 0.5625
  - 刺绣子群（苏绣+湘绣，37 张）Top-1 **0.6216**（23/37）；湘绣召回 **0.60**（9/15）；冲刺目标 85%/75%/70% 均未达，错误集中在苏绣↔湘绣互混
- 校准（`calibration_metrics.json`，验证集拟合、测试集评估）：
  - 温度 T = **1.461**；验证集 ECE 0.0684 → **0.0325**；测试集 ECE 0.1162 → **0.0613**（≤0.08）
  - 阈值扫描：阈值 0.6 时复核率 11.1%、错分拦截 23.5%、正确样本误拦 7.8%；阈值 0.8 时复核率 34.6%、错分拦截 70.6%、误拦 25.0%
- 权重清单：`weights_manifest.json`（ONNX SHA-256 `f59d9443eff3...03fb0c`，PT SHA-256 `1de2c1b8e9ac...608078`）；权重二进制不入 Git，交付包见本地 handoff 目录，由队长统一窗口替换 ECS `model-inference` 权重。
- 结论：v5 已按 v3 清洗数据完成真实重训与校准，指标未达冲刺目标但不调口径、不沿用 v2 数值；是否切换线上模型由队长按验收口径决定。风格向量保持 P2-16 收敛定位，不重训。
