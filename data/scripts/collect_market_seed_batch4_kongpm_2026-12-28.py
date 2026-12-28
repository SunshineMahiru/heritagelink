#!/usr/bin/env python3
"""市场种子 batch4 真实补采（2026-12-28 晚，B 侧收尾）。

来源：孔网艺拍（kongpm.com，孔夫子拍卖）公开拍品检索接口
`/pc-gw/pm-bid-service/client/pc/component/item/search/list/yp_search`
（先 GET `/pc-gw/search-web/client/pc/auction/yplm/frame?keyword=...` 取列表参数，再拉取拍品）。

目的：
1. 湘绣样本补齐：按关键词「湘绣」检索全部拍品，只收录能确定价格口径的拍品；
   - 「落槌价」= 已成交（起拍价-落槌价或仅落槌价）；
   - 「无人出价」= 流拍（仅起拍价，不是成交价）；
   - 线下拍结果未公开 / 无价格 / 画稿（非绣品）/ 织锦（非刺绣）不收录。
2. 仿古风格（`antique_replica`）补齐：检索青花/粉彩且标题含「仿古/仿乾隆/仿康熙/仿明」
   等明确仿古线索的真实拍品，排除宣纸等非陶瓷品。

价格口径与既有 batch3 一致，字段可直接被 build_market_seed_v4.py 读取；
不伪造、不改旧记录，info_date 取拍品结束日期且 <= data_deadline（2026-12-14）。

用法（仓库根目录）：
  python data/scripts/collect_market_seed_batch4_kongpm_2026-12-28.py
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed"
DATE = "2026-12-28"
DATA_DEADLINE = "2026-12-14"
BASE = "https://www.kongpm.com"
SEARCH_API = "/pc-gw/pm-bid-service/client/pc/component/item/search/list/yp_search"
FRAME_API = "/pc-gw/search-web/client/pc/auction/yplm/frame"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}
EMBROIDERY_REPLICA_TITLE_BAD = ("画稿", "织锦")
REPLICA_QUERIES = [
    "仿乾隆 青花",
    "仿明 青花",
    "仿康熙 青花",
    "仿古 青花",
    "仿雍正 青花",
    "仿乾隆 粉彩",
    "仿古 粉彩",
    "仿雍正 粉彩",
]
REPLICA_CLUE = re.compile(
    r"仿(?:古|乾隆|康熙|明|雍正|成化|宣德|永宣|嘉窑|宣窑|哥窑|汉|青铜|木纹|石釉|石纹|竹|掐丝|宋|元|钧|汝|官|定)"
)
NON_PORCELAIN = ("宣纸", "纸本", "书画", "拓片", "墨锭", "砚台", "册页", "手卷", "泾县", "四尺", "一刀", "洒金", "鱼子金")


def session() -> requests.Session:
    sess = requests.Session()
    sess.headers.update(HEADERS)
    return sess


def search_items(sess: requests.Session, keyword: str) -> list[dict]:
    frame = sess.get(BASE + FRAME_API, params={"keyword": keyword}, timeout=25).json()
    pager = ((frame.get("data") or {}).get("pager") or {})
    total = int(pager.get("total") or 0)
    if total == 0:
        return []
    api = ((frame.get("data") or {}).get("listDataApi") or {})
    params = dict(api.get("params") or {})
    params.update({"page": 1, "size": 50, "keyword": keyword})
    last_err: Exception | None = None
    for _ in range(3):
        try:
            response = sess.get(BASE + SEARCH_API, params=params, timeout=25)
            response.raise_for_status()
            data = response.json().get("data")
            if isinstance(data, list):
                items: list[dict] = []
                seen: set[int] = set()
                for item in data:
                    iid = int(item.get("itemId") or 0)
                    if iid and iid not in seen:
                        seen.add(iid)
                        items.append(item)
                return items[:total] if len(items) > total else items
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(1.0)
    raise RuntimeError(f"search {keyword} failed: {last_err}")


def price_of(item: dict, key: str) -> float:
    node = item.get(key) or {}
    return float(node.get("source") or 0)


def date_of(item: dict) -> str:
    return datetime.fromtimestamp(int(item.get("endTime") or 0), UTC).strftime("%Y-%m-%d")


def outcome(item: dict) -> tuple[str, float, float, str] | None:
    """返回 (kind, price_min, price_max, raw_basis)；无法确定口径返回 None。"""
    show = (item.get("showPrice") or {}).get("name") or ""
    begin = price_of(item, "beginPrice")
    win = float(item.get("winPrice") or 0)
    if show == "落槌价" and win > 0:
        if begin > 0:
            return ("transaction", begin, max(begin, win), "起拍价-落槌价（已成交）")
        return ("transaction", win, win, "落槌价（已成交，起拍价未公开）")
    if show == "无人出价" and begin > 0 and win == 0:
        return ("unsold", begin, begin, "起拍价=结拍价（流拍）")
    return None


def style_embroidery(title: str) -> str:
    if any(k in title for k in ("双面", "摆台", "台屏", "团扇", "座屏", "插屏", "屏风")):
        return "double_sided"
    if any(k in title for k in ("写意", "水墨", "抽象", "印象", "泼墨", "山水", "山居", "云海")):
        return "freehand_abstract"
    if any(k in title for k in ("虎", "狮", "猫", "人物", "肖像", "写实", "工笔")):
        return "realistic_delicate"
    if any(k in title for k in ("现代", "文创", "几何")):
        return "modern_theme"
    return "traditional_theme"


def build_record(item: dict, craft: str, subtype: str, style: str, source_query: str, note: str = "") -> dict | None:
    priced = outcome(item)
    if priced is None:
        return None
    _kind, pmin, pmax, raw_basis = priced
    info_date = date_of(item)
    if not info_date or info_date > DATA_DEADLINE:
        return None
    title = str(item.get("itemName") or "").strip()
    special = item.get("specialLink") or {}
    auctioneer = (item.get("auctioneerIntro") or {}).get("showName") or (item.get("auctioneerIntro") or {}).get("nickname") or ""
    show = (item.get("showPrice") or {}).get("name") or ""
    bid = ((item.get("bidNum") or {}).get("source"))
    verification = (
        f"孔网艺拍公开检索接口（keyword={source_query}）可复现拍品 ID {item['itemId']}："
        f"专场「{special.get('name', '')}」LOT {item.get('lotNumber', '')}，{auctioneer}，"
        f"结束时间 {date_of(item)}，起拍价 ¥{price_of(item, 'beginPrice'):,.0f}，"
        f"{show} ¥{float(item.get('winPrice') or 0):,.0f}"
        + (f"，竞价 {bid} 次" if bid is not None else "")
        + f"；拍品页 {item.get('link', '')}"
        + (f"；{note}" if note else "")
    )
    return {
        "craft_type": craft,
        "sub_type": subtype,
        "style_tag": style,
        "title": title,
        "price_min": pmin,
        "price_max": pmax,
        "price_basis": raw_basis,
        "info_date": info_date,
        "source_url": str(item.get("link") or f"{BASE}/yplm/web/item/{item['itemId']}"),
        "collected_at": DATE,
        "data_deadline": DATA_DEADLINE,
        "verification": verification,
    }


def main() -> int:
    sess = session()
    existing_urls: set[str] = set()
    existing_keys: set[tuple[str, float]] = set()
    for name in (
        "market_seed_data_batch1_sources.csv",
        "market_seed_data_batch2_sources.csv",
        "market_seed_data_batch3_2026-12-28_sources.csv",
    ):
        with (SEED / name).open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                existing_urls.add(row["source_url"])
                existing_keys.add((row["title"].strip(), float(row["price_max"])))

    records: list[dict] = []
    stats: dict[str, int] = Counter()

    # 1) 湘绣
    xiang_items = search_items(sess, "湘绣")
    for item in xiang_items:
        title = str(item.get("itemName") or "")
        stats["xiang_total_found"] += 1
        if any(bad in title for bad in EMBROIDERY_REPLICA_TITLE_BAD):
            stats["xiang_skipped_non_embroidery"] += 1
            continue
        rec = build_record(item, "embroidery", "xiang_xiu", style_embroidery(title), "湘绣")
        if rec is None:
            stats["xiang_skipped_unknown_or_no_price"] += 1
            continue
        key = (rec["title"], float(rec["price_max"]))
        if rec["source_url"] in existing_urls or key in existing_keys:
            stats["xiang_skipped_existing"] += 1
            continue
        records.append(rec)
        existing_urls.add(rec["source_url"])
        existing_keys.add(key)
        stats["xiang_added"] += 1

    # 2) 仿古风格（青花 / 粉彩）
    replica_items: dict[int, tuple[dict, str]] = {}
    for query in REPLICA_QUERIES:
        for item in search_items(sess, query):
            iid = int(item.get("itemId") or 0)
            if iid and iid not in replica_items:
                replica_items[iid] = (item, query)
    for iid, (item, query) in replica_items.items():
        title = str(item.get("itemName") or "")
        stats["replica_candidates"] += 1
        if any(bad in title for bad in NON_PORCELAIN):
            stats["replica_skipped_non_porcelain"] += 1
            continue
        if "青花" in title:
            subtype = "blue_and_white"
        elif "粉彩" in title:
            subtype = "famille_rose"
        else:
            stats["replica_skipped_not_bw_fr"] += 1
            continue
        if not REPLICA_CLUE.search(title):
            stats["replica_skipped_no_clue"] += 1
            continue
        rec = build_record(item, "ceramic", subtype, "antique_replica", query)
        if rec is None:
            stats["replica_skipped_unknown_or_no_price"] += 1
            continue
        key = (rec["title"], float(rec["price_max"]))
        if rec["source_url"] in existing_urls or key in existing_keys:
            stats["replica_skipped_existing"] += 1
            continue
        records.append(rec)
        existing_urls.add(rec["source_url"])
        existing_keys.add(key)
        stats["replica_added"] += 1

    if len({r["source_url"] for r in records}) != len(records):
        raise SystemExit("batch4 source_url 重复")
    if len({(r["title"], r["price_max"]) for r in records}) != len(records):
        raise SystemExit("batch4 (title, price_max) 重复")
    if not records:
        raise SystemExit("batch4 未采集到任何记录")

    out_jsonl = SEED / f"market_seed_data_batch4_{DATE}.jsonl"
    out_jsonl.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8"))
    out_csv = SEED / f"market_seed_data_batch4_{DATE}_sources.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)

    summary = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "batch": "batch4",
        "date": DATE,
        "source": "孔网艺拍 kongpm.com 公开拍品检索接口",
        "total": len(records),
        "by_sub_type": dict(sorted(Counter(r["sub_type"] for r in records).items())),
        "by_style_tag": dict(sorted(Counter(r["style_tag"] for r in records).items())),
        "by_price_basis": dict(sorted(Counter(r["price_basis"] for r in records).items())),
        "stats": dict(sorted(stats.items())),
        "files": {
            out_jsonl.name: hashlib.sha256(out_jsonl.read_bytes()).hexdigest(),
            out_csv.name: hashlib.sha256(out_csv.read_bytes()).hexdigest(),
        },
        "note": "只收录可确定价格口径的拍品；线下拍结果未公开、画稿、织锦与宣纸均不收录；未伪造凑数。",
    }
    (SEED / f"market_seed_batch4_manifest_{DATE}.json").write_bytes(
        (json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
