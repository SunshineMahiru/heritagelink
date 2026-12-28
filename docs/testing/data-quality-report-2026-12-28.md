# 数据质量报告（自动生成，2026-12-28）

> 生成脚本：`scripts/build_data_quality_report.py`（数字均来自 `docs/testing/data-quality-report-2026-12-28.json`，禁止手改）
> 备注：本报告如实列出达标与未达标项；v4（0.8148）仅作 v2 口径历史结果，不代表 v3 达标。
> 人工勘误注记（2026-12-28 队长补充，不改动下列自动表数值）：脚本内嵌的部分状态提示文案未随当晚操作刷新——实际生产买家档案已扩至 37 个（匹配生成闭环 `total=37`）、v3 重训（v5）已执行并上线、生产知识库已由 81 篇扩至 **84 父文档 / 933 向量块**，上述事项已完成，以生产实测为准。

## 1. 图像数据集（v3）

| 指标 | 值 |
| --- | --- |
| 版本 / 总量 | dataset-2026-12-28 / **550** 张 |
| 子类 | {'blue_and_white': 150, 'famille_rose': 150, 'su_xiu': 150, 'xiang_xiu': 100} |
| 划分 | {'train': 388, 'validation': 81, 'test': 81} |
| 来源 | {'met_open_access': 121, 'web_search': 429} |
| v3 排除清单 | **40** 条：{'imitation_or_material_unverifiable': 7, 'met_boundary_non_pure_blue_and_white': 30, 'met_mislabel_metal_object': 1, 'suspect_mislabel_su_xiu': 1, 'weak_source_evidence': 1}（v2 划分：{'test': 4, 'train': 30, 'validation': 6}） |
| v3 补足 | **40** 条：{'blue_and_white': 31, 'su_xiu': 3, 'xiang_xiu': 6} |
| 演示 CC0 白名单 | **121** 张：{'blue_and_white': 82, 'famille_rose': 39} |
| 稀有风格（<5 张） | {'antique_replica': 3, 'artistic_innovation': 2, 'modern_minimalist': 1} |

## 2. 标注与一致率（如实披露未达标）

| 项 | 结果 | 目标 | 达标 |
| --- | --- | --- | --- |
| v2 抽样 40 张子类严格一致 | 62.5%（κ=0.528） | ≥90% | 否 |
| v1 校准 20 张子类严格一致 | 75.0% | ≥90% | 否 |
| 风格多标签集合完全一致 | 78.9%（陶瓷 90.3%、刺绣 65.2%） | ≥90% | 否 |
| G-01/G-02 共签 | B 已签权威共签文件，C 待签（私有仓 P2-08-G01-G02-共签确认-2026-12-27.md） | 双方同文件签署 | 待 C |

- 校准集实际剔除 7 张（K01/K03/K04/K08/K09/K13/K20），留存 11/13=84.6%；Met 175 行人工筛选 = 通过 35 / 拒绝 140（173 唯一 object_id），非双人交叉核验。

## 3. 知识库

| 项 | 值 |
| --- | --- |
| 既有文档 | 31 篇 |
| 本次新增 | **50** 篇（青花 14 / 粉彩 13 / 苏绣 12 / 湘绣 11） |
| 入库后预期总量 | **81** 篇（目标 ≥60，冲 80） |
| 新文档 sub_type 完整率 | 100.0% |
| 新增切片 | 250 块（跳过 0） |
| 生产入库 | **已导入 81 篇 / 916 子块**（2026-12-28 晚队长执行；旧 666 子块 ID 不变，bge-base-zh-v1.5）；青花分水 3 篇/17 块补文已备好，待增量导入至 84 篇/933 块 |

## 4. 市场种子与买家档案

| 项 | 值 |
| --- | --- |
| 市场种子总量 | **316** 条（v2 130 + batch3 131 + batch4 **55**；版本 market-seed-v4-2026-12-28） |
| 子类分布 | {'blue_and_white': 82, 'famille_rose': 91, 'su_xiu': 125, 'xiang_xiu': 18} |
| 真实成交子类分布 | {'blue_and_white': 45, 'famille_rose': 44, 'su_xiu': 23, 'xiang_xiu': 8} |
| 价格语义 | {'estimate': 3, 'transaction': 120, 'unsold_starting_bid': 193} |
| 目标检查 | {'total_ge_240': True, 'blue_and_white_ge_50': True, 'famille_rose_ge_50': True, 'su_xiu_ge_50': True, 'xiang_xiu_ge_50': False, 'all_transactions_ge_20': False, 'all_styles_ge_5': False} |
| 缺口 | 湘绣总数缺 32、成交缺 12；风格 <5：['modern_minimalist'] |
| 买家档案种子 | **30** 个（{'brand': 6, 'collector': 6, 'designer': 6, 'other': 6, 'platform': 6}；预算与兴趣覆盖见 JSON），生产入库待执行 |

## 5. 评测与性能证据

| 评测 | 结果 | 阈值 | 达标 |
| --- | --- | --- | --- |
| 检索 Hit@5 / MRR（生产 31 篇、30 query） | 1.0 / 0.9361 | ≥0.90 / ≥0.80 | 是（扩库后需重跑） |
| 核心读接口 P95 最大值（5 接口×12 样本） | 289.163 ms，错误 0 | ≤500ms、错误率 <0.5% | 是 |

- 复跑命令：`python scripts/eval_retrieval.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --password-env HERITAGELINK_EVAL_PASSWORD --queries data/knowledge/eval/eval_queries_2026-12-28.jsonl --out <out.json> --insecure`；`python tests/performance/bench_read_endpoints.py --base-url https://8.166.120.59 --username td_inheritor_ceramic --samples 12 --out <out.json> --insecure`。

## 6. 未达标与待闭环（如实声明）

1. P2-08 子类一致率 62.5%/75.0% 与风格 78.9% 未达 90%（整体），共签待 C，教师口径待队长上报；不改分数。
2. 已知局限：湘绣样本偏少（18 条，成交 8），距 ≥50 条/成交 ≥20 仍缺 32/12；antique_replica 已由 batch4 补至 42 条，modern_minimalist 仍 0 条；孔网艺拍「湘绣」检索仅 31 条且可确定价格口径 13 条，未伪造凑数；代码统计门槛 5 条，湘绣 8 条成交已可正常显示趋势页。
3. 知识库 81 篇/916 子块已由队长 2026-12-28 晚正式导入生产（旧 666 子块 ID 100% 不变、同 bge-base-zh-v1.5；苏绣/湘绣检索恢复）；青花分水技法仍缺专题文章，已补 3 篇权威短文/17 块（`data/knowledge/supplement_fenshui_2026-12-28/`）待增量导入至 84 篇/933 块；旧 31 篇中 17 篇 sub_type 仍为 null。
4. 买家档案 30 个种子与初始化脚本已就绪，生产库执行待队长/A 迁移窗口；生产 `market_matches` 非空复核待 A-BE-01 部署。
5. v3 数据重训/子类指标（Top-1 ≥85%、刺绣 ≥75%、湘绣召回 ≥70%、ECE ≤0.08）待成员A执行；v4 0.8148 仍仅作 v2 口径历史结果。
6. 10 条检索相关性抽检（TC-AC-05-02）：成员C 已于 2026-12-28 独立盲评完成，逐行 33/50=66.0%（P@5=0.66）、查询级至少 1 条相关 7/10（未达 ≥8 阈值），与 B 初判查询级 Top-1 一致 9/10（分歧 Q02）；知识库扩至 81 篇后需复评，TC-AC-05-05 提示注入专测未单独留证。
7. 数据合规按队长结论归档，不再花时间整改。
