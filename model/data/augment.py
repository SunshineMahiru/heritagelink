"""数据增强（P2-10）：训练期随机翻转、小角度旋转、亮度/对比度扰动与随机裁剪。"""

from __future__ import annotations

import random

from PIL import Image, ImageEnhance

from model.utils.image import resize_center_crop


def augment_image(
    image: Image.Image,
    rng: random.Random,
    *,
    size: int = 224,
    horizontal_flip: bool = True,
    rotation_degrees: float = 12.0,
    brightness_delta: float = 0.15,
    contrast_delta: float = 0.15,
) -> Image.Image:
    """返回增强后的 ``size×size`` RGB 图片；同一 ``rng`` 序列结果可复现。"""

    if image.mode != "RGB":
        image = image.convert("RGB")
    result = image
    if horizontal_flip and rng.random() < 0.5:
        result = result.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if rotation_degrees > 0 and rng.random() < 0.5:
        angle = rng.uniform(-rotation_degrees, rotation_degrees)
        result = result.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False)
    if brightness_delta > 0 and rng.random() < 0.5:
        factor = 1 + rng.uniform(-brightness_delta, brightness_delta)
        result = ImageEnhance.Brightness(result).enhance(factor)
    if contrast_delta > 0 and rng.random() < 0.5:
        factor = 1 + rng.uniform(-contrast_delta, contrast_delta)
        result = ImageEnhance.Contrast(result).enhance(factor)
    return resize_center_crop(result, size)


def augmentation_plan(*, seed: int = 20261224, epochs: int = 3) -> list[dict]:
    """输出可审计的增强计划（随机种子与 transform 集合），供训练元数据与报告引用。"""

    plan = []
    for epoch in range(1, epochs + 1):
        plan.append(
            {
                "epoch": epoch,
                "seed": seed + epoch,
                "transforms": [
                    "horizontal_flip(p=0.5)",
                    "rotation(±12°, p=0.5)",
                    "brightness(±15%, p=0.5)",
                    "contrast(±15%, p=0.5)",
                    "resize_center_crop(224)",
                ],
            }
        )
    return plan
