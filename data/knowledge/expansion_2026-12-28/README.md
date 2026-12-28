# 知识库扩充包（2026-12-28，B-DT-10 / 90+ P0-5）

> 目标：把知识库从 31 篇扩充到 **81 篇**（+50），青花瓷 14 / 粉彩瓷 13 / 苏绣 12 / 湘绣 11（四子类各 ≥ 8），新文档 `sub_type` 完整率 100%，来源可回访、正文不入 Git。
> 性质：**已提交整改，待队长/成员A 复核并安排生产入库**（本机无生产 PostgreSQL/Embedding 服务访问权限，未写生产库）。

## 1. 文件

| 文件 | 说明 |
| --- | --- |
| `data/scripts/collect_knowledge_expansion_2026-12-28.py` | 采集脚本（Cleveland Open Access API + 公开文章清单；可重跑） |
| `data/processed/knowledge_docs_expansion_2026-12-28.jsonl` | 50 篇正文（本地 processed，不入 Git） |
| `data/knowledge/expansion_2026-12-28/manifest_expansion_2026-12-28.json` | 元数据清单：doc_id、子类、标题、来源 URL、许可、字数、内容 SHA-256、计数与跳过清单 |
| `data/processed/knowledge_chunks_expansion_2026-12-28.jsonl` | 250 个切片（本地 processed，不入 Git） |
| `data/knowledge/expansion_2026-12-28/chunks_manifest_expansion_2026-12-28.json` | 切片统计（50 篇 / 250 块 / 跳过 0；陶瓷 108、刺绣 142） |
| `tests/data/test_knowledge_expansion.py` | 清单/子类/来源/唯一性/切片的离线测试 |

## 2. 构成与质量

| 子类 | 新增 | 来源 | 说明 |
| --- | --- | --- | --- |
| `blue_and_white` 青花 | 14 | Cleveland Museum of Art Open Access（CC0 1.0）中国馆藏青花瓷藏品档案 | 英文馆藏描述 + 登记信息（年代/产地/工艺/尺寸/馆藏描述），每件为独立藏品（含成对器物的不同 accession） |
| `famille_rose` 粉彩 | 13 | 同上（粉彩瓷藏品档案） | 同上；含 1 组对瓶/对杯等不同 accession 条目 |
| `su_xiu` 苏绣 | 12 | 中国非物质文化遗产网项目页（3）、搜狐/收藏快讯/中华工艺美术网/苏州科技大学/网易/央视网等公开文章 | 含苏绣、无锡精微绣、常州乱针绣项目页与历史/针法/工艺/展览文章 |
| `xiang_xiu` 湘绣 | 11 | 中国非物质文化遗产网、科普中国、星辰在线、新浪财经/新闻、搜狐、新湖南、长沙县政府等 | 含湘绣项目页、鬅毛针、狮虎题材、刘爱云/李艳、沙坪湘绣、传承创新等 |

- 新文档 `sub_type` 50/50 非空（完整率 100%），`doc_id` 全局唯一；正文长度 500～7,835 字（最短 507，中位数约 1,200）。
- 采集/清洗规则：过滤导航/版权/推荐等噪声段；去除 `script/style/nav/footer`；正文过短（<500 字）、与目标子类主题词命中不足、正文重复的候选剔除并记入 manifest `skipped`（共 51 条，含 Cleveland 非中国/非 CC0/描述过短 24 条与网页过短/主题不符/重复 27 条）。
- 许可：Cleveland Open Access 为 CC0 1.0；公开文章仅用于课程实验内部知识库检索与学习，不对外分发，版权归原作者与平台，manifest 逐条保留来源 URL 与许可说明。**按队长确认的数据合规结论归档，不用于公开再分发。**

## 3. 入库步骤（需生产执行权限：队长/成员A）

```bash
# 1) 在本机或 ECS 生成切片（已生成，可复跑校验）
python data/scripts/build_knowledge_chunks.py \
  --input data/processed/knowledge_docs_expansion_2026-12-28.jsonl \
  --output data/processed/knowledge_chunks_expansion_2026-12-28.jsonl \
  --manifest data/knowledge/expansion_2026-12-28/chunks_manifest_expansion_2026-12-28.json

# 2) 向量化并 UPSERT 入库（A-ML-04 已保证保原 chunk_id 的增量 UPSERT；请先核对 embedding 模型/版本与库内一致）
python data/scripts/index_knowledge_vectors.py \
  --chunks data/processed/knowledge_chunks_expansion_2026-12-28.jsonl \
  --documents data/processed/knowledge_docs_expansion_2026-12-28.jsonl \
  --out data/processed/knowledge_vectors_expansion_2026-12-28.jsonl \
  --manifest data/knowledge/expansion_2026-12-28/vectors_manifest_expansion_2026-12-28.json \
  --embedding-url http://127.0.0.1:8101 \
  --database-url "$DATABASE_URL" \
  --verify-query "湘绣的鬅毛针有什么特点"
```

- 入库后验收 SQL：`SELECT craft_type, sub_type, count(*) FROM knowledge_docs WHERE parent_doc_id IS NULL GROUP BY 1,2;` 预期总数 **81**（原 31 + 新 50），青花 14+/粉彩 13+/苏绣 12+/湘绣 11+；`SELECT count(*) FROM knowledge_docs WHERE parent_doc_id IS NULL AND sub_type IS NULL;` 原 31 篇中仍有 17 篇历史 general/ceramic 文档为 null，**本次 50 篇新增 100% 非空**（旧文档是否重标待队长/A 决定，不擅自改历史数据）。
- 向量模型版本前置：入库脚本会校验现有库向量模型/版本与本次一致（不一致时明确报错，不静默混空间）；若新库请先确认 BGE 服务为 `BAAI/bge-base-zh-v1.5`。

## 4. 局限（如实声明）

- 克利夫兰藏品描述为英文原文，BGE 中文查询对英文档案的跨语言召回可能弱于中文文档；建议检索评测时单列中英文来源命中情况（见 `docs/testing/evidence/retrieval-eval-2026-12-28/`）。
- 公开文章为第三方平台页面，未来可能改版/失效；manifest 保留 URL 与内容哈希，若抓取失败脚本记入 `skipped` 不中断。
- 本机未连接生产 PostgreSQL / BGE 服务，**生产入库与入库后检索回归尚未执行**（需队长提供执行窗口或代为运行上述命令并回填证据）。
