"""中国非物质文化遗产网公开文章采集脚本（P2-04 知识库文档）。

只采集无需登录的公开文章页，遵守站点访问频率（默认每请求间隔 1.2 秒），
正文落盘到 data/processed/（不入库），元数据清单写入 data/knowledge/manifest.json。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.ihchina.cn"
DETAIL_RE = re.compile(r"/([a-z]+)_details/(\d+)\.html")
TITLE_HINT_RE = re.compile(
    r"瓷|陶|窑|釉|青花|粉彩|紫砂|绣|缂丝|织锦|云锦|宋锦|蜀锦|染织|织绣|传统工艺|手工艺|漆器|木雕|竹编|年画|工艺美术|匠"
    r"|茶器|三雕|名录|传统技艺|非遗法|非遗工坊|文化生态保护区|民间艺术|振兴计划|非物质文化遗产保护|绣品|织造|蜡染|扎染|蓝印花布"
)
EXCLUDE_TITLE_RE = re.compile(r"习近平")
# 标题直接指向陶瓷或刺绣的候选优先采集，政策与综合类文档作为知识库补充
CRAFT_TITLE_RE = re.compile(r"瓷|陶|窑|釉|紫砂|绣|缂丝|织锦|锦|染织|织绣|纺染|茶器|漆器|木雕|竹编|年画")
CRAFT_RULES: dict[str, list[str]] = {
    "ceramic": ["瓷", "陶", "窑", "釉", "紫砂", "青花", "粉彩", "景德镇", "瓷板画", "彩陶"],
    "embroidery": ["绣", "缂丝", "织锦", "云锦", "宋锦", "蜀锦", "染织", "织绣", "纺染"],
}
SUB_TYPE_RULES: dict[str, str] = {
    "青花瓷": "blue_and_white",
    "粉彩": "famille_rose",
    "苏绣": "su_xiu",
    "湘绣": "xiang_xiu",
}
SEARCH_KEYWORDS = [
    "青花瓷", "粉彩", "陶瓷", "景德镇", "窑", "釉", "苏绣", "刺绣",
    "织锦", "缂丝", "染织", "传统工艺", "手工艺", "陶艺", "木雕", "竹编",
    "瓷器", "陶器", "瓷板画", "青花", "粉彩瓷", "釉里红", "斗彩", "珐琅彩",
    "德化瓷", "龙泉青瓷", "紫砂", "湘绣", "蜀绣", "粤绣", "绣品", "织造",
    "云锦", "宋锦", "蜀锦", "蓝印花布", "蜡染", "扎染",
]
LIST_SECTIONS: dict[str, int] = {"luntan": 6, "diaoyan": 2, "fangtan": 2}
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
}
CST = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


@dataclass
class Candidate:
    url: str
    section: str
    title: str
    doc_id: str


class Fetcher:
    def __init__(self, delay: float, timeout: int = 25) -> None:
        self.delay = delay
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(UA)
        self._last = 0.0

    def get(self, url: str, retries: int = 2) -> str:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            gap = time.monotonic() - self._last
            if gap < self.delay:
                time.sleep(self.delay - gap)
            try:
                resp = self.session.get(url, timeout=self.timeout)
                resp.encoding = resp.apparent_encoding if (resp.encoding or "").lower() == "iso-8859-1" else "utf-8"
                resp.raise_for_status()
                self._last = time.monotonic()
                return resp.text
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                self._last = time.monotonic()
                if attempt < retries:
                    time.sleep(2 ** (attempt + 1))
        raise RuntimeError(f"请求失败 {url}: {last_exc}")


def clean_text(value: str) -> str:
    value = re.sub(r"[\r\n\t\u3000]+", " ", value)
    return re.sub(r" {2,}", " ", value).strip()


def discover(fetcher: Fetcher, on_progress: Any = print) -> list[Candidate]:
    """汇总站内搜索结果与栏目列表页中的公开文章链接，按标题相关性筛选。"""
    raw: dict[str, tuple[str, str]] = {}

    def add_links(html: str, page_url: str) -> int:
        soup = BeautifulSoup(html, "html.parser")
        added = 0
        for a in soup.find_all("a", href=True):
            text = clean_text(a.get_text(" ", strip=True))
            href = a["href"]
            m = DETAIL_RE.search(href)
            if not m or len(text) < 5 or text == "查看更多":
                continue
            full = urljoin(BASE_URL, href)
            if full not in raw:
                raw[full] = (m.group(1), text)
                added += 1
        return added

    for kw in SEARCH_KEYWORDS:
        try:
            html = fetcher.get(f"{BASE_URL}/search_result/keyword/{quote(kw)}")
        except RuntimeError as exc:
            on_progress(f"[discover] 搜索失败 {kw}: {exc}")
            continue
        add_links(html, BASE_URL)
        on_progress(f"[discover] 关键词 {kw} -> 累计 {len(raw)}")

    for sec, pages in LIST_SECTIONS.items():
        for page in range(1, pages + 1):
            url = f"{BASE_URL}/{sec}" + ("" if page == 1 else f"/p/{page}.html")
            try:
                html = fetcher.get(url)
            except RuntimeError as exc:
                on_progress(f"[discover] 列表失败 {url}: {exc}")
                break
            add_links(html, url)
        on_progress(f"[discover] 栏目 {sec} -> 累计 {len(raw)}")

    candidates: list[Candidate] = []
    for url, (sec, title) in raw.items():
        if not TITLE_HINT_RE.search(title) or EXCLUDE_TITLE_RE.search(title):
            continue
        m = DETAIL_RE.search(url)
        doc_id = f"{m.group(1)}-{m.group(2)}" if m else hashlib.md5(url.encode()).hexdigest()[:10]
        candidates.append(Candidate(url=url, section=sec, title=title, doc_id=doc_id))
    candidates.sort(key=lambda c: (0 if CRAFT_TITLE_RE.search(c.title) else 1, c.url))
    return candidates


def parse_meta(mod_text: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    lines = [clean_text(l) for l in mod_text.splitlines() if clean_text(l)]
    for i, line in enumerate(lines):
        if line.startswith("来源：") or line.startswith("来源:"):
            meta["source"] = line.split("：", 1)[-1].strip()
        elif line.startswith("作者：") or line.startswith("作者:"):
            meta["author"] = line.split("：", 1)[-1].strip()
        elif line.startswith("创建时间"):
            tail = line.split("：", 1)[-1].strip() if "：" in line else ""
            meta["published_at"] = tail or (lines[i + 1] if i + 1 < len(lines) else "")
    return meta


def parse_article(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    title = clean_text(soup.title.get_text(strip=True)).split(" - 中国非物质文化遗产网")[0] if soup.title else ""
    mod = soup.select_one("div.article-mod1")
    body_el = soup.select_one("div.article-cont")
    if body_el is None:
        return {"title": title, "content": ""}
    paragraphs: list[str] = []
    for p in body_el.find_all("p"):
        text = clean_text(p.get_text("", strip=True))
        if text:
            paragraphs.append(text)
    if not paragraphs:
        paragraphs = [clean_text(t) for t in body_el.stripped_strings if clean_text(t)]
    content = "\n".join(paragraphs)
    meta = parse_meta(mod.get_text("\n", strip=True)) if mod else {}
    if not title and mod:
        title = clean_text(mod.get_text("\n", strip=True).splitlines()[0])
    return {"title": title, "content": content, **meta}


def classify(title: str, content: str, url: str = "") -> tuple[str, str | None, str]:
    head = title + "\n" + content[:800]
    scores = {craft: sum(head.count(kw) for kw in kws) for craft, kws in CRAFT_RULES.items()}
    if scores["ceramic"] >= 2 and scores["ceramic"] > scores["embroidery"]:
        craft = "ceramic"
    elif scores["embroidery"] >= 2 and scores["embroidery"] > scores["ceramic"]:
        craft = "embroidery"
    else:
        craft = "general"
    sub_type = next((code for kw, code in SUB_TYPE_RULES.items() if kw in title), None)
    policy_words = ["规划", "通知", "办法", "条例", "意见", "措施", "方案", "规定", "法("]
    if "/zhengce_" in url or any(k in title for k in policy_words):
        doc_type = "policy"
    elif any(k in title for k in ["历史", "考古", "演变", "源流", "历代", "文献", "早期", "古代"]):
        doc_type = "history"
    elif any(k in title for k in ["调研", "现状", "实践", "案例", "传承", "振兴", "纪实", "探访", "访谈"]):
        doc_type = "case"
    else:
        doc_type = "technique"
    return craft, sub_type, doc_type


def main() -> None:
    parser = argparse.ArgumentParser(description="采集中国非物质文化遗产网公开文章作为知识库文档")
    parser.add_argument("--out-content", default="data/processed/knowledge_docs_2026-12-16.jsonl")
    parser.add_argument("--out-manifest", default="data/knowledge/manifest.json")
    parser.add_argument("--max-docs", type=int, default=40)
    parser.add_argument("--delay", type=float, default=1.2)
    parser.add_argument("--min-chars", type=int, default=200)
    parser.add_argument("--max-general", type=int, default=10, help="综合/政策类文档上限，避免挤占工艺专题文章")
    args = parser.parse_args()

    fetcher = Fetcher(delay=args.delay)
    candidates = discover(fetcher)
    print(f"[discover] 标题相关候选 {len(candidates)} 篇")

    docs: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    general_count = 0
    seen_hashes: set[str] = set()
    for cand in candidates:
        if len(docs) >= args.max_docs:
            break
        try:
            html = fetcher.get(cand.url)
        except RuntimeError as exc:
            skipped.append({"url": cand.url, "reason": str(exc)})
            continue
        parsed = parse_article(html)
        if len(parsed["content"]) < args.min_chars:
            skipped.append({"url": cand.url, "reason": f"正文过短({len(parsed['content'])})"})
            continue
        content_sha = hashlib.sha256(parsed["content"].encode("utf-8")).hexdigest()
        if content_sha in seen_hashes:
            skipped.append({"url": cand.url, "reason": "正文与已采文档重复"})
            continue
        craft, sub_type, doc_type = classify(parsed["title"], parsed["content"], cand.url)
        if craft == "general":
            if general_count >= args.max_general:
                skipped.append({"url": cand.url, "reason": "综合类文档达到上限"})
                continue
            general_count += 1
        seen_hashes.add(content_sha)
        docs.append(
            {
                "doc_id": cand.doc_id,
                "craft_type": craft,
                "sub_type": sub_type,
                "title": parsed["title"],
                "content": parsed["content"],
                "source": "中国非物质文化遗产网·" + parsed.get("source", "公开文章"),
                "source_url": cand.url,
                "section": cand.section,
                "doc_type": doc_type,
                "author": parsed.get("author", ""),
                "published_at": parsed.get("published_at", ""),
                "collected_at": now_iso(),
                "char_count": len(parsed["content"]),
                "content_sha256": content_sha,
            }
        )
        print(f"[{len(docs):02d}] {craft:10s} {doc_type:9s} {len(parsed['content']):5d}字 {parsed['title'][:34]}")

    out_content = Path(args.out_content)
    out_content.parent.mkdir(parents=True, exist_ok=True)
    with out_content.open("w", encoding="utf-8") as fh:
        for doc in docs:
            fh.write(json.dumps(doc, ensure_ascii=False) + "\n")

    manifest = {
        "generated_at": now_iso(),
        "source_site": BASE_URL,
        "total_docs": len(docs),
        "by_craft_type": {k: sum(1 for d in docs if d["craft_type"] == k) for k in ("ceramic", "embroidery", "general")},
        "by_doc_type": {k: sum(1 for d in docs if d["doc_type"] == k) for k in ("technique", "history", "case", "policy")},
        "processed_file": out_content.name,
        "docs": [
            {k: d[k] for k in ("doc_id", "craft_type", "sub_type", "doc_type", "title", "source_url", "author", "published_at", "collected_at", "char_count")}
            for d in docs
        ],
    }
    out_manifest = Path(args.out_manifest)
    out_manifest.parent.mkdir(parents=True, exist_ok=True)
    out_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] 文档 {len(docs)} 篇 -> {out_content}；清单 -> {out_manifest}；跳过 {len(skipped)} 条")
    if skipped:
        print("[skipped]", json.dumps(skipped[:6], ensure_ascii=False))


if __name__ == "__main__":
    main()
