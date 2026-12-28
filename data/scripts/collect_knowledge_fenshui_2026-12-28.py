#!/usr/bin/env python3
"""青花分水技法专题短文增量采集（2026-12-28 晚，B 侧可选补充）。

背景：知识库扩至 81 篇后，苏绣/湘绣专题已能命中，但「青花分水技法」仍缺专门文章
（此前 14 篇青花新增为 Cleveland 英文馆藏说明，不讲解分水工艺细节）。
本脚本从权威公开来源采集 3 篇专门讲解青花分水技法的短文，输出与现有扩充包同构的
docs / chunks JSONL（正文不入 Git），供队长增量导入生产知识库。

来源（均为公开网页，仅课程内部知识库检索与学习，不对外分发）：
1. 景德镇国家陶瓷文化传承创新试验区管理委员会办公室（市瓷局）政府网站
   《青花分水：瓷上水墨 清淡高雅》 2016-11-08
2. 江西工艺美术馆《青花分水技法的衍变》 周秀丽 2012-07-13
3. 江西工艺美术馆《浅谈传统青花分水技法》 2012-03-21

用法（仓库根目录）：
  python data/scripts/collect_knowledge_fenshui_2026-12-28.py
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

REPO = Path(__file__).resolve().parents[2]
DATE = "2026-12-28"
PROCESSED_DIR = REPO / "data/processed"
PACKAGE_DIR = REPO / f"data/knowledge/supplement_fenshui_{DATE}"
DOCS_FILE = f"knowledge_docs_fenshui_{DATE}.jsonl"
CHUNKS_FILE = f"knowledge_chunks_fenshui_{DATE}.jsonl"
MANIFEST_FILE = f"manifest_fenshui_{DATE}.json"
CHUNKS_MANIFEST_FILE = f"chunks_manifest_fenshui_{DATE}.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}
LICENSE = "公开网页文章，仅用于课程实验内部知识库检索与学习，不对外分发；版权归原作者及原发布平台"
LICENSE_GOV = "政府网站公开信息，仅用于课程实验内部知识库检索与学习，不对外分发；版权归原发布单位"

SOURCES = [
    {
        "key": "jdz-fenshui",
        "url": "https://tcsyq.jdz.gov.cn/tcwh/tccc/t76435.shtml",
        "title": "青花分水：瓷上水墨 清淡高雅",
        "source": "景德镇国家陶瓷文化传承创新试验区管理委员会办公室（市瓷局）政府网站",
        "author": "",
        "published_at": "2016-11-08",
        "license": LICENSE_GOV,
        "kind": "static_html",
        "start": "青花瓷的美是那种一青二白的清澈和雅致",
        "end": "相关文档：",
        "replace": [("50\n年代", "50年代"), ("50 年代", "50年代")],
    },
    {
        "key": "jxgm-evolve",
        "url": "https://jxgymsg.com/newsinfo/1217461.html",
        "title": "青花分水技法的衍变",
        "source": "江西工艺美术馆官网",
        "author": "周秀丽",
        "published_at": "2012-07-13",
        "license": LICENSE,
        "kind": "weizhan_body_js",
        "body_js_marker": "Body.js",
        "start": "青花瓷是中国陶瓷史中的一盏长明灯",
        "end": "前一个：",
        "replace": [],
    },
    {
        "key": "jxgm-method",
        "url": "https://www.jxgymsg.cn/newsinfo/1217352.html",
        "title": "浅谈传统青花分水技法",
        "source": "江西工艺美术馆官网",
        "author": "",
        "published_at": "2012-03-21",
        "license": LICENSE,
        "kind": "weizhan_body_js",
        "body_js_marker": "Body.js",
        "start": "青花瓷是我们景德镇四大名瓷之一",
        "end": "前一个：",
        "replace": [],
    },
]


def fetch_static_html(url: str) -> str:
    response = requests.get(url, headers=HEADERS, timeout=30)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def extract_static_html(url: str, start: str, end: str) -> str:
    soup = BeautifulSoup(fetch_static_html(url), "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    lines = [" ".join(x.split()) for x in soup.get_text("\n", strip=True).split("\n")]
    text = "\n".join(x for x in lines if x)
    i = text.find(start)
    j = text.find(end, i + len(start)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise SystemExit(f"无法在 {url} 定位正文区间（i={i}, j={j}）")
    return text[i:j].strip()


def fetch_weizhan_body_js(page_url: str) -> str:
    response = requests.get(page_url, headers=HEADERS, timeout=30)
    response.raise_for_status()
    match = re.search(r"src='([^']+Body\.js[^']+)'", response.text)
    if not match:
        raise SystemExit(f"未找到 {page_url} 的静态 Body.js")
    body_url = match.group(1)
    js = requests.get(body_url, headers={**HEADERS, "Referer": page_url}, timeout=30).text
    decoded = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), js)
    return decoded.replace("\\r\\n", "\n").replace("\\n", "\n").replace('\\"', '"').replace("\\/", "/")


def extract_weizhan(page_url: str, marker: str, start: str, end: str) -> str:
    decoded = fetch_weizhan_body_js(page_url)
    soup = BeautifulSoup(decoded, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    lines = [" ".join(x.split()) for x in soup.get_text("\n", strip=True).split("\n")]
    text = "\n".join(x for x in lines if x)
    i = text.find(start)
    j = text.find(end, i + len(start)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise SystemExit(f"无法在 {page_url} 定位正文区间（i={i}, j={j}）")
    return text[i:j].strip()


def clean_body(body: str, replacements: list[tuple[str, str]]) -> str:
    for old, new in replacements:
        body = body.replace(old, new)
    paragraphs: list[str] = []
    for raw in body.split("\n"):
        line = " ".join(raw.split()).strip()
        # 剔除仅有私有区图标/控制字符的行（如 ꄴ）
        if not line or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", line):
            continue
        paragraphs.append(line)
    return "\n".join(paragraphs)


def main() -> int:
    collected_at = datetime.now(UTC).isoformat(timespec="seconds")
    docs: list[dict] = []
    for source in SOURCES:
        if source["kind"] == "static_html":
            body = extract_static_html(source["url"], source["start"], source["end"])
        else:
            body = extract_weizhan(source["url"], source.get("body_js_marker", "Body.js"), source["start"], source["end"])
        body = clean_body(body, source.get("replace", []))
        content = f"{source['title']}\n来源：{source['source']}（{source['published_at']}）\n{body}"
        doc_id = "kb-blue_and_white-" + hashlib.sha256((source["url"] + source["title"]).encode("utf-8")).hexdigest()[:8]
        docs.append(
            {
                "doc_id": doc_id,
                "craft_type": "ceramic",
                "sub_type": "blue_and_white",
                "title": source["title"],
                "content": content,
                "source": source["source"],
                "source_url": source["url"],
                "section": "web_article",
                "doc_type": "technique",
                "author": source["author"],
                "published_at": source["published_at"],
                "collected_at": collected_at,
                "char_count": len(content),
                "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "license": source["license"],
                "language": "zh-CN",
            }
        )

    if len({d["doc_id"] for d in docs}) != len(docs):
        raise SystemExit("doc_id 重复")
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    docs_path = PROCESSED_DIR / DOCS_FILE
    docs_path.write_bytes("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in docs).encode("utf-8"))

    chunks_path = PROCESSED_DIR / CHUNKS_FILE
    chunks_manifest_path = PACKAGE_DIR / CHUNKS_MANIFEST_FILE
    subprocess.run(
        [
            sys.executable,
            str(REPO / "data/scripts/build_knowledge_chunks.py"),
            "--input",
            str(docs_path),
            "--output",
            str(chunks_path),
            "--manifest",
            str(chunks_manifest_path),
        ],
        check=True,
        cwd=REPO,
    )
    chunks_manifest = json.loads(chunks_manifest_path.read_text(encoding="utf-8"))
    existing_manifest = json.loads((REPO / "data/knowledge/expansion_2026-12-28/manifest_expansion_2026-12-28.json").read_text(encoding="utf-8"))
    before = existing_manifest["expected_total_after_import"]  # 生产已导入 81 篇

    manifest = {
        "generated_at": collected_at,
        "target_date": DATE,
        "purpose": "青花分水技法专题增量补充（扩库 81 篇后检索抽检发现‘青花分水’仍缺专题文章）",
        "total_docs": len(docs),
        "existing_docs_before": before,
        "expected_total_after_import": before + len(docs),
        "by_sub_type": dict(sorted(Counter(d["sub_type"] for d in docs).items())),
        "by_craft_type": dict(sorted(Counter(d["craft_type"] for d in docs).items())),
        "by_doc_type": dict(sorted(Counter(d["doc_type"] for d in docs).items())),
        "by_source_type": {"web_article": len(docs)},
        "sub_type_completeness": 1.0,
        "skipped": [],
        "processed_file": DOCS_FILE,
        "processed_sha256": hashlib.sha256(docs_path.read_bytes()).hexdigest(),
        "chunks_file": CHUNKS_FILE,
        "chunks_sha256": chunks_manifest.get("output_sha256"),
        "chunks_count": chunks_manifest.get("chunk_count"),
        "docs": [
            {k: v for k, v in d.items() if k != "content"}
            for d in docs
        ],
    }
    manifest_path = PACKAGE_DIR / MANIFEST_FILE
    manifest_path.write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({k: manifest[k] for k in ("total_docs", "expected_total_after_import", "by_sub_type", "processed_sha256", "chunks_count", "chunks_sha256")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
