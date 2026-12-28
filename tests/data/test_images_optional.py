"""原图逐张哈希与可解码性校验（B-DT-06；未挂载原图目录时显式 skip）。"""

from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "data/releases/2026-12-28/images_sha256.csv"
IMAGES_ROOT = os.environ.get("IMAGES_ROOT")


@pytest.mark.skipif(
    not IMAGES_ROOT,
    reason="未挂载原图目录（IMAGES_ROOT 未设置）：本次仅校验元数据哈希，原图逐字节校验未执行；设置 IMAGES_ROOT 指向解压目录后运行本测试",
)
def test_release_images_sha256_and_decodable() -> None:
    from PIL import Image

    rows = list(csv.DictReader(MANIFEST.open(encoding="utf-8")))
    assert len(rows) == 1565
    root = Path(IMAGES_ROOT or "")
    missing: list[str] = []
    mismatched: list[str] = []
    undecodable: list[str] = []
    for row in rows:
        target = root / row["path"]
        if not target.is_file():
            missing.append(row["path"])
            continue
        if hashlib.sha256(target.read_bytes()).hexdigest() != row["sha256"]:
            mismatched.append(row["path"])
            continue
        try:
            with Image.open(target) as image:
                image.verify()
        except Exception:
            undecodable.append(row["path"])
    assert not missing and not mismatched and not undecodable, {
        "missing": missing[:5],
        "mismatched": mismatched[:5],
        "undecodable": undecodable[:5],
    }
