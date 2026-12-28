# data

用于存放数据说明、数据采集与整理脚本、可提交的知识库文档元数据。原始数据、处理后数据与模型权重不入库。

## 目录约定

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `scripts/collect_ihchina_docs.py` | 中国非物质文化遗产网公开文章采集脚本（知识库文档） | 是 |
| `scripts/requirements.txt` | 知识库采集脚本依赖 | 是 |
| `knowledge/manifest.json` | 知识库文档元数据清单（标题、来源 URL、采集日期、字数、分类） | 是 |
| `knowledge/chunks_manifest_2026-12-24.json` | 知识库切片统计清单（31 篇 → 666 切片，含切片参数与生成文件 SHA-256，不含正文） | 是 |
| `knowledge/vectors_manifest_2026-12-25.json` | 知识库 BGE 向量化与 PgVector 落库清单（666 切片、768 维、模型版本、输出 SHA-256、落库与检索自检结果；不含正文） | 是 |
| `scripts/build_knowledge_chunks.py` | 知识库文档切片与切片清单构建脚本（P2-11） | 是 |
| `seed/` | 市场静态种子数据集（人工整理，含来源链接与数据截止时间）；累计 130 条（batch1 31 条 + batch2 99 条）的字段、来源、构成与局限说明见 `seed/README.md` | 是 |
| `scripts/collect_met_ceramics.py` | Met Open Access 陶瓷候选采集脚本（P2-02/P2-03 合规替代来源，青花瓷/粉彩瓷；2026-12-24 E1 选型）；元数据与汇总写入 `met_open_access/`，图片与详情缓存写入 `raw/met_ceramics/` | 是 |
| `scripts/review_met_ceramics.py` | Met 陶瓷候选待人工核验队列（175 条）的看图 + 元数据复核脚本（P2-08），输出 `met_open_access/manual_review_result_2026-12-25.csv` 与汇总 | 是 |
| `scripts/collect_web_images.py` | 公开网页图片补采（Bing 图片公开搜索；P2-03 刺绣与 P2-02 陶瓷缺口；原表述“组长会议同意”已废止，统一口径为“权利人授权未获取，仅用于课程实验内部训练与评估（待教师确认备案）”） | 是 |
| `scripts/collect_360_images.py` | 公开网页图片补采（360 图片公开搜索；同上） | 是 |
| `scripts/build_dataset_release.py` | 合并 Met 审核结果与网页补采、质量过滤/dHash 去重、补足至 550 张并生成分层划分与发布包（P2-02/03/06~09） | 是 |
| `scripts/init_test_data.py` | 测试数据初始化脚本（TD-01/02/03/10：传承人/买家/对照账号与种子意向，需已迁移的真实 PostgreSQL 与 `TEST_DATA_PASSWORD` 环境变量；本机无 PG 未执行） | 是 |
| `web_sources/` | 公开网页图片补采清单（来源页面/图片 URL、sha256、检索词，2026-12-25） | 是 |
| `releases/2026-12-25/` | 550 张数据集发布包元数据（annotations/train/validation/test、manifest、label_provenance、校准/一致率、增强摘要、备份信息；图片不入库） | 是 |
| `scripts/build_dataset_release_v2.py` | 2026-12-26 发布包构建脚本（按人工复核结论清洗网页 398 张子类标签、候选池补足 93 张、写入 550 张风格标签并重新分层划分） | 是 |
| `releases/2026-12-26/` | 550 张数据集发布包 v2（网页标签人工复核审计 `web_label_review_2026-12-26.csv`、风格标签 `style_tags_2026-12-26.csv`、annotations/划分/manifest/label_provenance/SHA256SUMS；图片不入库） | 是 |
| `met_open_access/` | Met Open Access 青花瓷/粉彩瓷候选元数据清单、来源表与汇总（不含图片；`collected_at=2026-12-24`） | 是 |
| `raw/met_ceramics/` | Met 候选图片下载与对象详情缓存 | 否（`.gitignore`） |
| `raw/` | 原始数据与中间产物 | 否（`.gitignore`） |
| `processed/` | 清洗、标注后的数据集与知识库正文 JSONL | 否（`.gitignore`） |

