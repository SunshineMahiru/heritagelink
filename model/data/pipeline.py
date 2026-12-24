"""数据集构建流水线（P2-06/P2-07/P2-08/P2-09）：发现样本 → 质量过滤 → 感知哈希去重 → 分层划分。

输入目录约定：``<root>/<craft_type>/<sub_type>/<filename>``（jpg/png/webp）或标注 JSONL；
输出仅写入元数据清单（JSON/JSONL），不复制原始图片。原始图片、处理后数据与权重不入库。
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from model.taxonomy import CRAFT_TYPES, validate_craft_sub_type, validate_style_tags
from model.utils.hashing import HashRecord, dhash_hex, duplicate_report
from model.utils.image import ImageDecodeError, image_blur_score, load_rgb
from model.utils.splits import split_summary, stratified_split

SUPPORTED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


@dataclass
class SampleRecord:
    sample_id: str
    image: str
    craft_type: str
    sub_type: str
    style_tags: list[str]
    width: int
    height: int
    dhash: str
    blur_score: float


def _relative_image_path(raw: str, root: Path) -> str:
    path = Path(raw)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError as exc:
            raise ValueError(f"图片路径不在数据集目录内：{raw}") from exc
    return path.as_posix()


def discover_samples(root: str | Path) -> list[dict[str, Any]]:
    """扫描 ``<root>/<craft>/<sub_type>/*`` 生成待校验样本记录。"""

    base = Path(root)
    if not base.is_dir():
        raise FileNotFoundError(f"数据集目录不存在：{base}")
    samples: list[dict[str, Any]] = []
    for craft_type in CRAFT_TYPES:
        craft_dir = base / craft_type
        if not craft_dir.is_dir():
            continue
        for sub_dir in sorted(item for item in craft_dir.iterdir() if item.is_dir()):
            validate_craft_sub_type(craft_type, sub_dir.name)
            for image_path in sorted(sub_dir.iterdir()):
                if (
                    image_path.is_file()
                    and image_path.suffix.lower() in SUPPORTED_SUFFIXES
                ):
                    samples.append(
                        {
                            "sample_id": f"{craft_type}-{sub_dir.name}-{image_path.stem}",
                            "image": image_path.relative_to(base).as_posix(),
                            "craft_type": craft_type,
                            "sub_type": sub_dir.name,
                            "style_tags": [],
                        }
                    )
    return samples


def load_annotation_samples(
    annotations_path: str | Path, root: str | Path
) -> list[dict[str, Any]]:
    """从标注 JSONL 读取样本（每行含 sample_id、image、craft_type、sub_type、style_tags）。"""

    base = Path(root)
    samples: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, line in enumerate(
        Path(annotations_path).read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"标注文件第 {line_no} 行不是合法 JSON") from exc
        required = ("sample_id", "image", "craft_type", "sub_type")
        missing = [key for key in required if not raw.get(key)]
        if missing:
            raise ValueError(f"标注文件第 {line_no} 行缺少字段：{missing}")
        sample_id = str(raw["sample_id"])
        if sample_id in seen:
            raise ValueError(f"标注文件样本 ID 重复：{sample_id}")
        seen.add(sample_id)
        craft_type, sub_type = str(raw["craft_type"]), str(raw["sub_type"])
        validate_craft_sub_type(craft_type, sub_type)
        style_tags = raw.get("style_tags") or []
        validate_style_tags(craft_type, style_tags)
        samples.append(
            {
                "sample_id": sample_id,
                "image": _relative_image_path(str(raw["image"]), base),
                "craft_type": craft_type,
                "sub_type": sub_type,
                "style_tags": list(style_tags),
            }
        )
    if not samples:
        raise ValueError("标注文件为空")
    return samples


def filter_and_dedupe(
    samples: list[dict[str, Any]],
    root: str | Path,
    *,
    min_width: int = 256,
    min_height: int = 256,
    min_blur_score: float = 1.0,
    duplicate_threshold: int = 5,
) -> tuple[list[SampleRecord], dict[str, Any], dict[str, Any]]:
    """逐张解码校验（可解码/尺寸/清晰度）并做 dHash 去重；返回保留记录与两份报告。"""

    base = Path(root)
    passed: list[SampleRecord] = []
    rejected: list[dict[str, Any]] = []
    for sample in samples:
        image_path = base / sample["image"]
        try:
            image = load_rgb(image_path)
        except (ImageDecodeError, OSError) as exc:
            rejected.append(
                {"sample_id": sample["sample_id"], "reason": f"decode_error:{exc}"}
            )
            continue
        width, height = image.size
        if width < min_width or height < min_height:
            rejected.append(
                {
                    "sample_id": sample["sample_id"],
                    "reason": f"too_small:{width}x{height}",
                }
            )
            continue
        blur = image_blur_score(image)
        if blur < min_blur_score:
            rejected.append(
                {"sample_id": sample["sample_id"], "reason": f"blur:{blur:.4f}"}
            )
            continue
        passed.append(
            SampleRecord(
                sample_id=sample["sample_id"],
                image=sample["image"],
                craft_type=sample["craft_type"],
                sub_type=sample["sub_type"],
                style_tags=list(sample.get("style_tags") or []),
                width=width,
                height=height,
                dhash=dhash_hex(image),
                blur_score=round(blur, 4),
            )
        )

    hash_records = [
        HashRecord(sample_id=item.sample_id, dhash=item.dhash, path=item.image)
        for item in passed
    ]
    duplicate_info = duplicate_report(hash_records, threshold=duplicate_threshold)
    dropped_ids = {
        sample_id
        for group in duplicate_info["duplicate_groups"]
        for sample_id in group["duplicates"]
    }
    kept = [item for item in passed if item.sample_id not in dropped_ids]
    quality_report = {
        "input_count": len(samples),
        "kept_count": len(kept),
        "rejected": rejected,
        "rejected_count": len(rejected),
        "duplicate_dropped_count": len(dropped_ids),
        "criteria": {
            "min_width": min_width,
            "min_height": min_height,
            "min_blur_score": min_blur_score,
            "duplicate_threshold": duplicate_threshold,
        },
    }
    return kept, quality_report, duplicate_info


def build_dataset(
    root: str | Path,
    output_dir: str | Path,
    *,
    annotations_path: str | Path | None = None,
    seed: int = 20261214,
    ratios: tuple[float, float, float] = (0.7, 0.15, 0.15),
) -> dict[str, Any]:
    """执行完整流水线并写出清单文件；返回汇总（不含图片二进制）。"""

    base = Path(root)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    samples = (
        load_annotation_samples(annotations_path, base)
        if annotations_path is not None
        else discover_samples(base)
    )
    kept, quality_report, duplicate_info = filter_and_dedupe(samples, base)

    # 分层按子类划分；测试集只用于最终评估
    item_dicts = [asdict(item) for item in kept]
    splits = stratified_split(
        item_dicts, label_key="sub_type", ratios=ratios, seed=seed
    )

    for split_name, items in splits.items():
        target = out / f"{split_name}.jsonl"
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            for item in items:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    (out / "dedupe_report.json").write_text(
        json.dumps(duplicate_info, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out / "quality_report.json").write_text(
        json.dumps(quality_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    counts_by_sub_type: dict[str, int] = {}
    for item in kept:
        counts_by_sub_type[item.sub_type] = counts_by_sub_type.get(item.sub_type, 0) + 1
    manifest = {
        "dataset_version": "dataset-v1",
        "seed": seed,
        "ratios": {"train": ratios[0], "validation": ratios[1], "test": ratios[2]},
        "total_kept": len(kept),
        "by_sub_type": dict(sorted(counts_by_sub_type.items())),
        "splits": split_summary(splits, label_key="sub_type"),
        "files": {
            "train": "train.jsonl",
            "validation": "validation.jsonl",
            "test": "test.jsonl",
            "dedupe_report": "dedupe_report.json",
            "quality_report": "quality_report.json",
        },
        "notes": "仅元数据清单入库；原始图片需按 image 相对路径另行准备，不提交 Git。",
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="构建图像数据集元数据清单（P2-06~P2-09）"
    )
    parser.add_argument(
        "--root", required=True, help="数据集根目录（<root>/<craft>/<sub_type>/*）"
    )
    parser.add_argument("--out", required=True, help="清单输出目录（不入库原始图片）")
    parser.add_argument("--annotations", default=None, help="可选标注 JSONL 路径")
    parser.add_argument("--seed", type=int, default=20261214)
    args = parser.parse_args(argv)
    manifest = build_dataset(
        args.root, args.out, annotations_path=args.annotations, seed=args.seed
    )
    print(
        json.dumps(
            {"total_kept": manifest["total_kept"], "splits": manifest["splits"]},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    raise SystemExit(main())
