# 市场静态种子数据

> 清单定位：人工逐条摘录、来源可回访的价格样本，用于市场匹配的静态基线，**不是实时行情**。
> 规模：**累计 130 条**（batch1 31 条 + batch2 99 条），满足全量目标（≥100 条，陶瓷、刺绣各 ≥50 条），覆盖青花瓷、粉彩瓷、苏绣、湘绣四个子类。
> 状态：已达成数量下限；样本构成与代表性局限见 §3.2，使用前请阅读。

## 1. 文件

| 文件 | 说明 |
|------|------|
| `market_seed_data_batch1.jsonl` | 首批 31 条（2026-12-20 整理，`collected_at=2026-12-20`） |
| `market_seed_data_batch1_sources.csv` | 首批 31 条的来源明细：拍品名称、价格依据、样本信息日期与核验方式 |
| `market_seed_data_batch2.jsonl` | 第二批 99 条（2026-12-21 整理，`collected_at=2026-12-21`） |
| `market_seed_data_batch2_sources.csv` | 第二批 99 条的来源明细（字段同首批，`batch_no` 续编为 32–130） |

JSONL 每行一个对象，两批字段与顺序完全一致，导入时合并两个文件即可；字段与 `market_seed_data` 表列一致（不含自增 `id` 与 `created_at`）。编码 UTF-8（无 BOM），换行 LF。

## 2. 字段说明

| 字段 | 类型 | 说明 |
|------|------|------|
| `craft_type` | string | 工艺大类：`ceramic` / `embroidery` |
| `sub_type` | string | 子类编码：`blue_and_white` / `famille_rose` / `su_xiu` / `xiang_xiu` |
| `style_tag` | string | 风格标签编码（陶瓷：`traditional_pattern`、`artistic_innovation` 等；刺绣：`traditional_theme`、`modern_theme`、`freehand_abstract`、`realistic_delicate` 等），据拍品名称人工粗分 |
| `price_min` | number | 样本价格区间下限（元，人民币） |
| `price_max` | number | 样本价格区间上限（元，人民币），满足 `price_max >= price_min >= 0` |
| `channel` | string | 渠道，本数据集均为 `auction` |
| `source_url` | string | 可公开访问的来源页面，非空，长度 ≤500 |
| `collected_at` | date | 实际人工摘录日期（batch1 为 2026-12-20，batch2 为 2026-12-21） |
| `data_deadline` | date | 样本数据截止日期 `2026-12-14`；样本的拍卖/估价信息日期均不晚于该日期，满足 `data_deadline <= collected_at` |

## 3. 覆盖情况

### 3.1 子类计数（累计 130 条）

| 子类 | 编码 | batch1 | batch2 | 累计 |
|------|------|--------|--------|------|
| 青花瓷 | `blue_and_white` | 10 | 15 | 25 |
| 粉彩瓷 | `famille_rose` | 10 | 15 | 25 |
| 苏绣 | `su_xiu` | 8 | 67 | 75 |
| 湘绣 | `xiang_xiu` | 3 | 2 | 5 |
| **合计** | | **31** | **99** | **130** |

- 陶瓷合计 **50** 条（≥50 达标），刺绣合计 **80** 条（≥50 达标），总量 130 条（≥100 达标），四子类均有覆盖。

### 3.2 样本构成与代表性局限（如实说明）

| 价格依据 | batch1 | batch2 | 累计 | 说明 |
|----------|--------|--------|------|------|
| 成交（起拍价→成交价/落槌价） | 28 | 36 | 64 | 陶瓷 50 条全部为已成交拍品 |
| 流拍（起拍价=结拍价） | 1 | 62 | 63 | 全部为刺绣（苏绣 62、湘绣 1） |
| 拍卖估价区间 | 2 | 1 | 3 | 全部为湘绣（成交价未公开/需登录，未采集） |

- 刺绣 80 条中，成交价样本 14 条（苏绣 13、湘绣 1），其余为流拍起拍价（63 条）或拍卖估价（3 条）；苏绣新增样本主要来自 2718、5433、309 三个专场，其中 2718、309 的拍品详情页已失效，价格以专场页展示为准。
- **局限**：刺绣公开成交记录稀少，数量下限虽已达成，但价格代表性弱于陶瓷；使用时不应把流拍起拍价等同于市场成交价，报告中建议说明该构成。
- 未以泛中国刺绣或其他绣种冒充苏绣/湘绣；2718 专场中的「西阵织木柄包」已剔除，其余 19 件均为苏绣。

## 4. 价格与日期口径

