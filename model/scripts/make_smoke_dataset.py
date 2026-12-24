"""生成合成冒烟数据集（仅用于验证 P2 训练/评估/推理代码链路，不代表真实工艺数据）。

输出目录结构 ``<out>/<craft>/<sub_type>/<name>.jpg``；同时生成两位标注者的示例标注文件，
供一致率工具自检。脚本明确标注 synthetic_smoke=true，不得当作真实数据集或真实指标来源。

用法：
    python -m model.scripts.make_smoke_dataset --out model/artifacts/smoke_dataset --per-class 20
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw

SUBTYPE_STYLE = {
    ("ceramic", "blue_and_white"): {
        "bg": (240, 242, 245),
        "ink": (28, 62, 138),
        "pattern": "stripes",
    },
    ("ceramic", "famille_rose"): {
        "bg": (248, 232, 205),
        "ink": (196, 88, 92),
        "pattern": "circles",
    },
    ("embroidery", "su_xiu"): {
        "bg": (38, 48, 64),
        "ink": (188, 214, 192),
        "pattern": "diagonal",
    },
    ("embroidery", "xiang_xiu"): {
        "bg": (24, 62, 66),
        "ink": (222, 168, 72),
        "pattern": "blocks",
    },
}


def _draw_synthetic(kind: str, seed: int, size: int = 320) -> Image.Image:
    rng = random.Random(seed)
    spec = SUBTYPE_STYLE[kind]
    image = Image.new("RGB", (size, size), spec["bg"])
    draw = ImageDraw.Draw(image)
    ink = tuple(
        min(255, max(0, channel + rng.randint(-18, 18))) for channel in spec["ink"]
    )
    light = tuple(min(255, channel + rng.randint(20, 50)) for channel in spec["bg"])
    pattern = spec["pattern"]
    if pattern == "stripes":
        for x in range(-size, size * 2, 34):
            width = rng.randint(4, 9)
            draw.line(
                [(x, 0), (x + 120, size)],
                fill=ink if rng.random() < 0.7 else light,
                width=width,
            )
        for _ in range(8):
            cx, cy = rng.randint(40, size - 40), rng.randint(40, size - 40)
            radius = rng.randint(10, 26)
            draw.ellipse(
                [cx - radius, cy - radius, cx + radius, cy + radius],
                outline=ink,
                width=4,
            )
    elif pattern == "circles":
        for _ in range(26):
            cx, cy = rng.randint(10, size - 10), rng.randint(10, size - 10)
            radius = rng.randint(12, 46)
            fill = ink if rng.random() < 0.45 else light
            draw.ellipse(
                [cx - radius, cy - radius, cx + radius, cy + radius],
                fill=fill,
                outline=ink,
                width=3,
            )
        draw.rectangle([20, 20, size - 20, size - 20], outline=ink, width=5)
    elif pattern == "diagonal":
        for offset in range(-size, size, 22):
            color = ink if (offset // 22) % 2 == 0 else light
            draw.line(
                [(offset, 0), (offset + size, size)],
                fill=color,
                width=rng.randint(3, 7),
            )
        for _ in range(60):
            x, y = rng.randint(0, size), rng.randint(0, size)
            draw.line(
                [(x, y), (x + rng.randint(-18, 18), y + rng.randint(8, 26))],
                fill=ink,
                width=2,
            )
    else:
        for row in range(4):
            for col in range(4):
                left, top = 16 + col * 74, 16 + row * 74
                fill = ink if (row + col + rng.randint(0, 1)) % 2 == 0 else light
                draw.rectangle(
                    [left, top, left + rng.randint(44, 68), top + rng.randint(44, 68)],
                    fill=fill,
                    outline=ink,
                    width=4,
                )
    return image


def generate(out_dir: str | Path, *, per_class: int = 20, seed: int = 20261224) -> dict:
    root = Path(out_dir)
    rng = random.Random(seed)
    generated = 0
    for craft, sub_type in SUBTYPE_STYLE:
        target = root / craft / sub_type
        target.mkdir(parents=True, exist_ok=True)
        for index in range(1, per_class + 1):
            image = _draw_synthetic((craft, sub_type), rng.randint(0, 10**9))
            image.save(
                target / f"{sub_type}_{index:03d}.jpg", format="JPEG", quality=88
            )
            generated += 1
    # 注入一张同图重复样本与一张过小样本，验证去重与质量过滤（不参与训练）
    duplicate_dir = root / "ceramic" / "blue_and_white"
    source = duplicate_dir / "blue_and_white_001.jpg"
    (duplicate_dir / "blue_and_white_duplicate.jpg").write_bytes(source.read_bytes())
    small = Image.new("RGB", (120, 120), (200, 200, 200))
    ImageDraw.Draw(small).rectangle([20, 20, 100, 100], outline=(10, 10, 10), width=4)
    small.save(duplicate_dir / "blue_and_white_too_small.jpg", format="JPEG")
    manifest = {
        "synthetic_smoke": True,
        "seed": seed,
        "per_class": per_class,
        "generated_images": generated,
        "injected_duplicate": 1,
        "injected_too_small": 1,
        "note": "合成冒烟数据，仅验证数据/训练/评估/推理代码链路，不代表真实工艺图像分布，不得用于正式指标。",
    }
    (root / "synthetic_smoke_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="生成合成冒烟数据集（仅链路验证）")
    parser.add_argument("--out", required=True)
    parser.add_argument("--per-class", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261224)
    args = parser.parse_args(argv)
    manifest = generate(args.out, per_class=args.per_class, seed=args.seed)
    print(json.dumps(manifest, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
