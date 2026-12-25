#!/usr/bin/env python3
"""P2-02/P2-03 公开网页图片补采（课程非商业用途；经成员B 2026-12-25 说明组长会议已同意）。

按关键词通过必应图片公开搜索取图，校验可解码与短边 >=256 后落地 data/raw/web/<group>/<sub_type>/，
并写出含来源页面/图片 URL 的元数据清单 data/web_sources/<group>_sources_<date>.csv/jsonl。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parents[2]
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept": "text/html,image/*,*/*;q=0.8",
}
GROUPS: dict[str, dict] = {
    "embroidery": {
        "su_xiu": ["苏绣 作品", "苏绣 双面绣", "苏绣 猫", "苏州刺绣 作品", "苏绣 牡丹", "苏绣 花鸟", "苏绣 山水", "苏绣 屏风", "苏绣 人物", "苏绣 荷花", "苏绣 金鱼", "苏绣 仕女", "苏绣 熊猫", "苏绣 乱针绣", "苏绣 盘金绣", "苏绣 团扇", "苏绣 装饰画", "苏绣 挂画", "苏绣 非遗", "苏绣 大师", "苏绣 刺绣 艺术", "苏州刺绣 双面绣", "苏绣 现代", "苏绣 壁挂", "苏绣 花鸟画"],
        "xiang_xiu": ["湘绣 作品", "湘绣 双面绣", "湘绣 老虎", "湖南湘绣", "湘绣 花鸟", "湘绣 牡丹", "湘绣 屏风", "湘绣 狮子", "湘绣 人物", "湘绣 猫", "湘绣 马", "湘绣 荷花", "湘绣 非遗", "湘绣 大师", "湘绣 博物馆", "沙坪湘绣", "湘绣 挂画", "湘绣 鹰", "湘绣 孔雀", "湘绣 山水", "湘绣 乱针绣", "湘绣 刺绣 艺术", "湘绣 装饰画", "湘绣 壁挂", "湘绣 现代"],
    },
    "ceramic": {
        "blue_and_white": ["青花瓷 瓷器", "青花瓷 瓶", "青花瓷 罐", "青花瓷 盘", "青花瓷 碗", "元青花", "明青花 瓷器", "清青花 瓷器", "景德镇 青花瓷", "青花瓷 梅瓶", "青花瓷 玉壶春瓶", "青花瓷 罐 明代", "青花瓷 盘 清代", "青花瓷 碗 清代", "青花瓷 香炉", "青花瓷 茶具", "青花瓷 赏瓶", "青花瓷 将军罐", "青花 缠枝莲", "青花 云龙纹", "青花瓷 艺术品", "青花瓷 收藏"],
        "famille_rose": ["粉彩瓷 瓷器", "粉彩瓷 瓶", "粉彩瓷 盘", "粉彩瓷 碗", "清 粉彩 瓷器", "雍正 粉彩", "乾隆 粉彩", "景德镇 粉彩", "粉彩 花卉 瓷器", "粉彩瓷 赏瓶", "粉彩瓷 天球瓶", "粉彩瓷 罐", "粉彩 九桃", "粉彩 百鹿尊", "粉彩 仕女", "粉彩 花鸟", "粉彩瓷 霁蓝", "粉彩瓷 茶具", "粉彩瓷 香炉", "粉彩瓷 收藏", "清代 粉彩 瓷器", "民国 粉彩"],
    },
}


class Limiter:
    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            d = max(0.0, self.next - now)
            self.next = max(now, self.next) + self.interval
        if d:
            time.sleep(d)


def fetch(url: str, limiter: Limiter, timeout: float) -> bytes | None:
    limiter.wait()
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:  # noqa: BLE001
        return None


def bing_search(query: str, pages: int, limiter: Limiter) -> list[dict]:
    items, seen = [], set()
    for p in range(pages):
        u = f"https://cn.bing.com/images/async?q={urllib.parse.quote(query)}&first={p * 35}&count=35&mmasync=1"
        raw = fetch(u, limiter, 8)
        if not raw:
            continue
        text = raw.decode("utf-8", "ignore")
        for m in re.findall(r'm="(\{[^"]+\})"', text):
            try:
                d = json.loads(html.unescape(m))
            except json.JSONDecodeError:
                continue
            murl = d.get("murl") or ""
            if not murl or murl in seen:
                continue
            seen.add(murl)
            items.append({"query": query, "murl": murl, "purl": d.get("purl") or "", "title": (d.get("t") or "")[:120], "desc": (d.get("desc") or "")[:200]})
    return items


def check_image(raw: bytes) -> tuple[bool, int, int, str]:
    try:
        im = Image.open(io.BytesIO(raw))
        if getattr(im, "n_frames", 1) > 1:
            return False, 0, 0, ""
        fmt = (im.format or "").upper()
        if fmt not in {"JPEG", "PNG", "WEBP"}:
            return False, 0, 0, ""
        w, h = im.size
        if min(w, h) < 256 or max(w, h) > 8192 or w * h > 40_000_000:
            return False, 0, 0, ""
        return True, w, h, fmt
    except Exception:  # noqa: BLE001
        return False, 0, 0, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True, choices=list(GROUPS))
    ap.add_argument("--subtypes", nargs="*", default=None)
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--target", type=int, default=230, help="每个子类目标有效下载数")
    ap.add_argument("--out-dir", default=str(REPO / "data/web_sources"))
    ap.add_argument("--raw-root", default=str(REPO / "data/raw/web"))
    args = ap.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_root = Path(args.raw_root)
    search_limiter = Limiter(0.6)
    img_limiter = Limiter(0.05)
    subtypes = args.subtypes or list(GROUPS[args.group])
    all_records = []
    for sub in subtypes:
        pool: list[dict] = []
        seen: set[str] = set()
        for q in GROUPS[args.group][sub]:
            got = bing_search(q, args.pages, search_limiter)
            print(f"[search] {args.group}/{sub} {q}: {len(got)}", flush=True)
            for it in got:
                if it["murl"] not in seen:
                    seen.add(it["murl"])
                    pool.append(it)
        print(f"[pool] {sub}: {len(pool)} candidates", flush=True)
        sub_dir = raw_root / args.group / sub
        sub_dir.mkdir(parents=True, exist_ok=True)

        def work(it: dict) -> dict | None:
            raw = fetch(it["murl"], img_limiter, 9)
            if not raw or len(raw) < 8000:
                return None
            ok, w, h, fmt = check_image(raw)
            if not ok:
                return None
            sha = hashlib.sha256(raw).hexdigest()
            ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[fmt]
            target = sub_dir / f"{sha[:16]}{ext}"
            if not target.is_file():
                target.write_bytes(raw)
            return {
                "sample_id": f"{args.group}-{sub}-{sha[:12]}", "craft_type": args.group, "sub_type": sub,
                "query": it["query"], "image_url": it["murl"], "page_url": it["purl"], "title": it["title"], "desc": it["desc"],
                "width": w, "height": h, "bytes": len(raw), "sha256": sha,
                "local_path": f"data/raw/web/{args.group}/{sub}/{target.name}", "collected_at": args.date,
                "source": "Bing 图片公开搜索（课程非商业用途）",
                "license": "公开网页图片，授权状态未逐一核实；经 2026-12-25 组长会议同意仅用于课程非商业作业",
            }

        records: list[dict] = []
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=16) as ex:
            futs = [ex.submit(work, it) for it in pool]
            for i, fut in enumerate(as_completed(futs), 1):
                r = fut.result()
                if r:
                    records.append(r)
                if i % 50 == 0 or i == len(futs):
                    print(f"[download] {sub} {i}/{len(futs)} valid={len(records)} t={time.time() - t0:.0f}s", flush=True)
                if len(records) >= args.target:
                    break
            for f in futs:
                f.cancel()
        all_records.extend(records)

    manifest = out_dir / f"{args.group}_web_candidates_{args.date}.jsonl"
    with manifest.open("w", encoding="utf-8", newline="\n") as f:
        for r in all_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    src = out_dir / f"{args.group}_web_sources_{args.date}.csv"
    fields = ["sample_id", "sub_type", "query", "title", "page_url", "image_url", "source", "license", "collected_at", "local_path", "sha256", "width", "height", "bytes"]
    with src.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(all_records)
    print("TOTAL", len(all_records), "->", manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