- **已成交拍品**：`price_min` 取起拍价、`price_max` 取成交价（雅昌得藏）或落槌价（孔网艺拍），均为页面标示的人民币数值。
- **流拍拍品**：`price_min = price_max = 起拍价`（与详情页/专场页标示的结拍价一致），在 CSV 的 `price_basis` 中注明；309 专场中个别拍品「当前价」高于起拍价（最高出价未达保留价），仍按起拍价记并在 CSV 注明。
- **拍卖估价**：`price_min` / `price_max` 取估价下限/上限（雅昌拍卖结果页；民国湘绣四君子四条屏取页面折算的 RMB 7,553–10,071）；成交价需登录或未提供，未采集、未推测。
- **样本信息日期**：拍卖或结拍日期，写入 CSV 的 `info_date`，全部落在 2016-06-25 至 2026-10-15 之间，不晚于 `data_deadline`（2026-12-14）；`collected_at` 为实际摘录日期。
- **`style_tag`**：依据拍品名称（如「青花云龙纹」「粉彩九桃」「写意花鸟」「梅兰竹菊」）与页面描述人工粗分，仅作匹配标签，不替代专家鉴定。

## 5. 来源与核验

- 来源均为无需登录即可访问的公开页面（雅昌得藏拍品详情页/专场页、雅昌拍卖结果页、孔网艺拍专场页），仅人工查阅与摘录，未批量爬取、未绕过验证码或登录、未下载图片。
- 逐条核验方式：
  - 雅昌得藏 `goodsdetail` 详情页可回访：75 条（逐页核对标题与结拍价；batch2 陶瓷 30 条与专场 5433 的 22 条均与接口数据一致）。
  - 雅昌得藏专场页 `showspecial/<id>`（详情页返回「商品信息异常」时改引专场页）：50 条（专场 309 全部 30 条、2718 全部 19 条、5433 的 1 条）；专场页由脚本加载拍品列表，浏览器可正常查看。
  - 孔网艺拍专场页：2 条（苏绣 1、湘绣 1，落槌价/起拍价/结束时间见 CSV）。
  - 雅昌拍卖结果页：3 条（湘绣，页面可核对名称、估价、拍卖日期、拍卖公司与专场）。
- 所有记录的拍品名称、价格依据与信息日期见对应批次的 `*_sources.csv`。

## 6. 使用限制

- 仅用于课程非商业研究与演示；引用时注明来源站点与链接。
- 价格单位为人民币元；页面展示口径（起拍价/成交价/落槌价/估价）以 CSV 为准。
- 本数据集为人工摘录样本，不代表市场总体，不可当作实时价格或投资依据。

## 7. v2 语义补全版（2026-12-28，B-DT-08/09 数据侧整改）

> 本版**不新增样本**（仍为 130 条），只对既有 130 条补齐价格语义与来源粒度字段；目标规模（≥240 条、四子类各 ≥50 且真实成交各 ≥20、10 个风格编码各 ≥5）**尚未达成**，须真实补采，禁止伪造凑数。

- 文件：
  - `market_seed_data_v2_2026-12-28.jsonl`（130 条，在 v1 字段基础上新增 `price_basis`、`sale_status`、`price_note`、`price_interval_flag`、`source_granularity`、`source_quality_weight`、`title`、`info_date`、`raw_price_basis`、`verification`；保留原导入字段 `craft_type`/`sub_type`/`style_tag`/`price_min`/`price_max`/`channel`/`source_url`/`collected_at`/`data_deadline` 不变）
  - `market_seed_data_v2_2026-12-28_sources.csv`（同字段逐条明细）
  - `market_seed_v2_manifest_2026-12-28.json`（计数统计、唯一性、文件 SHA-256、未完成项）
  - 生成脚本：`data/scripts/build_market_seed_v2.py`；校验测试：`tests/data/test_market_seed_v2.py`

### 7.1 价格语义（B-DT-08）

| `price_basis` | `sale_status` | 条数 | 含义与统计口径 |
| --- | --- | --- | --- |
| `transaction` | `sold` | 64 | 真实成交（`price_min` 起拍价、`price_max` 落槌/成交价；含 1 条单点成交 `price_min=price_max=400`） |
| `unsold_starting_bid` | `unsold` | 63 | 流拍，仅记录起拍价（`price_min=price_max`），**不是成交价，不得计入成交价中位数/分位数** |
| `estimate` | `unknown` | 3 | 拍卖估价区间，非成交价，单独列示 |

- 分工艺：陶瓷 50 条全部为 `transaction`（青花 25、粉彩 25）；刺绣 80 条中 `transaction` 14（苏绣 13、湘绣 1）、`unsold_starting_bid` 63（全部苏绣）、`estimate` 3（湘绣）。**任何趋势/定价统计必须按 `price_basis='transaction'` 过滤成交价样本**，流拍起拍价与估价仅作单列参考；该过滤逻辑属后端 A 侧改动，需协同。

### 7.2 来源粒度与异常区间（B-DT-09）

