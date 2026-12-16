# data

用于存放数据说明、数据采集与整理脚本、可提交的知识库文档元数据。原始数据、处理后数据与模型权重不入库。

## 目录约定

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `scripts/collect_dpm.py` | 故宫博物院数字文物库小规模试采与断点续采脚本（Playwright） | 是 |
| `scripts/collect_ihchina_docs.py` | 中国非物质文化遗产网公开文章采集脚本（知识库文档） | 是 |
| `knowledge/manifest.json` | 知识库文档元数据清单（标题、来源 URL、采集日期、字数、分类） | 是 |
| `seed/` | 市场静态种子数据集（人工整理，含来源链接与数据截止时间） | 是 |
| `raw/` | 原始图片、试采元数据与断点文件 | 否（`.gitignore`） |
| `processed/` | 清洗、标注后的数据集与知识库正文 JSONL | 否（`.gitignore`） |

## 采集与使用约束

- 仅采集无需登录的公开页面，不绕过验证码、登录或反爬机制；单次请求间隔不小于 2 秒，失败按指数退避重试。
- 原始数据、知识库正文与图片仅用于课程非商业研究，不对外发布数据库；引用时注明来源站点与链接。
- 知识库文档保留 `source_url` 与 `collected_at`，未使用需权限的学术数据库。

## 运行

```bash
pip install -r data/scripts/requirements.txt
# 小规模试采：每子类 10 张，默认写入 data/raw/dpm_pilot（支持断点续采）
python data/scripts/collect_dpm.py --out data/raw/dpm_pilot --per-class 10
# 知识库文档：元数据写入 data/knowledge/manifest.json，正文写入 data/processed/
python data/scripts/collect_ihchina_docs.py --max-docs 34 --max-general 14
```

脚本依赖本机已安装的 Microsoft Edge（Playwright 通过 `--channel msedge` 驱动）；其他环境可用 `--channel chrome` 指定浏览器。
