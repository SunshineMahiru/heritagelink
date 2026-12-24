"""图像读取、校验与与后端一致的预处理。

推理服务接收的是后端短期签名 URL 指向的已清洗图片（jpg/png/webp，≤1MB，宽高 256~8192）；
训练与评估侧做相同归一化：EXIF 方向校正 → RGB → 缩放/中心裁剪到 224×224 → ImageNet 均值方差标准化。
"""

from __future__ import annotations

import hashlib
import io
import warnings
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from ..taxonomy import IMAGE_MEAN, IMAGE_SIZE, IMAGE_STD

MAX_DECODE_PIXELS = 40_000_000
_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


class ImageDecodeError(ValueError):
    """图片无法解码、格式不支持或尺寸超限。"""


def decode_image_bytes(
    raw: bytes, *, max_pixels: int = MAX_DECODE_PIXELS
) -> Image.Image:
    """严格解码单帧图片并校正 EXIF 方向；拒绝截断、像素炸弹与多帧内容。"""

    if not raw:
        raise ImageDecodeError("图片内容为空")
    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(io.BytesIO(raw)) as probe:
                    if probe.format not in _ALLOWED_FORMATS:
                        raise ImageDecodeError(f"不支持的图片格式：{probe.format}")
                    if (
                        getattr(probe, "is_animated", False)
                        or getattr(probe, "n_frames", 1) > 1
                    ):
                        raise ImageDecodeError("不支持多帧或动态图片")
                    width, height = probe.size
                    if width * height > max_pixels:
                        raise ImageDecodeError("图片总像素超过限制")
                    if width < 64 or height < 64:
                        raise ImageDecodeError("图片尺寸过小，无法用于模型分析")
                    probe.verify()
                with Image.open(io.BytesIO(raw)) as image:
                    image.load()
                    oriented = ImageOps.exif_transpose(image)
                    return oriented.convert("RGB")
            except ImageDecodeError:
                raise
            except Image.DecompressionBombError as exc:
                raise ImageDecodeError("图片像素过大，已拒绝解码") from exc
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
                raise ImageDecodeError("图片无法解码或文件已损坏") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit


def load_rgb(path: str | Path) -> Image.Image:
    return decode_image_bytes(Path(path).read_bytes())


def resize_center_crop(image: Image.Image, size: int = IMAGE_SIZE) -> Image.Image:
    """短边等比缩放到 ``size`` 后中心裁剪为 ``size×size``（EfficientNet 常用评估预处理）。"""

    if image.mode != "RGB":
        image = image.convert("RGB")
    width, height = image.size
    scale = size / min(width, height)
    new_width = max(size, int(round(width * scale)))
    new_height = max(size, int(round(height * scale)))
    resized = image.resize((new_width, new_height), Image.Resampling.BILINEAR)
    left = (new_width - size) // 2
    top = (new_height - size) // 2
    return resized.crop((left, top, left + size, top + size))


def image_to_array(image: Image.Image, *, size: int = IMAGE_SIZE) -> np.ndarray:
    """返回 float32 的 CHW 张量（0~1 原始像素，未经均值方差标准化），用于增强与基线特征。"""

    prepared = resize_center_crop(image, size)
    array = np.asarray(prepared, dtype=np.float32) / 255.0
    return np.transpose(array, (2, 0, 1)).copy()


def normalize_array(chw: np.ndarray) -> np.ndarray:
    mean = np.asarray(IMAGE_MEAN, dtype=np.float32).reshape(3, 1, 1)
    std = np.asarray(IMAGE_STD, dtype=np.float32).reshape(3, 1, 1)
    return ((chw - mean) / std).astype(np.float32)


def preprocess_image(image: Image.Image, *, size: int = IMAGE_SIZE) -> np.ndarray:
    """单张图片 → 标准化后的 CHW float32（供 numpy 模型与推理服务使用）。"""

    return normalize_array(image_to_array(image, size=size))


def preprocess_batch(
    images: Iterable[Image.Image], *, size: int = IMAGE_SIZE
) -> np.ndarray:
    arrays = [preprocess_image(image, size=size) for image in images]
    if not arrays:
        raise ValueError("图片批次不能为空")
    return np.stack(arrays, axis=0)


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_blur_score(image: Image.Image) -> float:
    """基于拉普拉斯算子的清晰度分数（方差越大越清晰），用于 P2-07 质量过滤。"""

    resized = resize_center_crop(image, 256).convert("L")
    gray = np.asarray(resized, dtype=np.float32)
    laplacian = (
        gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
        - 4.0 * gray[1:-1, 1:-1]
    )
    return float(np.var(laplacian))