## 采集与使用约束

- 仅采集无需登录的公开页面，不绕过验证码、登录或反爬机制；默认每请求间隔不低于 1.2 秒，失败按指数退避重试。
- 原始数据、知识库正文与图片仅用于课程非商业研究，不对外发布数据库；引用时注明来源站点与链接。
- 知识库文档保留 `source_url` 与 `collected_at`，未使用需权限的学术数据库。
- Met Open Access 采集（2026-12-24 起）：仅取 `isPublicDomain=true`（CC0）对象并保留 `source_url`、`credit_line` 与 `license`；全局请求间隔默认 1.2 秒；原始图片与详情缓存写入 `raw/met_ceramics/`，不提交 Git。

## 运行

```bash
pip install -r data/scripts/requirements.txt
# 知识库文档：元数据写入 data/knowledge/manifest.json，正文写入 data/processed/
python data/scripts/collect_ihchina_docs.py --max-docs 34 --max-general 14

# 知识库切片（P2-11）：读取 data/processed/knowledge_docs_*.jsonl，输出切片与统计清单（不入库正文）
python data/scripts/build_knowledge_chunks.py \
  --input data/processed/knowledge_docs_2026-12-16.jsonl \
  --output data/processed/knowledge_chunks_2026-12-24.jsonl \
  --manifest data/processed/knowledge_chunks_manifest_2026-12-24.json
# 需要本地 BGE 向量时追加 --embed bge（需自行安装 sentence-transformers 与模型权重，未安装会明确报错）

# P2-11 Embedding 服务与 PgVector 向量化（2026-12-25）：
# 1) 启动独立服务：EMBEDDING_MODEL=BAAI/bge-base-zh-v1.5 EMBEDDING_API_TOKEN=... python -m model.embedding
# 2) 分批向量化并写入 PostgreSQL/PgVector（需已执行 alembic upgrade head）：
python data/scripts/index_knowledge_vectors.py \
  --chunks data/processed/knowledge_chunks_2026-12-25.jsonl \
  --documents data/processed/knowledge_docs_2026-12-16.jsonl \
  --out data/processed/knowledge_vectors_2026-12-25.jsonl \
  --manifest data/knowledge/vectors_manifest_2026-12-25.json \
  --embedding-url http://127.0.0.1:8101 --api-token "$EMBEDDING_API_TOKEN" \
  --database-url "$DATABASE_URL" --verify-query "青花瓷分水技法"

# Met Open Access 青花瓷/粉彩瓷候选（E1 选型，2026-12-24）：仅用标准库，图片另存 data/raw/met_ceramics/
python data/scripts/collect_met_ceramics.py --limit-per-subclass 150 --max-details-per-subclass 600 --per-query-limit 300 --request-interval 1.2
# 只采集一个子类可追加 --subclass blue_and_white 或 --subclass famille_rose
```

# 2026-12-26 数据发布 v2（网页标签人工清洗 + 风格标签，取代 2026-12-25 作为训练输入）：
python data/scripts/build_dataset_release_v2.py --release-date 2026-12-26
pytest tests/data/test_dataset_release_v2.py -q

# 2026-12-25 数据发布（P2-02/P2-03/P2-06~P2-10）：
# 1) 人工核验：python data/scripts/review_met_ceramics.py
# 2) 网页补采（可选重跑，需联网）：python data/scripts/collect_360_images.py --group ceramic --subtypes blue_and_white famille_rose --target 230
# 3) 构建发布包：python data/scripts/build_dataset_release.py --release-date 2026-12-25
# 4) 一致性测试：pytest tests/data/test_dataset_release.py -q
# 说明：原始图片在 data/raw/（不入库），双份备份与 SHA-256 见 data/releases/2026-12-25/backup_info.json
