# 青花分水技法专题短文（增量 3 篇，2026-12-28 晚，成员B 可选补充）

> 背景：2026-12-28 晚生产知识库扩至 81 篇（916 子块）后，苏绣、湘绣检索已命中专题文章，但“青花分水技法”仍无专门讲解工艺细节的文章（原有 14 篇青花新增为 Cleveland 英文馆藏说明）。按队长 12-28 晚建议补充 3 篇短文章，供增量导入。
> 性质：公开权威来源短文（政府网站/美术馆官网），仅用于课程实验内部知识库检索与学习，不对外分发；版权归原作者与原发布平台。正文不入 Git（本地 `data/processed/`，`.gitignore` 已忽略），可由 `data/scripts/collect_knowledge_fenshui_2026-12-28.py` 重新抓取复核。

## 1. 文件

| 文件 | 说明 |
| --- | --- |
| `data/scripts/collect_knowledge_fenshui_2026-12-28.py` | 采集脚本（景德镇市瓷局政府网页 + 江西工艺美术馆两篇；输出 docs/chunks 与 manifest） |
| `data/processed/knowledge_docs_fenshui_2026-12-28.jsonl` | 3 篇正文（本地 processed，不入 Git；1,876～2,222 字/篇） |
| `data/processed/knowledge_chunks_fenshui_2026-12-28.jsonl` | 17 个切片（`chunk_size=400`、`overlap=60`，doc_id 前缀 `kb-blue_and_white-…`；不入 Git） |
| `data/knowledge/supplement_fenshui_2026-12-28/manifest_fenshui_2026-12-28.json` | 元数据清单：doc_id、子类、来源 URL、作者/日期、字数、content_sha256、计数与文件 SHA-256 |
| `data/knowledge/supplement_fenshui_2026-12-28/chunks_manifest_fenshui_2026-12-28.json` | 切片统计（3 篇 / 17 块 / 跳过 0；陶瓷 17） |
| `tests/data/test_knowledge_fenshui.py` | 清单/来源/子类/切片离线测试（正文仅本地存在时校验） |

## 2. 来源与内容（3 篇，均专讲青花分水技法）

| doc_id | 标题 | 来源（权威性） | 发布/作者 | 字数 | 切片 |
| --- | --- | --- | --- | ---: | ---: |
| `kb-blue_and_white-4eb812fe` | 青花分水：瓷上水墨 清淡高雅 | 景德镇国家陶瓷文化传承创新试验区管理委员会办公室（市瓷局）政府网站 `tcsyq.jdz.gov.cn`（2016-11-08） | 2016-11-08 | 911 | 3 |
| `kb-blue_and_white-2daed0c6` | 青花分水技法的衍变 | 江西工艺美术馆官网 `jxgymsg.com` | 周秀丽，2012-07-13 | 2,222 | 8 |
| `kb-blue_and_white-bc139d14` | 浅谈传统青花分水技法 | 江西工艺美术馆官网 `jxgymsg.cn` | 2012-03-21 | 1,876 | 6 |

覆盖要点：分水的定义与“料分五色”（头浓/二浓/正浓/正淡/影淡）、鸡头笔/分水笔悬笔操作、平涂/深浅/接色/罩色/拓色等技法、元—明成化—清康熙的技法衍变（大笔拓涂→小笔拓涂→双勾分水→康熙料分五色）、王步“分水写意法”、勾线与分水的配料/运笔/收水等具体工序，可直接回答“青花分水技法有哪些特点/怎么操作/历史怎么演变”。

## 3. 增量入库（需生产执行权限：队长/成员A）

```bash
# 1) 切片已在本地生成；如重新抓取可复跑（需外网，正文可能随原网页更新）
python data/scripts/collect_knowledge_fenshui_2026-12-28.py

# 2) 向量化并 UPSERT 入库（A-ML-04 保原 chunk_id 增量 UPSERT；向量模型/版本需与库内一致 bge-base-zh-v1.5）
python data/scripts/index_knowledge_vectors.py \
  --chunks data/processed/knowledge_chunks_fenshui_2026-12-28.jsonl \
  --documents data/processed/knowledge_docs_fenshui_2026-12-28.jsonl \
  --out data/processed/knowledge_vectors_fenshui_2026-12-28.jsonl \
  --manifest data/knowledge/supplement_fenshui_2026-12-28/vectors_manifest_fenshui_2026-12-28.json \
  --embedding-url http://127.0.0.1:8101 \
  --database-url "$DATABASE_URL" \
  --verify-query "青花分水技法有哪些特点"
```

- 预期：父文档 81 → **84**（青花 14 → 17）；检索子块 916 → **933**（旧 916 个 chunk_id 不变）；新增 3 篇 `doc_type=technique`、`sub_type=blue_and_white` 100% 非空。
- 入库后建议抽检：`青花瓷分水技法有哪些特点` Top-5 是否命中这 3 篇；重跑 `scripts/eval_retrieval.py` 与 `TC-AC-05-02` 10 条相关性抽检（原 7/10 中 Q01 青花分水为 0 相关，预期改善）。

## 4. 局限（如实声明）

- 3 篇均为公开网页文章（政府网站/美术馆官网），非学术论文、非博物馆藏品档案；其中两篇发布于 2012 年，技法分类与历史分期以原文表述为准。
- 内容抓取时间为 2026-12-28；若原网页后续改版/删除，请以 manifest 中的 `content_sha256` 与本地 processed 文件为准，不静默替换。
- 仅补充“青花分水技法”单点缺口，不改变原有 81 篇结构与评测口径。
