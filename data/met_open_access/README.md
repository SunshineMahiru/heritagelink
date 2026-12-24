# Met Open Access 青花瓷 / 粉彩瓷候选（2026-12-24）

> 对应任务：P2-02/P2-03 合规替代来源、P2-05b 素材准备；2026-12-24 队长核对后用户确认 **E1** 选型：
> 批准 Met Open Access CC0 作为青花瓷/粉彩瓷来源，维持 550 张总目标与不降级口径；刺绣另途寻源。
> 采集日期：2026-12-24（`collected_at`）；生成时间：2026-12-24T14:17:41Z；采集脚本：`data/scripts/collect_met_ceramics.py`。

## 1. 来源与许可

- 来源：The Metropolitan Museum of Art Collection API v1.1（`https://collectionapi.metmuseum.org/public/collection`）。
- 许可：仅采集对象详情 `isPublicDomain=true` 的对象（Met Open Access，**CC0 1.0 Universal**）；每条记录保留 `source_url`（`objectURL`）、`credit_line`、`accession_number` 与 `license`。
- 图片 URL：优先 `primaryImageSmall`（`images.metmuseum.org/CRDImages/.../web-large/...`），无小图时回退 `primaryImage`；实际使用的 URL 记录在各记录 `download.image_url` 与来源表 `image_url`。
- 图片只保存到 `data/raw/met_ceramics/images/<subclass>/<objectID>.<ext>`（被 `.gitignore` 忽略，不入库）；本目录只提交元数据与来源表。

## 2. 采集方法（可复现）

1. **搜索**：Met `/public/collection/v1.1/search`（v1 已于 2026-10-01 退役），实测有效过滤参数为 `departmentId=6`（Asian Art）、`medium=Porcelain`、`hasImages=true` + `q`；`culture`、`isPublicDomain` 等参数在 v1.1 搜索中不生效，改为详情阶段过滤。分页 `offset/limit`（`limit<=500`），本脚本每词最多取回 300 个 objectID。
2. **查询词**（详见 `met_ceramic_summary_2026-12-24.json` 的 `query_totals`）：
   - 青花瓷：`blue and white porcelain China`、`Jingdezhen blue and white porcelain`、`Ming blue and white porcelain`、`Qing blue and white porcelain`、`Chinese blue and white porcelain`、`blue and white porcelain`、`underglaze cobalt blue`、`blue-and-white`、`青花瓷`、`白地青花`、`青花`、`blue and white ware`。
   - 粉彩瓷：`famille rose porcelain China`、`Chinese famille rose porcelain`、`famille rose porcelain`、`famille rose`、`familie rose`、`famille-rose`、`粉彩`、`rose medallion`。
3. **详情过滤**：读取 `/public/collection/v1/objects/{id}`，要求 `isPublicDomain=true`、`culture` 含 `China`、`classification` 含 `ceramic`、`medium` 含 `porcelain`、`department=Asian Art`、存在主图 URL；不满足的记录剔除（不进入清单）。
4. **子类匹配**：
   - `confirmed_candidate`：标题/objectName/medium/period/tags 中匹配到强子类词。青花：`blue-and-white` / `blue white` / `underglaze cobalt` / `underglaze blue` / `cobalt blue` / `青花` / `qinghua`；粉彩：`famille rose` / `famille-rose` / `familie rose` / `粉彩` / `fencai` / `rose medallion`。
   - `needs_manual_review`：元数据未出现上述子类词，但对象命中对应子类查询词，按查询归入候选池并交人工核验，不视为已确认子类。
   - 同时命中两个子类强词的记为 ambiguous 并跳过（不冒充）。
5. **限速与重试**：全局请求间隔 **≥1.2 秒**（线程安全节拍器；4 个并发 worker 仅用于隐藏网络延迟，请求开始间隔仍由节拍器控制）；设置 `User-Agent`；429/5xx 与网络错误按指数退避最多重试 4 次；对象详情缓存在 `data/raw/met_ceramics/details/` 以便续跑。

## 3. 采集结果（2026-12-24 实测）

| 项目 | 青花瓷 `blue_and_white` | 粉彩瓷 `famille_rose` | 合计 |
| --- | --- | --- | --- |
| 搜索候选池（去重后 objectID） | 869 | 169 | 1038 |
| 读取对象详情 | 208 | 168 | 376 |
| 详情读取错误 | 3 | 0 | 3 |
| 不满足通用过滤（非中国/非瓷/非 PD 等） | 49 | 15 | 64 |
| 跨子类/歧义跳过 | 0 | 3 | 3 |
| 进入清单的候选记录 | 156 | 150 | 306 |
| 其中 `confirmed_candidate` | 122 | 9 | 131 |
| 其中 `needs_manual_review` | 34 | 141 | 175 |
| 已下载图片（含复用已存在） | 150 | 150 | 300 |
| — 本次新下载 / 复用已有 | 128 / 22 | 148 / 2 | 276 / 24 |
| 下载失败 | 4 | 0 | 4 |
| 达标后未再下载（超出目标） | 2 | 0 | 2 |

