"""模型权重只读校验（P2-22）：SHA-256 清单核对与原子写入，权重缺失或哈希不符时不得就绪。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from model.utils.image import sha256_file


class WeightIntegrityError(RuntimeError):
    """权重缺失、哈希不匹配或清单格式不合法。"""


def build_manifest(
    weights_dir: str | Path, *, model_version: str, extra: dict[str, Any] | None = None
) -> dict:
    root = Path(weights_dir)
    files = {}
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        if path.name == "manifest.json":
            continue
        files[path.relative_to(root).as_posix()] = {
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
        }
    manifest: dict[str, Any] = {"model_version": model_version, "files": files}
    if extra:
        manifest.update(extra)
    return manifest


def write_manifest(weights_dir: str | Path, manifest: dict[str, Any]) -> Path:
    root = Path(weights_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / "manifest.json"
    temporary = root / "manifest.json.tmp"
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temporary, target)
    return target


def load_manifest(weights_dir: str | Path) -> dict[str, Any]:
    path = Path(weights_dir) / "manifest.json"
    if not path.is_file():
        raise WeightIntegrityError(f"缺少权重清单：{path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WeightIntegrityError("权重清单无法解析") from exc
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), dict)
        or not manifest.get("model_version")
    ):
        raise WeightIntegrityError("权重清单字段不完整")
    return manifest


def verify_weights(
    weights_dir: str | Path, *, manifest: dict[str, Any] | None = None
) -> dict[str, Any]:
    """核对清单中的全部文件；返回 ``ok``、缺失/不匹配清单与实际模型版本。"""

    root = Path(weights_dir)
    resolved = manifest or load_manifest(root)
    missing: list[str] = []
    mismatched: list[str] = []
    checked = 0
    for relative, meta in resolved["files"].items():
        path = root / relative
        if not path.is_file():
            missing.append(relative)
            continue
        checked += 1
        expected = meta.get("sha256") if isinstance(meta, dict) else None
        if not isinstance(expected, str) or sha256_file(path) != expected:
            mismatched.append(relative)
    return {
        "ok": not missing and not mismatched and checked > 0,
        "model_version": resolved.get("model_version"),
        "checked": checked,
        "missing": sorted(missing),
        "mismatched": sorted(mismatched),
    }


def require_weights(weights_dir: str | Path) -> dict[str, Any]:
    manifest = load_manifest(weights_dir)
    result = verify_weights(weights_dir, manifest=manifest)
    if not result["ok"]:
        raise WeightIntegrityError(
            f"模型权重校验失败：missing={result['missing']} mismatched={result['mismatched']}"
        )
    return manifest