- `source_granularity`：`lot_page` 81 条（单拍品详情/结果页，权重 1.0）；`special_list_page` 49 条（`showspecial/309` 30 条、`showspecial/2718` 19 条，未定位到单拍品详情页，权重 0.5，`price_note` 已注明）。
- `price_interval_flag`：`wide_gt_10x` 1 条（batch 39，青花，200~5700，28.5 倍），已写明系起拍价与估价/成交价口径拼合，仅作宽范围参考；`single_point_transaction` 1 条（落槌价 400 单点成交）。
- 专业局限：49 条专场列表页来源未伪造具体拍品链接，需后续补采时替换为可定位单拍品页；20 条 URL 浏览器抽查待复核人执行。

### 7.3 未完成项（如实声明）

- 总量仍 130 条（目标 ≥240）；子类失衡：湘绣仅 5 条（目标 ≥50，成交 1/20）、苏绣成交 13（目标 ≥20）、10 个风格编码仅覆盖 6 个（缺 青花/粉彩的 `modern_minimalist`/`antique_replica`/`functional_ware`，刺绣 `double_sided`）。
- 以上须 B 本人在遵守 `data_deadline <= collected_at` 与来源可核验前提下真实补采；本版仅完成语义字段与来源粒度整改，不将“已完成语义补全”表述为“扩充达标”。

## 8. v3 扩量版（261 条，2026-12-28，90+ P0-5）

- 文件：`market_seed_data_v3_2026-12-28.jsonl` / `market_seed_data_v3_2026-12-28_sources.csv` / `market_seed_v3_manifest_2026-12-28.json`
- 来源：在 v2 130 条基础上新增 **batch3 131 条**（`market_seed_data_batch3_2026-12-28.jsonl`，由 `collect_market_seed_batch3_2026-12-28.py` 从雅昌得藏 12 个公开专场接口补采，全部为旧种子未收录拍品，info_date 取专场拍卖日期且 ≤2026-12-14）：
  - 青花 +35 → 60（成交 25）、粉彩 +46 → 71（成交 28）、苏绣 +50 → 125（成交 23）、湘绣 +0 → 5（成交 1）。
- 达标情况（manifest `checks`）：总量 261 **≥240 达标**；青花/粉彩/苏绣各 ≥50 且成交各 ≥20 **达标**；**湘绣 5 条（缺 45、成交缺 19）未达标**；10 风格中 8 个 ≥5（`functional_ware` 34、`double_sided` 7、`artistic_innovation` 12、`realistic_delicate` 5、`freehand_abstract` 9、`traditional_pattern` 85、`traditional_theme` 88、`modern_theme` 21），**`antique_replica` 与 `modern_minimalist` 真实拍品 0 条未达标**——均如实写入 manifest `gaps`，未伪造凑数。
- 买家档案扩充种子：`buyer_profiles_expansion_2026-12-28.jsonl`（30 个：brand/platform/collector/designer/other 各 6；兴趣覆盖陶瓷 10/刺绣 10/两者 10；预算 300～50,000 元）；初始化脚本 `data/scripts/seed_buyer_profiles_expansion.py`（`--dry-run` 可离线校验；正式执行需 `DATABASE_URL + TEST_DATA_PASSWORD`，幂等且不改既有账号密码），**生产入库待队长/A 执行**。

## 9. v4 补充版（316 条，2026-12-28 晚，孔网艺拍真实补采）

- 文件：`market_seed_data_v4_2026-12-28.jsonl` / `market_seed_data_v4_2026-12-28_sources.csv` / `market_seed_v4_manifest_2026-12-28.json`；v3 冻结保留不再改。
- 来源：在 v3 261 条基础上新增 **batch4 55 条**（`collect_market_seed_batch4_kongpm_2026-12-28.py`，孔网艺拍公开拍品检索接口 `frame?keyword=` + `item/search/list/yp_search`）：
  - 湘绣：关键词「湘绣」命中 31 条，只收录可确定价格口径的 **13 条**（成交 7：分别为落槌价或起拍价-落槌价；流拍 6：仅起拍价 `起拍价=结拍价（流拍）`）；**排除**线下拍结果未公开 10 条、画稿/织锦 5 条（非绣品）、已收录 1 条、无价格 2 条。湘绣累计 **18 条（成交 8）**。
  - 青花 +22 → 82、粉彩 +20 → 91：检索「仿古/仿乾隆/仿康熙/仿明/仿雍正 + 青花/粉彩」89 条候选，剔除无仿古线索 11 条、口径不明 20 条、非瓷（安徽泾县四尺宣纸等）16 条，新增 **`antique_replica` 42 条**。
- 达标情况（manifest `checks`）：总量 **316 ≥240**；青花 82 / 粉彩 91 / 苏绣 125 各 ≥50 且成交 45/44/23 ≥20 达标；**湘绣 18 条（成交 8）仍缺 32/12 未达标**；10 风格中 9 个 ≥5（`antique_replica` 42、`functional_ware` 34、`artistic_innovation` 12、`realistic_delicate` 9、`freehand_abstract` 10、`double_sided` 7、`traditional_pattern` 85、`traditional_theme` 96、`modern_theme` 21），**`modern_minimalist` 仍 0 条未达标**——均如实写入 manifest `gaps`，未伪造凑数。
