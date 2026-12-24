#!/usr/bin/env python3
"""Met Open Access 陶瓷候选采集（P2-02/P2-03 合规替代来源，2026-12-24 E1 选型）。

仅使用标准库：通过 Met Collection API v1.1 分页搜索、读取对象详情，
筛选 Open Access（isPublicDomain=true）、culture 含 China、Ceramics、porcelain
的对象；按青花瓷 / 粉彩瓷关键词、标题、medium、tags 等记录匹配依据。
无法由元数据确认子类的候选标记为 ``needs_manual_review``，不冒充已确认。

产物：
- 图片与详情缓存写入 ``data/raw/met_ceramics/``（已被 .gitignore 忽略，不提交）；
- 元数据清单与汇总写入 ``data/met_open_access/``（可提交，不含图片）。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

API_BASE = "https://collectionapi.metmuseum.org/public/collection"
USER_AGENT = "HeritageLink-Research/1.0 (course project; Met Open Access CC0 collection)"
DEPARTMENT_ASIAN_ART = 6
MEDIUM_FILTER = "Porcelain"
BASE_WEB_URL = "https://www.metmuseum.org/art/collection/search/"

DEFAULT_QUERIES: dict[str, list[str]] = {
    "blue_and_white": [
        "blue and white porcelain China",
        "Jingdezhen blue and white porcelain",
        "Ming blue and white porcelain",
        "Qing blue and white porcelain",
        "Chinese blue and white porcelain",
        "blue and white porcelain",
        "underglaze cobalt blue",
        "blue-and-white",
        "青花瓷",
        "白地青花",
        "青花",
        "blue and white ware",
    ],
    "famille_rose": [
        "famille rose porcelain China",
        "Chinese famille rose porcelain",
        "famille rose porcelain",
        "famille rose",
        "familie rose",
        "famille-rose",
        "粉彩",
        "rose medallion",
    ],
}

BLUE_PATTERNS: dict[str, str] = {
    "blue-and-white": r"blue[\s-]*and[\s-]*white",
    "blue white": r"blue[\s-]*white",
    "underglaze cobalt": r"underglaze cobalt",
    "underglaze blue": r"underglaze blue",
    "cobalt blue": r"cobalt[\s-]*blue",
    "青花": r"青花",
    "qinghua": r"qinghua",
}
ROSE_PATTERNS: dict[str, str] = {
    "famille rose": r"famille[\s-]*rose",
    "familie rose": r"familie[\s-]*rose",
    "粉彩": r"粉彩",
    "fencai": r"fencai",
    "rose medallion": r"rose medallion",
}

CHINA_PATTERN = re.compile(r"\bchina\b", re.IGNORECASE)
IMAGE_MAGICS: dict[str, tuple[bytes, ...]] = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/webp": (b"RIFF",),
}


class RateLimiter:
    """线程安全的全局请求节拍器：相邻请求开始时间间隔不小于 interval 秒。"""

    def __init__(self, interval: float) -> None:
        self.interval = max(0.0, interval)
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = max(0.0, self._next - now)
            self._next = max(now, self._next) + self.interval
        if wait > 0:
            time.sleep(wait)


@dataclass
class FetchResult:
    ok: bool
    data: Any = None
    error: str = ""
    attempts: int = 1


class MetClient:
    def __init__(self, interval: float, timeout: float, max_attempts: int = 4) -> None:
        self.limiter = RateLimiter(interval)
        self.timeout = timeout
        self.max_attempts = max_attempts

    def _get(self, url: str) -> FetchResult:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json,image/*;q=0.9,*/*;q=0.5"}
        last_error = ""
        attempts = 0
        for attempt in range(1, self.max_attempts + 1):
            attempts = attempt
            self.limiter.wait()
            request = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                    content_type = response.headers.get("Content-Type", "")
                    return FetchResult(True, (raw, content_type), "", attempt)
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}"
                if exc.code == 404:
                    return FetchResult(False, None, last_error, attempt)
                if exc.code == 429 or exc.code >= 500:
                    time.sleep(min(30.0, 2.0**attempt))
                    continue
                return FetchResult(False, None, last_error, attempt)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(min(30.0, 2.0**attempt))
        return FetchResult(False, None, last_error, attempts)

    def get_json(self, url: str) -> FetchResult:
        result = self._get(url)
        if not result.ok:
            return result
        raw, _content_type = result.data
        try:
            return FetchResult(True, json.loads(raw.decode("utf-8")), "", result.attempts)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return FetchResult(False, None, f"JSON 解析失败: {exc}", result.attempts)

    def get_bytes(self, url: str) -> FetchResult:
        return self._get(url)


def fetch_search(
    client: MetClient,
    query: str,
    *,
    per_query_limit: int,
    page_size: int = 500,
) -> tuple[int, list[int]]:
    """分页读取搜索命中的 objectID（按返回顺序，截断到 per_query_limit）。"""

    total = 0
    ids: list[int] = []
    offset = 0
    while offset < per_query_limit:
        limit = min(page_size, per_query_limit - offset)
        if offset + limit > 10_000:
            limit = 10_000 - offset
        if limit <= 0:
            break
        params = urllib.parse.urlencode(
            {
                "q": query,
                "departmentId": DEPARTMENT_ASIAN_ART,
                "medium": MEDIUM_FILTER,
                "hasImages": "true",
                "limit": limit,
                "offset": offset,
            }
        )
        result = client.get_json(f"{API_BASE}/v1.1/search?{params}")
        if not result.ok:
            raise RuntimeError(f"搜索失败 q={query!r} offset={offset}: {result.error}")
        payload = result.data
        query_total = int(payload.get("total") or 0)
        page_ids = [int(item) for item in (payload.get("objectIDs") or [])]
        if offset == 0:
            total = query_total
        if not page_ids:
            break
        ids.extend(page_ids)
        offset += len(page_ids)
        if offset >= query_total:
            break
    return total, ids[:per_query_limit]


def fetch_object_detail(client: MetClient, object_id: int, cache_dir: Path) -> FetchResult:
    cache_path = cache_dir / f"{object_id}.json"
    if cache_path.is_file():
        try:
            return FetchResult(True, json.loads(cache_path.read_text(encoding="utf-8")), "", 0)
        except (OSError, json.JSONDecodeError):
            pass
    result = client.get_json(f"{API_BASE}/v1/objects/{object_id}")
    if result.ok and isinstance(result.data, dict):
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result.data, ensure_ascii=False), encoding="utf-8")
    return result


def _text_of(detail: dict[str, Any]) -> str:
    tags = detail.get("tags") or []
    tag_terms = " ".join(str(tag.get("term") or "") for tag in tags if isinstance(tag, dict))
    parts = [
        detail.get("title"),
        detail.get("objectName"),
        detail.get("medium"),
        detail.get("period"),
        detail.get("culture"),
        tag_terms,
    ]
    return " ".join(str(part or "") for part in parts)


def match_terms(text: str, patterns: dict[str, str]) -> list[str]:
    lowered = text.lower()
    return [name for name, pattern in patterns.items() if re.search(pattern, lowered)]


def classify_detail(
    detail: dict[str, Any],
    *,
    query_hits: list[str],
) -> tuple[bool, str, str, str]:
    """返回 (是否通过通用过滤, 子类, 匹配状态, 匹配依据)。

    子类为空字符串表示与两个子类查询都不匹配或无法归类。
    """
    is_public_domain = bool(detail.get("isPublicDomain"))
    culture = str(detail.get("culture") or "")
    classification = str(detail.get("classification") or "").lower()
    medium = str(detail.get("medium") or "").lower()
    has_image = bool(detail.get("primaryImageSmall") or detail.get("primaryImage"))
    general_ok = (
        is_public_domain
        and has_image
        and bool(CHINA_PATTERN.search(culture))
        and "ceramic" in classification
        and "porcelain" in medium
        and str(detail.get("department") or "") == "Asian Art"
    )
    if not general_ok:
        return False, "", "filtered_out", ""

    text = _text_of(detail)
    blue_terms = match_terms(text, BLUE_PATTERNS)
    rose_terms = match_terms(text, ROSE_PATTERNS)

    if blue_terms and rose_terms:
        return True, "", "ambiguous", f"text:{blue_terms}+{rose_terms}; queries:{query_hits}"
    if rose_terms:
        return True, "famille_rose", "confirmed_candidate", f"text:{rose_terms}"
    if blue_terms:
        return True, "blue_and_white", "confirmed_candidate", f"text:{blue_terms}"

    # 元数据无明确子类词：按命中的搜索查询归入候选池，交人工核验，不冒充已确认。
    from_blue = any(query in DEFAULT_QUERIES["blue_and_white"] for query in query_hits)
    from_rose = any(query in DEFAULT_QUERIES["famille_rose"] for query in query_hits)
    if from_blue and not from_rose:
        return True, "blue_and_white", "needs_manual_review", f"query:{query_hits}"
    if from_rose and not from_blue:
        return True, "famille_rose", "needs_manual_review", f"query:{query_hits}"
    return True, "", "ambiguous", f"queries:{query_hits}"


def download_image(
    client: MetClient,
    record: dict[str, Any],
    *,
    raw_dir: Path,
    repo_root: Path,
) -> dict[str, Any]:
    """下载主图（优先 primaryImageSmall），记录 SHA-256 与本地相对路径。"""

    image_url = record.get("primary_image_small_url") or record.get("primary_image_url") or ""
    if not image_url:
        return {"status": "failed", "image_url": "", "local_path": "", "sha256": "", "bytes": 0, "error": "缺少图片 URL"}
    subclass = record.get("subclass") or "uncertain"
    target_dir = raw_dir / "images" / subclass
    target_dir.mkdir(parents=True, exist_ok=True)
    for extension, magics in ((".jpg", IMAGE_MAGICS["image/jpeg"]), (".png", IMAGE_MAGICS["image/png"]), (".webp", IMAGE_MAGICS["image/webp"])):
        existing = target_dir / f"{record['object_id']}{extension}"
        if existing.is_file() and existing.stat().st_size > 0:
            raw = existing.read_bytes()
            if any(raw.startswith(magic) for magic in magics):
                try:
                    local_path = existing.resolve().relative_to(repo_root.resolve()).as_posix()
                except ValueError:
                    local_path = str(existing)
                return {
                    "status": "downloaded_existing",
                    "image_url": image_url,
                    "local_path": local_path,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw),
                    "error": "",
                }
    result = client.get_bytes(image_url)
    if not result.ok:
        return {"status": "failed", "image_url": image_url, "local_path": "", "sha256": "", "bytes": 0, "error": result.error}
    raw, content_type = result.data
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type not in IMAGE_MAGICS:
        return {
            "status": "failed",
            "image_url": image_url,
            "local_path": "",
            "sha256": "",
            "bytes": len(raw),
            "error": f"非支持图片类型: {content_type or 'unknown'}",
        }
    if not any(raw.startswith(magic) for magic in IMAGE_MAGICS[content_type]):
        return {
            "status": "failed",
            "image_url": image_url,
            "local_path": "",
            "sha256": "",
            "bytes": len(raw),
            "error": "图片魔数校验失败",
        }
    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]
    target_path = target_dir / f"{record['object_id']}{extension}"
    target_path.write_bytes(raw)
    try:
        local_path = target_path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        local_path = str(target_path)
    return {
        "status": "downloaded",
        "image_url": image_url,
        "local_path": local_path,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "error": "",
    }


def _build_record(
    detail: dict[str, Any],
    *,
    object_id: int,
    matched_subclass: str,
    status: str,
    evidence: str,
    query_hits: list[str],
    index: int,
    date: str,
) -> dict[str, Any]:
    return {
        "object_id": object_id,
        "subclass": matched_subclass,
        "match_status": status,
        "match_evidence": evidence,
        "query_hits": query_hits,
        "title": detail.get("title") or "",
        "object_name": detail.get("objectName") or "",
        "object_date": detail.get("objectDate") or "",
        "period": detail.get("period") or "",
        "culture": detail.get("culture") or "",
        "department": detail.get("department") or "",
        "classification": detail.get("classification") or "",
        "medium": detail.get("medium") or "",
        "dimensions": detail.get("dimensions") or "",
        "accession_number": detail.get("accessionNumber") or "",
        "credit_line": detail.get("creditLine") or "",
        "is_public_domain": bool(detail.get("isPublicDomain")),
        "object_url": detail.get("objectURL") or f"{BASE_WEB_URL}{object_id}",
        "primary_image_url": detail.get("primaryImage") or "",
        "primary_image_small_url": detail.get("primaryImageSmall") or "",
        "license": "CC0 1.0 Universal (Met Open Access; isPublicDomain=true)",
        "source": "The Metropolitan Museum of Art Open Access",
        "collected_at": date,
        "match_order_index": index,
        "download": {
            "status": "not_attempted",
            "image_url": "",
            "local_path": "",
            "sha256": "",
            "bytes": 0,
            "error": "",
        },
    }


def collect(args: argparse.Namespace) -> dict[str, Any]:
    repo_root = Path.cwd()
    output_dir = Path(args.output_dir)
    raw_dir = Path(args.raw_dir)
    details_cache = raw_dir / "details"
    client = MetClient(interval=args.request_interval, timeout=args.timeout)
    target = args.limit_per_subclass
    subclasses = list(DEFAULT_QUERIES.keys()) if not args.subclass else [args.subclass]

    query_totals: dict[str, dict[str, Any]] = {}
    candidate_pools: dict[str, dict[str, list[str]]] = {sub: {} for sub in subclasses}
    ordered_ids: dict[str, list[int]] = {sub: [] for sub in subclasses}
    for subclass in subclasses:
        for query in DEFAULT_QUERIES[subclass]:
            total, ids = fetch_search(client, query, per_query_limit=args.per_query_limit)
            query_totals.setdefault(subclass, {})[query] = {"total": total, "sampled": len(ids)}
            for object_id in ids:
                candidate_pools[subclass].setdefault(str(object_id), []).append(query)
                if object_id not in ordered_ids[subclass]:
                    ordered_ids[subclass].append(object_id)

    summary: dict[str, Any] = {
        "date": args.date,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "api_base": API_BASE,
        "source": "The Metropolitan Museum of Art Open Access (CC0 for isPublicDomain=true)",
        "filters": {
            "search": {
                "departmentId": DEPARTMENT_ASIAN_ART,
                "medium": MEDIUM_FILTER,
                "hasImages": "true",
                "pagination": f"v1.1 search, per_query_limit={args.per_query_limit}, page_size<=500",
            },
            "detail": {
                "isPublicDomain": True,
                "culture_contains": "China",
                "classification_contains": "ceramic",
                "medium_contains": "porcelain",
                "department": "Asian Art",
                "has_primary_image": True,
            },
            "collected_at": args.date,
            "target_per_subclass": target,
            "request_interval_seconds": args.request_interval,
            "workers": args.workers,
        },
        "query_totals": query_totals,
        "subclasses": {},
    }
    all_records: list[dict[str, Any]] = []
    batch_size = max(args.workers * 2, 8)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for subclass in subclasses:
            pool_to_queries = candidate_pools[subclass]
            stats: dict[str, Any] = {
                "pool_candidates": len(pool_to_queries),
                "details_fetched": 0,
                "detail_errors": 0,
                "filtered_out": 0,
                "cross_or_ambiguous_skipped": 0,
                "accepted_candidates": 0,
                "confirmed_candidate": 0,
                "needs_manual_review": 0,
                "downloaded": 0,
                "download_errors": 0,
                "download_by_status": {"confirmed_candidate": 0, "needs_manual_review": 0},
                "reused_existing_images": 0,
            }
            ids = ordered_ids[subclass]
            position = 0
            subclass_records: list[dict[str, Any]] = []
            while position < len(ids) and stats["details_fetched"] < args.max_details_per_subclass and stats["downloaded"] < target:
                remaining_details = args.max_details_per_subclass - stats["details_fetched"]
                batch_ids = ids[position : position + min(batch_size, remaining_details)]
                batch_positions = list(range(position, position + len(batch_ids)))
                position += len(batch_ids)
                detail_futures = [pool.submit(fetch_object_detail, client, object_id, details_cache) for object_id in batch_ids]
                batch_records: list[dict[str, Any]] = []
                for object_id, index, future in zip(batch_ids, batch_positions, detail_futures):
                    detail_result = future.result()
                    stats["details_fetched"] += 1
                    if not detail_result.ok or not isinstance(detail_result.data, dict):
                        stats["detail_errors"] += 1
                        continue
                    detail = detail_result.data
                    query_hits = pool_to_queries.get(str(object_id), [])
                    general_ok, matched_subclass, status, evidence = classify_detail(detail, query_hits=query_hits)
                    if not general_ok or status == "filtered_out":
                        stats["filtered_out"] += 1
                        continue
                    if matched_subclass != subclass:
                        stats["cross_or_ambiguous_skipped"] += 1
                        continue
                    record = _build_record(
                        detail,
                        object_id=object_id,
                        matched_subclass=matched_subclass,
                        status=status,
                        evidence=evidence,
                        query_hits=query_hits,
                        index=index,
                        date=args.date,
                    )
                    stats["accepted_candidates"] += 1
                    if status == "confirmed_candidate":
                        stats["confirmed_candidate"] += 1
                    elif status == "needs_manual_review":
                        stats["needs_manual_review"] += 1
                    batch_records.append(record)

                download_slots = max(0, target - stats["downloaded"])
                to_download = batch_records[:download_slots]
                download_jobs = [
                    (record, pool.submit(download_image, client, record, raw_dir=raw_dir, repo_root=repo_root))
                    for record in to_download
                ]
                for record, future in download_jobs:
                    download = future.result()
                    record["download"] = download
                    if download["status"] == "downloaded":
                        stats["downloaded"] += 1
                        stats["download_by_status"][record["match_status"]] = (
                            stats["download_by_status"].get(record["match_status"], 0) + 1
                        )
                    elif download["status"] == "downloaded_existing":
                        stats["downloaded"] += 1
                        stats["reused_existing_images"] += 1
                        stats["download_by_status"][record["match_status"]] = (
                            stats["download_by_status"].get(record["match_status"], 0) + 1
                        )
                    else:
                        stats["download_errors"] += 1
                subclass_records.extend(batch_records)
                all_records.extend(batch_records)
            stats["processed_candidates"] = len(subclass_records)
            stats["target_gap_after_run"] = max(0, target - stats["downloaded"])
            summary["subclasses"][subclass] = stats

    summary["totals"] = {
        key: sum(int(stats.get(key, 0)) for stats in summary["subclasses"].values())
        for key in (
            "pool_candidates",
            "details_fetched",
            "detail_errors",
            "filtered_out",
            "cross_or_ambiguous_skipped",
            "accepted_candidates",
            "confirmed_candidate",
            "needs_manual_review",
            "downloaded",
            "download_errors",
            "reused_existing_images",
        )
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / f"met_ceramic_candidates_{args.date}.jsonl"
    with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in all_records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    sources_path = output_dir / f"met_ceramic_candidates_{args.date}_sources.csv"
    fieldnames = [
        "object_id",
        "subclass",
        "match_status",
        "title",
        "object_date",
        "source_url",
        "image_url",
        "license",
        "collected_at",
        "download_status",
        "image_sha256",
        "local_path",
        "match_evidence",
    ]
    with sources_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for record in all_records:
            download = record["download"]
            writer.writerow(
                {
                    "object_id": record["object_id"],
                    "subclass": record["subclass"],
                    "match_status": record["match_status"],
                    "title": record["title"],
                    "object_date": record["object_date"],
                    "source_url": record["object_url"],
                    "image_url": download.get("image_url") or record.get("primary_image_small_url") or "",
                    "license": record["license"],
                    "collected_at": record["collected_at"],
                    "download_status": download.get("status") or "",
                    "image_sha256": download.get("sha256") or "",
                    "local_path": download.get("local_path") or "",
                    "match_evidence": record["match_evidence"],
                }
            )

    summary_path = output_dir / f"met_ceramic_summary_{args.date}.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Met Open Access 青花瓷/粉彩瓷候选采集（E1 选型）")
    parser.add_argument("--output-dir", default="data/met_open_access", help="元数据清单输出目录（入库）")
    parser.add_argument("--raw-dir", default="data/raw/met_ceramics", help="图片与详情缓存目录（不入库）")
    parser.add_argument("--date", default="2026-12-24", help="collected_at 日期")
    parser.add_argument("--limit-per-subclass", type=int, default=150, help="每子类下载图片上限")
    parser.add_argument("--max-details-per-subclass", type=int, default=600, help="每子类最多读取的对象详情数")
    parser.add_argument("--per-query-limit", type=int, default=300, help="每个搜索词最多取回的 objectID 数")
    parser.add_argument("--request-interval", type=float, default=1.2, help="全局请求间隔秒数（默认 1.2）")
    parser.add_argument("--timeout", type=float, default=30.0, help="单请求超时秒数")
    parser.add_argument("--workers", type=int, default=4, help="并发工作数（仍受全局请求间隔限制）")
    parser.add_argument("--subclass", choices=["blue_and_white", "famille_rose"], help="只采集指定子类")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    summary = collect(args)
    print(json.dumps(summary["subclasses"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
