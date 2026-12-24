"""感知哈希去重（P2-06）：dHash 64 位指纹与汉明距离聚类。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from .image import load_rgb


@dataclass(frozen=True)
class HashRecord:
    sample_id: str
    dhash: str  # 16 位十六进制（64bit）
    path: str


def dhash64(image: Image.Image) -> int:
    """9×8 灰度图相邻像素差分得到 64 位指纹。"""

    resized = image.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    pixels = np.asarray(resized, dtype=np.int16)
    bits = pixels[:, 1:] > pixels[:, :-1]
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bit)
    return value


def dhash_hex(image: Image.Image) -> str:
    return f"{dhash64(image):016x}"


def hamming_distance(left: int, right: int) -> int:
    return int((left ^ right).bit_count())


def group_near_duplicates(
    records: Iterable[HashRecord], *, threshold: int = 5
) -> list[list[HashRecord]]:
    """把汉明距离 ≤ ``threshold`` 的样本聚为一组；重复组按首次出现顺序返回。"""

    groups: list[list[HashRecord]] = []
    fingerprints: list[int] = []
    for record in records:
        fingerprint = int(record.dhash, 16)
        matched = False
        for group, representative in zip(groups, fingerprints, strict=False):
            if hamming_distance(representative, fingerprint) <= threshold:
                group.append(record)
                matched = True
                break
        if not matched:
            groups.append([record])
            fingerprints.append(fingerprint)
    return groups


def duplicate_report(records: Iterable[HashRecord], *, threshold: int = 5) -> dict:
    """返回保留首个样本后的重复组清单（用于数据清洗记录，不直接删文件）。"""

    groups = [
        group
        for group in group_near_duplicates(records, threshold=threshold)
        if len(group) > 1
    ]
    return {
        "threshold": threshold,
        "duplicate_groups": [
            {
                "keep": group[0].sample_id,
                "duplicates": [item.sample_id for item in group[1:]],
            }
            for group in groups
        ],
        "duplicate_count": sum(len(group) - 1 for group in groups),
    }


def hash_files(
    paths: Iterable[str | Path], *, root: str | Path | None = None
) -> list[HashRecord]:
    records: list[HashRecord] = []
    base = Path(root) if root is not None else None
    for index, path in enumerate(paths, start=1):
        resolved = Path(path)
        relative = (
            str(resolved.relative_to(base)) if base is not None else str(resolved)
        )
        sample_id = f"S{index:05d}"
        records.append(
            HashRecord(
                sample_id=sample_id, dhash=dhash_hex(load_rgb(resolved)), path=relative
            )
        )
    return records
