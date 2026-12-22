# data

用于存放数据说明、数据采集与整理脚本、可提交的知识库文档元数据。原始数据、处理后数据与模型权重不入库。

## 目录约定

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `scripts/collect_ihchina_docs.py` | 中国非物质文化遗产网公开文章采集脚本（知识库文档） | 是 |
| `scripts/requirements.txt` | 知识库采集脚本依赖 | 是 |
| `knowledge/manifest.json` | 知识库文档元数据清单（标题、来源 URL、采集日期、字数、分类） | 是 |
| `seed/` | 市场静态种子数据集（人工整理，含来源链接与数据截止时间）；累计 130 条（batch1 31 条 + batch2 99 条）的字段、来源、构成与局限说明见 `seed/README.md` | 是 |
| `raw/` | 原始数据与中间产物 | 否（`.gitignore`） |
| `processed/` | 清洗、标注后的数据集与知识库正文 JSONL | 否（`.gitignore`） |

## 采集与使用约束

- 仅采集无需登录的公开页面，不绕过验证码、登录或反爬机制；默认每请求间隔不低于 1.2 秒，失败按指数退避重试。
- 原始数据、知识库正文与图片仅用于课程非商业研究，不对外发布数据库；引用时注明来源站点与链接。
- 知识库文档保留 `source_url` 与 `collected_at`，未使用需权限的学术数据库。

## 运行

```bash
pip install -r data/scripts/requirements.txt
# 知识库文档：元数据写入 data/knowledge/manifest.json，正文写入 data/processed/
python data/scripts/collect_ihchina_docs.py --max-docs 34 --max-general 14
```
