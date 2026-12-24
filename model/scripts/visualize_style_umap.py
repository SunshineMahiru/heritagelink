"""风格特征 UMAP 可视化（P2-16）：读取已训练的风格权重，对清单样本提取 512 维向量并降维可视化。

- 仅在风格投影层已训练（style_meta.json 声明 ``projection_trained=true``）后可用；
- ``umap-learn`` 为按需依赖，缺失时明确报错，不生成占位图或伪造坐标；
- 输出 ``style_umap.json``（坐标与样本标签）与 ``style_umap.png``（按子类着色的散点图）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from model.style.extract import load_style_encoder
from model.train.dataset import read_jsonl
from model.utils.image import load_rgb, preprocess_image

_SUB_TYPE_COLORS: dict[str, tuple[int, int, int]] = {
    "blue_and_white": (52, 102, 179),
    "famille_rose": (214, 89, 120),
    "su_xiu": (46, 153, 88),
    "xiang_xiu": (230, 145, 56),
}


def _import_umap() -> Any:
    try:
        import umap
    except ImportError as exc:
        raise RuntimeError(
            "缺少 umap-learn 依赖：请先安装 umap-learn 再运行风格特征 UMAP 可视化"
        ) from exc
    return umap


def _render_scatter(points: list[dict[str, Any]], target: Path) -> Path:
    """用 PIL 绘制子类着色散点图（无 matplotlib 依赖，不渲染中文标签）。"""

    width, height, margin = 640, 480, 48
    if not points:
        raise ValueError("没有可绘制的 UMAP 点")
    xs = [float(point["x"]) for point in points]
    ys = [float(point["y"]) for point in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)
    canvas = Image.new("RGB", (width, height), (250, 250, 252))
    draw = ImageDraw.Draw(canvas)
    for point in points:
        px = margin + (float(point["x"]) - min_x) / span_x * (width - 2 * margin)
        py = height - margin - (float(point["y"]) - min_y) / span_y * (height - 2 * margin)
        color = _SUB_TYPE_COLORS.get(str(point["sub_type"]), (120, 120, 120))
        radius = 6
        draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius), fill=color, outline=(40, 40, 40)
        )
    legend_x, legend_y = margin, margin
    for sub_type, color in _SUB_TYPE_COLORS.items():
        draw.rectangle(
            (legend_x, legend_y, legend_x + 12, legend_y + 12), fill=color, outline=(40, 40, 40)
        )
        draw.text((legend_x + 18, legend_y - 2), sub_type, fill=(40, 40, 40))
        legend_y += 18
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, format="PNG")
    return target


def project_style_umap(
    *,
    dataset_root: str | Path,
    manifest_dir: str | Path,
    weights_dir: str | Path,
    output_dir: str | Path,
    split: str = "validation",
    max_samples: int | None = None,
    n_neighbors: int = 15,
    min_dist: float = 0.1,
    random_state: int = 20261224,
) -> dict[str, Any]:
    """提取风格向量并做 UMAP 二维投影；返回坐标文件与图片路径及样本数。"""

    umap = _import_umap()
    encoder, meta = load_style_encoder(weights_dir)
    import torch

    root = Path(dataset_root)
    manifest_path = Path(manifest_dir)
    out = Path(output_dir)
    items = read_jsonl(manifest_path / f"{split}.jsonl")
    if max_samples is not None:
        items = items[:max_samples]
    if not items:
        raise ValueError(f"{split} 划分没有样本，无法做 UMAP 可视化")

    vectors: list[np.ndarray] = []
    with torch.no_grad():
        for item in items:
            image = load_rgb(root / item["image"])
            tensor = torch.from_numpy(preprocess_image(image)).float().unsqueeze(0)
            vectors.append(encoder(tensor)[0].cpu().numpy().astype(np.float32))
    matrix = np.asarray(vectors, dtype=np.float32)
    neighbors = max(2, min(n_neighbors, max(2, len(items) - 1)))
    reducer = umap.UMAP(
        n_components=2,
        n_neighbors=neighbors,
        min_dist=min_dist,
        metric="cosine",
        random_state=random_state,
    )
    coords = reducer.fit_transform(matrix)
    points = [
        {
            "sample_id": str(item["sample_id"]),
            "craft_type": str(item["craft_type"]),
            "sub_type": str(item["sub_type"]),
            "style_tags": list(item.get("style_tags") or []),
            "x": round(float(pos[0]), 6),
            "y": round(float(pos[1]), 6),
        }
        for item, pos in zip(items, coords, strict=False)
    ]
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "style_umap.json"
    payload = {
        "model_version": meta.get("model_version"),
        "style_embedding_model": meta.get("model_name") or "vit-style",
        "split": split,
        "sample_count": len(points),
        "umap": {
            "n_neighbors": neighbors,
            "min_dist": min_dist,
            "metric": "cosine",
            "random_state": random_state,
        },
        "points": points,
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    png_path = _render_scatter(points, out / "style_umap.png")
    return {
        "sample_count": len(points),
        "umap_json": str(json_path),
        "umap_image": str(png_path),
        "model_version": meta.get("model_version"),
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="风格特征 UMAP 降维可视化（P2-16）")
    parser.add_argument("--dataset-root", required=True)
    parser.add_argument("--manifest-dir", required=True)
    parser.add_argument("--weights-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--max-samples", type=int, default=None)
    parser.add_argument("--n-neighbors", type=int, default=15)
    parser.add_argument("--min-dist", type=float, default=0.1)
    parser.add_argument("--random-state", type=int, default=20261224)
    args = parser.parse_args(argv)
    result = project_style_umap(
        dataset_root=args.dataset_root,
        manifest_dir=args.manifest_dir,
        weights_dir=args.weights_dir,
        output_dir=args.output_dir,
        split=args.split,
        max_samples=args.max_samples,
        n_neighbors=args.n_neighbors,
        min_dist=args.min_dist,
        random_state=args.random_state,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
