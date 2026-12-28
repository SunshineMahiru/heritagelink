#!/usr/bin/env python3
"""知识库定量扩充采集脚本（B-DT-10 冲刺 90+ P0-5；2026-12-28）。

目标：为知识库补充真实、可追溯的公开资料，使父文档总量 ≥ 60（目标 80+），
青花瓷 / 粉彩瓷 / 苏绣 / 湘绣四个子类各 ≥ 8 篇且新文档 sub_type 完整率 100%。

来源：
1. 克利夫兰艺术博物馆 Open Access API（CC0 1.0）：中国青花瓷器、粉彩瓷器藏品档案；
2. 中国非物质文化遗产网项目页、政府/主流媒体/科普中国等公开文章（苏绣、湘绣）。

输出：
- 正文 JSONL：data/processed/knowledge_docs_expansion_2026-12-28.jsonl（不入 Git，沿用“正文不入库”约定）
- 元数据清单：data/knowledge/expansion_2026-12-28/manifest_expansion_2026-12-28.json（入 Git）
- 复核记录：data/knowledge/expansion_2026-12-28/review_notes_expansion_2026-12-28.md（入 Git）

用法（仓库根目录）：
  python data/scripts/collect_knowledge_expansion_2026-12-28.py
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

REPO = Path(__file__).resolve().parents[2]
OUT_DOCS = REPO / "data/processed/knowledge_docs_expansion_2026-12-28.jsonl"
OUT_DIR = REPO / "data/knowledge/expansion_2026-12-28"
DATE = "2026-12-28"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
CLEVELAND_API = "https://openaccess-api.clevelandart.org/api/artworks/"

# 苏绣/湘绣公开文章清单（按可靠性优先；全部为可公开访问页面）
WEB_SOURCES: dict[str, list[tuple[str, str]]] = {
    "su_xiu": [
        ("https://www.ihchina.cn/project_details/13978/", "苏绣 - 中国非物质文化遗产网"),
        ("https://www.ihchina.cn/project_details/13979", "苏绣（无锡精微绣） - 中国非物质文化遗产网"),
        ("https://www.ihchina.cn/project_details/23716/", "苏绣（常州乱针绣） - 中国非物质文化遗产网"),
        ("https://www.sohu.com/a/433593553_660552", "中国非物质文化遗产——苏绣"),
        ("https://www.sohu.com/a/130700523_618259", "文化之旅：苏绣的发展及其历史"),
        ("https://history.sohu.com/a/822785495_121119385", "苏绣历史沿革和工艺"),
        ("https://www.sctx.com/sckx/36510.html", "苏绣的发展历史，历经两千余年"),
        ("https://www.zhyw.net/a/wenrenzatan/2020/12/31/178707.html", "苏绣的特点是什么：针法精细、色彩雅致"),
        ("https://www.6xiu.com/e/wap/show.php?bclassid=208&cid=15&classid=15&cpage=0&id=1310&style=0", "苏绣针法介绍"),
        ("https://jwxjy.usts.edu.cn/info/1064/2385.htm", "严建芳大师苏绣作品艺术展 - 苏州科技大学敬文书院"),
        ("https://www.163.com/dy/article/GO2CF1S20538PAUF.html", "苏绣大师作品欣赏 - 网易"),
        ("https://www.sohu.com/a/280684556_355231", "古吴绣皇：苏绣大师珍藏作品展"),
        ("https://arts.cctv.com/2026/12/10/ARTIgp7fo5LDLtg1mO9maGMw261210.shtml", "苏州刺绣艺术节开幕 - 央视网"),
        ("http://www.suxiu2008.com/news/html/361.html", "苏绣制作工艺流程"),
        ("http://msu.cq2.cn/su-xiu.html", "苏绣 · 世界非遗 — 民俗志"),
    ],
    "xiang_xiu": [
        ("https://www.ihchina.cn/project_details/13982.html", "湘绣 - 中国非物质文化遗产网"),
        ("https://www.kepuchina.cn/article/articleinfo?ar_id=696411&business_type=100&classify=0", "湖南非物质文化遗产——湘绣 - 科普中国网"),
        ("https://www.sohu.com/a/228479457_100131711", "中国四大名绣之湘绣欣赏"),
        ("https://www.sohu.com/a/292093034_100281390", "品绣者湘绣：湘绣的历史和发展"),
        ("https://news.changsha.cn/xctt/html/110187/20260326/220586.shtml", "湖南湘绣博物馆十大宝藏：湘绣鬅毛针"),
        ("https://cj.sina.com.cn/articles/view/2810373291/a782e4ab020029s6a", "湘绣鬅毛针：针尖绘虎 彩线传神 - 新浪财经"),
        ("https://k.sina.com.cn/article_1486489760_m589a08a0033022817.html", "湘绣以狮虎为题材 - 新浪新闻"),
        ("https://www.sohu.com/a/246141657_100131711", "湘绣以绣什么著名：绣狮绣虎更逼真"),
        ("https://news.changsha.cn/xctt/html/110187/20260225/218831.shtml", "湘绣大师李艳作品《张家界》亮相央视非遗晚会"),
        ("http://www.csx.gov.cn/zwgk/bmxxgkml/xwgj/ggfw/lyfw/cymj/tcms/201705/t20170525_7643515.html", "湘绣作品 - 长沙县人民政府"),
        ("https://www.sohu.com/a/308477196_100281390", "品绣者湘绣：湘绣大师刘爱云"),
        ("https://www.hunantoday.cn/news/xhn/202306/18223970.html", "创新湘绣传承保护的新模式 - 新湖南"),
        ("https://www.sohu.com/a/1094467705_123753", "欧洲华媒代表探访“中国湘绣之乡”"),
        ("https://news.qq.com/rain/a/20261206V0B20M00", "湘绣双面绣巧夺天工 - 腾讯新闻"),
        ("https://www.meipian.cn/2uxv9whl", "沙坪——湘绣之乡"),
    ],
}

CLEVELAND_QUERIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "blue_and_white": ("blue and white porcelain China", ("blue",)),
    "famille_rose": ("famille rose porcelain China", ("rose",)),
}

SOURCE_HOST_LABEL = {
    "www.ihchina.cn": "中国非物质文化遗产网",
    "www.kepuchina.cn": "科普中国网",
    "www.sohu.com": "搜狐号公开文章",
    "history.sohu.com": "搜狐历史公开文章",
    "news.changsha.cn": "星辰在线（长沙新闻网）",
    "cj.sina.com.cn": "新浪财经",
    "k.sina.com.cn": "新浪新闻",
    "www.hunantoday.cn": "新湖南",
    "news.qq.com": "腾讯新闻",
    "www.csx.gov.cn": "长沙县人民政府",
    "www.sctx.com": "收藏快讯",
    "www.zhyw.net": "中华工艺美术网",
    "www.6xiu.com": "刺绣行业知识站",
    "jwxjy.usts.edu.cn": "苏州科技大学敬文书院",
    "www.163.com": "网易公开文章",
    "arts.cctv.com": "央视网",
    "www.suxiu2008.com": "苏州镇湖绣坊工艺介绍",
    "msu.cq2.cn": "民俗志",
    "www.meipian.cn": "美篇公开文章",
}


def _clean(text: str) -> str:
    text = re.sub(r"[\t\r\f\v\u3000]+", " ", text or "")
    text = re.sub(r"[ ]{2,}", " ", text)
    return text.strip()


def _strip_html(value: str | None) -> str:
    return _clean(re.sub(r"<[^>]+>", " ", value or ""))


def _classify_doc_type(title: str, content: str) -> str:
    head = title + "\n" + content[:400]
    if any(k in head for k in ["规划", "通知", "办法", "条例", "意见", "措施", "方案", "规定"]):
        return "policy"
    if any(k in head for k in ["历史", "发展", "沿革", "源流", "演变", "考古", "时期", "清代", "明代", "乾隆", "康熙", "Qing", "Ming", "dynasty"]):
        return "history"
    if any(k in head for k in ["传承", "保护", "创新", "模式", "小镇", "展", "开幕", "模式", "博物馆", "大师"]):
        return "case"
    return "technique"


def fetch_cleveland() -> tuple[list[dict], list[dict]]:
    docs: list[dict] = []
    skipped: list[dict] = []
    for sub_type, (query, keywords) in CLEVELAND_QUERIES.items():
        response = requests.get(
            CLEVELAND_API,
            params={"q": query, "cc0": 1, "has_image": 1, "limit": 60},
            headers=HEADERS,
            timeout=40,
        )
        response.raise_for_status()
        payload = response.json()
        records = payload.get("data") or []
        for item in sorted(records, key=lambda row: str(row.get("accession_number") or "")):
            acc = str(item.get("accession_number") or "").strip()
            culture = " ".join(item.get("culture") or [])
            blob = " ".join(
                [str(item.get("tombstone") or ""), str(item.get("technique") or ""), str(item.get("title") or "")]
            ).lower()
            desc = _strip_html(item.get("description")) + " " + _strip_html(item.get("did_you_know"))
            desc = desc.strip()
            if not acc or "China" not in culture or item.get("share_license_status") != "CC0":
                skipped.append({"id": acc, "reason": "非中国馆藏或非 CC0"})
                continue
            if not any(k in blob for k in keywords) or len(desc) < 100:
                skipped.append({"id": acc, "reason": "主题词不匹配或描述过短"})
                continue
            title_en = _strip_html(item.get("title"))
            zh_kind = "青花瓷" if sub_type == "blue_and_white" else "粉彩瓷"
            content_lines = [
                f"【馆藏档案·{zh_kind}】{title_en}",
                f"馆藏登记：{_strip_html(item.get('tombstone'))}",
                f"年代：{_strip_html(item.get('creation_date'))}",
                f"文化/产地：{_strip_html(culture)}",
                f"工艺/材质：{_strip_html(item.get('technique'))}",
                f"尺寸：{_strip_html(item.get('measurements'))}",
                f"馆藏描述：{desc}",
                f"来源：克利夫兰艺术博物馆 Open Access（CC0 1.0） {item.get('url')}",
            ]
            content = "\n".join(line for line in content_lines if line.split("：", 1)[-1].strip())
            docs.append(
                {
                    "doc_id": f"cleveland-{acc}",
                    "craft_type": "ceramic",
                    "sub_type": sub_type,
                    "title": f"[克利夫兰馆藏] {title_en}",
                    "content": content,
                    "source": "克利夫兰艺术博物馆 Open Access（CC0 1.0）",
                    "source_url": str(item.get("url") or ""),
                    "section": "museum_collection",
                    "doc_type": _classify_doc_type(title_en, content),
                    "author": "Cleveland Museum of Art",
                    "published_at": _strip_html(item.get("creation_date")),
                    "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "char_count": len(content),
                    "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                    "license": "CC0 1.0 Universal (Cleveland Museum of Art Open Access)",
                    "language": "en",
                }
            )
    return docs, skipped


def extract_article(url: str, fallback_title: str) -> tuple[str, str]:
    response = requests.get(url, headers=HEADERS, timeout=25)
    if response.status_code != 200 or len(response.content) < 600:
        return "", ""
    content_type = response.headers.get("content-type", "")
    if "html" not in content_type and "text" not in content_type:
        return "", ""
    if (response.encoding or "").lower() in {"iso-8859-1", ""}:
        response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form", "aside", "iframe"]):
        tag.decompose()
    h1 = soup.find("h1")
    title = _clean(h1.get_text(" ", strip=True)) if h1 else ""
    if not title:
        raw_title = soup.title.get_text(strip=True) if soup.title else ""
        title = _clean(re.split(r"[-_|—]", raw_title)[0]) if raw_title else ""
    generic_titles = {"新浪看点", "新浪新闻", "搜狐", "网易", "微信", "湘绣作品", "苏绣", "首页", "文章详情"}
    if len(title) < 4 or title in generic_titles:
        title = fallback_title
    blocks: list[str] = []
    seen: set[str] = set()
    noise = ("版权", "免责声明", "扫一扫", "关注我们", "点击查看", "责任编辑", "原标题", "分享到", "阅读原文", "京ICP备", "增值电信")
    for element in soup.find_all(["p", "h2", "h3", "li"]):
        if element.find_parent(["nav", "footer", "header"]):
            continue
        text = _clean(element.get_text(" ", strip=True))
        if len(text) < 22 or text in seen or any(word in text for word in noise):
            continue
        seen.add(text)
        blocks.append(text)
    content = "\n".join(blocks)
    if len(content) < 320:
        body_text = "\n".join(_clean(line) for line in soup.get_text("\n").splitlines() if len(_clean(line)) >= 22)
        if len(body_text) > len(content):
            content = body_text
    return title, content[:14000]


def fetch_web(sub_type: str) -> tuple[list[dict], list[dict]]:
    docs: list[dict] = []
    skipped: list[dict] = []
    keyword = "苏绣" if sub_type == "su_xiu" else "湘绣"
    seen_hashes: set[str] = set()
    for url, fallback_title in WEB_SOURCES[sub_type]:
        if len(docs) >= 12:
            break
        try:
            title, content = extract_article(url, fallback_title)
        except Exception as exc:  # noqa: BLE001 - 单页失败记入跳过清单，不中断批处理
            skipped.append({"url": url, "reason": f"请求失败 {type(exc).__name__}"})
            continue
        if len(content) < 500:
            skipped.append({"url": url, "reason": f"正文过短/质量不足({len(content)}<500)"})
            continue
        if keyword not in title and content.count(keyword) < 3:
            skipped.append({"url": url, "reason": f"主题词命中不足({content.count(keyword)})"})
            continue
        digest = hashlib.sha256(content[:1800].encode("utf-8")).hexdigest()
        if digest in seen_hashes:
            skipped.append({"url": url, "reason": "正文与已采文章重复"})
            continue
        seen_hashes.add(digest)
        host = urlparse(url).netloc
        source_label = SOURCE_HOST_LABEL.get(host, host)
        doc_id = f"kb-{sub_type}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"
        docs.append(
            {
                "doc_id": doc_id,
                "craft_type": "embroidery",
                "sub_type": sub_type,
                "title": title[:120],
                "content": content,
                "source": f"{source_label}（公开网页）",
                "source_url": url,
                "section": "web_article",
                "doc_type": _classify_doc_type(title, content),
                "author": "",
                "published_at": "",
                "collected_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "char_count": len(content),
                "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "license": "公开网页文章，仅用于课程实验内部知识库检索与学习，不对外分发；版权归原作者及原发布平台",
                "language": "zh-CN",
            }
        )
        time.sleep(0.2)
    return docs, skipped


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DOCS.parent.mkdir(parents=True, exist_ok=True)
    all_docs: list[dict] = []
    all_skipped: list[dict] = []

    cleveland_docs, cleveland_skipped = fetch_cleveland()
    all_docs.extend(cleveland_docs)
    all_skipped.extend({"stage": "cleveland", **row} for row in cleveland_skipped)
    for sub_type in ("su_xiu", "xiang_xiu"):
        web_docs, web_skipped = fetch_web(sub_type)
        all_docs.extend(web_docs)
        all_skipped.extend({"stage": sub_type, **row} for row in web_skipped)

    # 校验：子类齐全、每类 ≥8、子类字段 100% 非空、doc_id 唯一
    by_sub_type = Counter(doc["sub_type"] for doc in all_docs)
    doc_ids = [doc["doc_id"] for doc in all_docs]
    if len(doc_ids) != len(set(doc_ids)):
        raise SystemExit("doc_id 存在重复")
    if any(not doc["sub_type"] for doc in all_docs):
        raise SystemExit("存在 sub_type 为空的新文档")
    for sub in ("blue_and_white", "famille_rose", "su_xiu", "xiang_xiu"):
        if by_sub_type.get(sub, 0) < 8:
            raise SystemExit(f"子类 {sub} 不足 8 篇：{by_sub_type.get(sub, 0)}")

    with OUT_DOCS.open("w", encoding="utf-8", newline="\n") as handle:
        for doc in all_docs:
            handle.write(json.dumps(doc, ensure_ascii=False) + "\n")

    manifest = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "target_date": DATE,
        "total_docs": len(all_docs),
        "existing_docs_before": 31,
        "expected_total_after_import": 31 + len(all_docs),
        "by_sub_type": dict(sorted(by_sub_type.items())),
        "by_craft_type": dict(sorted(Counter(doc["craft_type"] for doc in all_docs).items())),
        "by_doc_type": dict(sorted(Counter(doc["doc_type"] for doc in all_docs).items())),
        "by_source_type": dict(sorted(Counter(doc["section"] for doc in all_docs).items())),
        "sub_type_completeness": 1.0,
        "skipped": all_skipped,
        "processed_file": OUT_DOCS.name,
        "processed_sha256": hashlib.sha256(OUT_DOCS.read_bytes()).hexdigest(),
        "docs": [
            {
                key: doc[key]
                for key in (
                    "doc_id",
                    "craft_type",
                    "sub_type",
                    "doc_type",
                    "title",
                    "source",
                    "source_url",
                    "collected_at",
                    "char_count",
                    "content_sha256",
                    "license",
                )
            }
            for doc in all_docs
        ],
    }
    manifest_path = OUT_DIR / f"manifest_expansion_{DATE}.json"
    manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(
        json.dumps(
            {
                "total_docs": manifest["total_docs"],
                "by_sub_type": manifest["by_sub_type"],
                "by_doc_type": manifest["by_doc_type"],
                "by_source_type": manifest["by_source_type"],
                "skipped": len(all_skipped),
                "expected_total_after_import": manifest["expected_total_after_import"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
