# data

用于存放数据说明、数据采集与整理脚本、可提交的知识库文档元数据。原始数据、处理后数据与模型权重不入库。

## 目录约定

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `scripts/collect_ihchina_docs.py` | 中国非物质文化遗产网公开文章采集脚本（知识库文档） | 是 |
| `scripts/requirements.txt` | 知识库采集脚本依赖 | 是 |
| `knowledge/manifest.json` | 知识库文档元数据清单（标题、来源 URL、采集日期、字数、分类） | 是 |
| `knowledge/chunks_manifest_2026-12-24.json` | 知识库切片统计清单（31 篇 → 666 切片，含切片参数与生成文件 SHA-256，不含正文） | 是 |
| `scripts/build_knowledge_chunks.py` | 知识库文档切片与切片清单构建脚本（P2-11） | 是 |
| `seed/` | 市场静态种子数据集（人工整理，含来源链接与数据截止时间）；累计 130 条（batch1 31 条 + batch2 99 条）的字段、来源、构成与局限说明见 `seed/README.md` | 是 |
| `scripts/collect_met_ceramics.py` | Met Open Access 陶瓷候选采集脚本（P2-02/P2-03 合规替代来源，青花瓷/粉彩瓷；2026-12-24 E1 选型）；元数据与汇总写入 `met_open_access/`，图片与详情缓存写入 `raw/met_ceramics/` | 是 |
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

# Met Open Access 青花瓷/粉彩瓷候选（E1 选型，2026-12-24）：仅用标准库，图片另存 data/raw/met_ceramics/
python data/scripts/collect_met_ceramics.py --limit-per-subclass 150 --max-details-per-subclass 600 --per-query-limit 300 --request-interval 1.2
# 只采集一个子类可追加 --subclass blue_and_white 或 --subclass famille_rose
```