- **图片**：300 张，合计约 **27.18 MB**；单张 23,167–339,370 字节（中位 81,799 字节）；分辨率为 `primaryImageSmall` 的宽 264–600 px、高 303–625 px（满足 224×224 预处理，原始高清图可按 `primary_image_url` 另取）。
- **相对 150/150（陶瓷 300 张）目标**：图片数量缺口 **0**（150/150）；但子类**已确认**候选仅 131/306（青花 122、粉彩 9），待人工核验 175 条（青花 34、粉彩 141）；**已确认口径下**青花缺 28、粉彩缺 141。
- **相对 550 张总目标**：当前仅陶瓷两子类 300 张（约 54.5%），刺绣两子类（苏绣 150、湘绣 100）仍为 **0 张**，合计缺口 250 张；本目录不含刺绣。
- 说明：粉彩瓷多数对象元数据不写 `famille rose`/`粉彩`（如 medium 为“Porcelain painted with colored enamels over transparent glaze”或“overglaze polychrome enamels”），仅 9 条可由元数据直接确认；其余 141 条需人工看图核验子类，未冒充已确认。
- **P2-06/P2-07 初步检查（2026-12-24，`check_met_ceramics_dataset.py`）**：300 张已下载图片全部通过质量过滤（宽/高 ≥256、清晰度 ≥1.0，拒绝 0 张）；dHash（汉明距离 ≤5）发现 21 个近重复组、32 张重复（青花 6、粉彩 26，含跨子类重复），去重后保留 268 张；报告见 `met_ceramic_quality_dedupe_report_2026-12-24.json`。原始图片未删除，子类标签仍为候选（P2-08 未完成）；175 条 `needs_manual_review` 已生成队列 `manual_review_queue_2026-12-24.csv`。

## 4. 文件说明

| 文件 | 说明 |
| --- | --- |
| `met_ceramic_candidates_2026-12-24.jsonl` | 306 条候选元数据（每行一条）：`object_id`、`subclass`、`match_status`、`match_evidence`、`query_hits`、标题/年代/period/culture/department/classification/medium/dimensions/accession_number/credit_line、`is_public_domain`、`object_url`、`primary_image_url`、`primary_image_small_url`、`license`、`source`、`collected_at`、`download`（`status`、`image_url`、`local_path`、`sha256`、`bytes`、`error`） |
| `met_ceramic_candidates_2026-12-24_sources.csv` | 来源与下载核对表（13 列）：`object_id`、`subclass`、`match_status`、`title`、`object_date`、`source_url`、`image_url`、`license`、`collected_at`、`download_status`、`image_sha256`、`local_path`、`match_evidence` |
| `met_ceramic_summary_2026-12-24.json` | 查询词 total/sampled、过滤与结果计数（含 `confirmed_candidate` / `needs_manual_review`、下载与错误统计） |
| `met_ceramic_quality_dedupe_report_2026-12-24.json` | P2-06/P2-07 初步检查报告：300 张已下载图片质量过滤与 dHash 近重复检测结果（拒绝 0、重复 21 组 32 张、去重后保留 268 张）、参数与说明 |
| `manual_review_queue_2026-12-24.csv` | 175 条 `needs_manual_review` 人工核验队列（含 object_id、候选子类、本地图片路径、来源 URL、标题/年代/medium/尺寸/匹配依据与待填的 review_result/reviewer/reviewed_at/notes） |
| `data/scripts/check_met_ceramics_dataset.py` | P2-06/P2-07 初检与人工核验队列生成脚本（复用 `model/data/pipeline.py`） |
| `data/raw/met_ceramics/` | 图片（`images/<subclass>/`）与对象详情缓存（`details/`）；不入库 |

校核（2026-12-24）：清单 300 个 `local_path` 均存在，SHA-256 与记录一致；磁盘图片文件数与清单记录数一致（300）。

## 5. 尚未完成的步骤与局限

1. 306 条中 175 条 `needs_manual_review` 需人工看图核验子类（尤其粉彩 141 条）；核验前不得计入“已确认真实数据集”规模，也不得作为子类 Top-1 评估数据。
2. P2-06/P2-07 已对下载图片执行初检（见第 3 节与 `met_ceramic_quality_dedupe_report_2026-12-24.json`）；P2-08 标注（20 张校准、双人交叉校验、一致率 ≥90%）尚未执行，待 175 条 `needs_manual_review` 人工核验（队列 `manual_review_queue_2026-12-24.csv`）后按 `model/data/pipeline.py` 流程处理；核验前子类标签为候选标签，不得计入“已确认真实数据集”规模或作为子类 Top-1 评估数据。
3. 4 条下载失败（青花 `confirmed_candidate`）与 2 条超出目标未下载记录可按相同脚本重跑补齐；重跑会读取 `details` 缓存并复用已存在图片。
4. 刺绣（苏绣 150、湘绣 100）未在本目录处理，另由刺绣来源复测记录跟进；550 张总目标仍未达成，口径不降级。
5. 搜索每词最多取回 300 个 ID（`per_query_limit`），仅为可调上限；提高该值或追加查询可扩大候选池。
6. 图片为 `primaryImageSmall`（约 600 px 级），如后续训练需要更高分辨率可改用 `primary_image_url`（原始大图）按需下载。

## 6. 复现运行

仅依赖 Python 标准库，在仓库根目录执行：

```bash
python data/scripts/collect_met_ceramics.py \
  --limit-per-subclass 150 --max-details-per-subclass 600 \
  --per-query-limit 300 --request-interval 1.2 --workers 4
```

- 只采集一个子类追加 `--subclass blue_and_white` 或 `--subclass famille_rose`。
- 已有 `data/raw/met_ceramics/details` 缓存与 `images` 文件会被复用（状态记为 `downloaded_existing`），支持中断续跑。
- 输出目录默认 `data/met_open_access/`，原始目录默认 `data/raw/met_ceramics/`。

P2-06/P2-07 初检与人工核验队列（需 numpy、Pillow，与 `model/requirements.txt` 中的推理基础依赖一致）：

```bash
python -m data.scripts.check_met_ceramics_dataset
```
