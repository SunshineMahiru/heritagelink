#!/usr/bin/env python3
"""市场种子 batch3 真实补采（2026-12-28，90+ P0-5）。

来源：雅昌得藏（zxp.artron.net）12 个已公开专场页的拍品接口 `specials/goods/index/`
（专场 309/5433/2718 苏绣专场；332/14888/9774/4981/21130/10670/5352/5940/14011 瓷器/杂项专场）。
只补充旧 130 条种子未收录的真实拍品，不伪造、不改旧记录；价格口径与既有 v2 一致：
- 已成交：price_min=起拍价、price_max=成交价（auctionprice/nowprice）；
- 流拍：price_min=price_max=起拍价；
- info_date 取专场页标示的拍卖日期（YYYY-MM-DD）；data_deadline=2026-12-14；collected_at=2026-12-28。

用法（仓库根目录）：
  python data/scripts/collect_market_seed_batch3_2026-12-28.py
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
from bs4 import BeautifulSoup

REPO = Path(__file__).resolve().parents[2]
SEED = REPO / "data/seed"
DATE = "2026-12-28"
DATA_DEADLINE = "2026-12-14"

SPECIALS = {
    309: "su_xiu", 5433: "su_xiu", 2718: "su_xiu",
    332: "ceramic", 14888: "ceramic", 9774: "ceramic", 4981: "ceramic", 21130: "ceramic",
    10670: "ceramic", 5352: "ceramic", 5940: "ceramic", 14011: "ceramic",
}
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Referer": "https://zxp.artron.net/specials/special/lists",
}

CERAMIC_FORMS = ("盘", "碗", "杯", "碟", "壶", "茶具", "盖碗", "罐", "盒", "盆", "缸", "洗", "炉", "水盂", "水丞", "笔筒")
PLAIN_GLAZE = ("天青", "粉青", "豆青", "翠青", "胭脂红", "黄釉", "绿釉", "酱釉", "白釉", "青釉", "蓝釉", "郎窑红", "豇豆红", "乌金釉", "珊瑚红", "松石绿", "灰釉", "素三彩", "单色釉", "茶叶末", "霁蓝", "霁红", "甜白")
PAINTED = ("青花", "粉彩", "斗彩", "五彩", "珐琅", "墨彩", "描金", "花鸟", "人物", "山水", "龙", "凤", "瑞兽", "婴戏", "故事")
REPLICA = ("仿古", "仿制", "仿乾隆", "仿康熙", "仿雍正", "仿明", "仿清", "仿宣德", "仿成化", "寄托", "复刻", "仿品", "后人仿")
INNOVATION = ("当代", "创意", "创新", "雕塑", "艺术瓷", "现代陶艺", "陶艺")


def classify_style(name: str, craft_type: str, special_id: int) -> str:
    title = name or ""
    if craft_type == "ceramic":
        if any(k in title for k in REPLICA):
            return "antique_replica"
        if any(k in title for k in INNOVATION):
            return "artistic_innovation"
        if any(k in title for k in PLAIN_GLAZE) and not any(k in title for k in PAINTED):
            return "modern_minimalist"
        if any(k in title for k in CERAMIC_FORMS) and "瓶" not in title:
            return "functional_ware"
        return "traditional_pattern"
    # embroidery（苏绣）
    if any(k in title for k in ("双面", "摆台", "台屏", "团扇", "座屏", "插屏", "屏风")):
        return "double_sided"
    if any(k in title for k in ("写意", "水墨", "抽象", "印象", "墨荷", "泼墨", "山水", "云海")):
        return "freehand_abstract"
    if any(k in title for k in ("猫", "狗", "仕女", "人物", "肖像", "写实", "工笔", "玫瑰", "荷花", "牡丹")):
        return "realistic_delicate"
    if special_id == 5433 or any(k in title for k in ("文创", "现代", "几何", "装饰", "抽象", "系列")):
        return "modern_theme"
    return "traditional_theme"


def special_info(sess: requests.Session, sid: int) -> dict:
    response = sess.get(f"https://zxp.artron.net/specials/special/showspecial/{sid}", timeout=25)
    response.encoding = response.apparent_encoding or "utf-8"
    text = response.text
    soup = BeautifulSoup(text, "html.parser")
    title = (soup.title.get_text(strip=True) if soup.title else "").split("雅昌交艺")[0]
    match = re.search(r"拍卖时间[：:]\s*(20\d{2}-\d{1,2}-\d{1,2})", text)
    info_date = match.group(1) if match else ""
    if not info_date:
        # 兜底：取页面首个 20xx-xx-xx 日期并校验不晚于 data_deadline
        match = re.search(r"(20\d{2}-\d{1,2}-\d{1,2})", text)
        info_date = match.group(1) if match else ""
    if not info_date or info_date > DATA_DEADLINE:
        raise SystemExit(f"专场 {sid} 无法取得合法拍卖日期：{info_date!r}")
    return {"title": title, "info_date": info_date}


def fetch_lots(sess: requests.Session, sid: int) -> list[dict]:
    lots: list[dict] = []
    seen: set[int] = set()
    page = 1
    while page <= 30:
        response = sess.post(
            "https://zxp.artron.net/specials/goods/index/",
            data={"specialid": sid, "auctionstatus": "", "perpage": 10, "page": page, "ordertype": 1},
            timeout=25,
        )
        data = response.json().get("data") or []
        new = [item for item in data if int(item["id"]) not in seen]
        for item in new:
            seen.add(int(item["id"]))
            lots.append(item)
        if not data or not new:
            break
        page += 1
        time.sleep(0.1)
    return lots


def old_ids() -> set[str]:
    urls: set[str] = set()
    for name in ("market_seed_data_batch1_sources.csv", "market_seed_data_batch2_sources.csv"):
        with (SEED / name).open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                urls.add(row["source_url"])
    return {m.group(1) for url in urls for m in [re.search(r"goodsdetail/(\d+)", url)] if m}


def main() -> int:
    sess = requests.Session()
    sess.headers.update(HEADERS)
    existing_ids = old_ids()
    records: list[dict] = []
    for sid, craft in SPECIALS.items():
        info = special_info(sess, sid)
        lots = fetch_lots(sess, sid)
        for lot in lots:
            lot_id = str(lot["id"])
            if lot_id in existing_ids:
                continue
            name = str(lot.get("name") or "").strip()
            if not name:
                continue
            if craft == "ceramic":
                if "青花" in name:
                    sub_type = "blue_and_white"
                elif "粉彩" in name:
                    sub_type = "famille_rose"
                else:
                    continue
            else:
                # 309/5433/2718 均为苏绣专场；仅收录专场内苏绣作品
                sub_type = "su_xiu"
            start = float(lot.get("startprice") or 0)
            sold_price = float(lot.get("auctionprice") or 0) or float(lot.get("nowprice") or 0)
            if lot.get("status") == "成交":
                if start <= 0 or sold_price <= 0:
                    continue
                price_min, price_max = start, max(start, sold_price)
                price_basis = "起拍价-成交价（已成交）"
            elif lot.get("status") == "流拍":
                if start <= 0:
                    continue
                price_min = price_max = start
                price_basis = "起拍价=结拍价（流拍）"
            else:
                continue
            craft_type = "ceramic" if sub_type in {"blue_and_white", "famille_rose"} else "embroidery"
            records.append(
                {
                    "craft_type": craft_type,
                    "sub_type": sub_type,
                    "style_tag": classify_style(name, craft_type, sid),
                    "title": name,
                    "price_min": price_min,
                    "price_max": price_max,
                    "price_basis": price_basis,
                    "info_date": info["info_date"],
                    "source_url": f"https://zxp.artron.net/specials/goods/goodsdetail/{lot_id}",
                    "collected_at": DATE,
                    "data_deadline": DATA_DEADLINE,
                    "verification": f"雅昌得藏专场 {sid} {lot.get('lotnum', '')} 拍品接口 specials/goods/index 可复现（标题/起拍价/成交状态一致）；专场「{info['title']}」拍卖日期 {info['info_date']}",
                }
            )
        time.sleep(0.2)

    if len({r["source_url"] for r in records}) != len(records):
        raise SystemExit("batch3 source_url 存在重复")
    out_jsonl = SEED / f"market_seed_data_batch3_{DATE}.jsonl"
    out_jsonl.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8"))
    out_csv = SEED / f"market_seed_data_batch3_{DATE}_sources.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0].keys()), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    summary = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "batch": "batch3",
        "date": DATE,
        "total": len(records),
        "by_sub_type": dict(sorted(Counter(r["sub_type"] for r in records).items())),
        "by_price_basis": dict(sorted(Counter(r["price_basis"] for r in records).items())),
        "by_style_tag": dict(sorted(Counter(r["style_tag"] for r in records).items())),
        "special_ids": {str(k): v for k, v in SPECIALS.items()},
        "files": {
            out_jsonl.name: hashlib.sha256(out_jsonl.read_bytes()).hexdigest(),
            out_csv.name: hashlib.sha256(out_csv.read_bytes()).hexdigest(),
        },
        "note": "仅新增旧 130 条未收录的真实拍品；湘绣无新增专场可采（仍 5 条），未伪造。",
    }
    (SEED / f"market_seed_batch3_manifest_{DATE}.json").write_bytes(
        (json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
