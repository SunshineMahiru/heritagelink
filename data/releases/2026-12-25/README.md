# 数据集发布包 2026-12-25（P2-02/P2-03/P2-06~P2-10 与 B→A 交接）

> 生成：2026-12-25（Day 11），成员B（数据与算法 + 测试与质量，Gitee `yujieyuji` / Git 身份 `LuoYuJie`）
> 对应任务：P2-02、P2-03、P2-05b、P2-06~P2-10、P5-07；向成员A 交付模型训练输入（认领表 v1.6 数据交接契约）。
> 说明：本目录仅含**元数据与清单**；图片二进制在 `data/raw/`（被 `.gitignore` 忽略，不入库），另见双份备份与 SHA-256 清单。

## 1. 数据集总览

| 子类 | 目标 | 已发布 | Met Open Access（CC0） | 公开网页补采 | 数据划分（train/val/test） |
| --- | --- | --- | --- | --- | --- |
| `blue_and_white` 青花瓷 | 150 | 150 | 113 | 37（360 图片 37） | 106 / 22 / 22 |
| `famille_rose` 粉彩瓷 | 150 | 150 | 39 | 111（360 图片 111） | 106 / 22 / 22 |
| `su_xiu` 苏绣 | 150 | 150 | 0 | 150（360 图片 124、Bing 图片 26） | 106 / 22 / 22 |
| `xiang_xiu` 湘绣 | 100 | 100 | 0 | 100（360 图片 77、Bing 图片 23） | 70 / 15 / 15 |
| **合计** | **550** | **550** | **152** | **398** | **388 / 81 / 81** |

- 划分：按子类分层 70/15/15（`seed=20261214`），测试集仅用于最终评估（`manifest.json`）。
- 质量过滤与去重：逐张解码校验 + 宽度/高度 ≥256 + 拉普拉斯清晰度 ≥1.0 + dHash 64 位（汉明距离阈值 5）；最终 550 张通过（`quality_report.json`、`dedupe_report.json`）。
- 文件：`annotations.jsonl`（550 条标注：sample_id/image/craft_type/sub_type/style_tags + 来源与证据）、`train.jsonl`、`validation.jsonl`、`test.jsonl`（含 width/height/dhash/blur_score）、`label_provenance.csv`、`met_review_rejected.csv`、`calibration_20.csv`、`agreement_report.json`、`augment_summary.json`、`backup_info.json`、`td04_samples_manifest.json`、`manifest.json`。

## 2. 来源与合规说明（如实记录）

| 来源 | 数量 | 许可 / 口径 |
| --- | --- | --- |
| Met Open Access（CC0） | 152 | `isPublicDomain=true`，CC0 1.0；每张保留来源 URL、object_id |
| 公开网页图片（360 / Bing 图片公开搜索） | 398 | **授权状态未逐一核实**；仅供课程非商业作业使用。2026-12-25 成员B 说明组长会议已同意课程作业使用公开网页图片补全（成员B 转述，待组长在站会记录备案） |

- **P2-02 核验**：Met 陶瓷候选 306 条中 175 条待人工核验，2026-12-25 逐条看图 + 元数据复核（`manual_review_result_2026-12-25.csv`、`manual_review_summary_2026-12-25.json`）：确认青花 1、确认粉彩 34、其余 139 条为单色釉/青白瓷/德化白瓷/豇豆红/famille noire·verte·jaune 等非目标子类，拒绝计入。加上元数据已确认项并经去重后，Met 可用的为青花 113、粉彩 39。
- **P2-03 刺绣**：开放 API（Met/CMA 等）没有可用的苏绣/湘绣子类图片；本轮按组长会议口径改用公开网页搜索补全 150 苏绣 + 100 湘绣，**子类归属来自检索词与标题（苏绣/湘绣）**，未做馆方级鉴定，属课程数据局限，报告与论文中不得表述为馆藏级真伪结论。
- 防冒充声明：网页图片的 `label_evidence` 记录了检索词与标题；未将其表述为博物馆藏品。

## 3. P2-08 标注、校准与一致率

- 标注主遍：Met 来源 = 元数据匹配 + 175 条看图核验；网页来源 = 检索词/标题子类核验（sample_id 固化来源）。`style_tags` 暂为空（未做风格人工标注），训练与评估不得虚构风格标签指标。
- 20 张样例校准（每子类 5 张，`calibration_20.csv`）：第二遍为**规则复核脚本**（Met 按核验记录/元数据关键词；网页按检索词与标题关键词），一致 `20/20 = 100%`（`agreement_report.json`）。
- **未完成项如实标注**：成员C 独立人工双人交叉校验未执行；本发布包的"第二遍"是规则复核，不等同于双人人工一致率。P2-08 要求的两名标注员（B 主 + C 协同）中 C 的签署待补。

## 4. P2-10 数据增强

- 已对训练集 388 张执行 epoch 1 增强落地（`data/processed/augmented_2026-12-25/epoch1/`，输出图片不入库），随机种子 20261225，策略 `flip/rotate±12°/brightness±15%/contrast±15%/resize_center_crop(224)`；3 个 epoch 的增强计划见 `augment_summary.json` 的 `plan`。

## 5. P2-05b 备份与校验

- 原始图片 1565 个文件、约 297 MB，元数据 26 个文件，均已生成 SHA-256 清单（`sha256_manifest.csv`）与两个压缩包（`raw_images_2026-12-25.zip`、`metadata_2026-12-25.zip`）。
- 双份位置：`D:/dongjishixun/heritagelink/backup/2026-12-25/` 与 `C:/Users/妤你无关/WorkBuddy/spaces/2026_12_16_22-10-03/backup/heritagelink-2026-12-25/`（同机两处目录，未上传云存储；`backup_info.json` 记录归档 SHA-256）。

## 6. 给成员A（P2-11~P2-22）的交接约定

- 训练输入以本目录 `train.jsonl` / `validation.jsonl` / `test.jsonl` 为清单；每行 `image` 为相对仓库根路径，需在仓库根目录按路径读取 `data/raw/` 图片（本机已就绪；其他机器需按 `sha256_manifest.csv` 与 `label_provenance.csv` 的 `source_url` 复现）。
- 图像与标签对应关系以 `annotations.jsonl` 为准；A 不得自行改标签；如需调整子类请走 B 复核。
- 局限：550 张中 398 张为公开网页来源、授权未逐一核实，仅课程非商业使用；风格标签未标注，P2-16 风格训练只能使用模型自监督/无监督路径或以人工补标后为准。

## 7. 复现

```bash
python data/scripts/review_met_ceramics.py            # 生成 manual_review_result_2026-12-25.csv
python data/scripts/build_dataset_release.py --release-date 2026-12-25
# 质量检查（下同）：quality_report.json / dedupe_report.json / manifest.json
```
