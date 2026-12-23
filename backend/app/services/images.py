"""图片上传安全处理：魔数校验、完整解码、像素限制、元数据清除与重编码（系统架构 5.5）。

服务端不信任扩展名、``Content-Type`` 与前端大小声明：仅接收不超过 1MB 的压缩图，
按文件魔数确认 jpg/png/webp 后完整解码，拒绝截断、像素炸弹与多帧内容；校正显示
方向后重新编码并生成缩略图，不传递 EXIF/IPTC/XMP 等元数据。
"""

from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 1024 * 1024
MIN_DIMENSION = 256
MAX_DIMENSION = 8192
MAX_PIXELS = 40_000_000
THUMBNAIL_SIZE = (512, 512)

_FORMAT_BY_MAGIC = {
    "jpeg": (".jpg", "image/jpeg"),
    "png": (".png", "image/png"),
    "webp": (".webp", "image/webp"),
}
_PIL_FORMAT = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}


class ImageValidationError(ValueError):
    """图片格式、大小、尺寸或内容不合法（接口错误码 40003）。"""


@dataclass(frozen=True)
class SanitizedImage:
    width: int
    height: int
    image_format: str
    extension: str
    content_type: str
    cleaned: bytes
    thumbnail: bytes
    sha256: str

    @property
    def file_size(self) -> int:
        return len(self.cleaned)


def detect_image_format(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    raise ImageValidationError("仅支持 jpg、png、webp 格式图片")


def _to_display_mode(image: Image.Image, image_format: str) -> Image.Image:
    has_alpha = image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info)
    if image_format == "jpeg":
        return image.convert("RGB")
    if image_format == "png":
        return image.convert("RGBA") if has_alpha else image.convert("RGB")
    return image.convert("RGBA") if has_alpha else image.convert("RGB")


def _encode(image: Image.Image, image_format: str) -> bytes:
    buffer = io.BytesIO()
    if image_format == "jpeg":
        image.save(buffer, format="JPEG", quality=90, optimize=True)
    elif image_format == "png":
        image.save(buffer, format="PNG", optimize=True)
    else:
        image.save(buffer, format="WEBP", quality=90, method=4)
    return buffer.getvalue()


def _make_thumbnail(image: Image.Image) -> bytes:
    thumbnail = image.copy()
    thumbnail.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    if thumbnail.mode == "RGBA":
        background = Image.new("RGB", thumbnail.size, (255, 255, 255))
        background.paste(thumbnail, mask=thumbnail.getchannel("A"))
        background.save(buffer, format="JPEG", quality=82, optimize=True)
    else:
        thumbnail.convert("RGB").save(buffer, format="JPEG", quality=82, optimize=True)
    return buffer.getvalue()


def sanitize_image(raw: bytes, *, max_bytes: int = MAX_UPLOAD_BYTES) -> SanitizedImage:
    """校验并清洗上传图片；任何不合规内容抛出 ``ImageValidationError``。"""

    if not raw:
        raise ImageValidationError("图片内容为空")
    if len(raw) > max_bytes:
        raise ImageValidationError("图片大小不得超过 1MB，请压缩后再上传")
    image_format = detect_image_format(raw)
    expected_pil_format = _PIL_FORMAT[image_format]
    extension, content_type = _FORMAT_BY_MAGIC[image_format]

    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(io.BytesIO(raw)) as probe:
                    if probe.format != expected_pil_format:
                        raise ImageValidationError("图片内容与文件格式不匹配")
                    if getattr(probe, "is_animated", False) or getattr(probe, "n_frames", 1) > 1:
                        raise ImageValidationError("不支持多帧或动态图片")
                    width, height = probe.size
                    if width * height > MAX_PIXELS:
                        raise ImageValidationError("图片总像素超过 4000 万限制")
                    probe.verify()
                with Image.open(io.BytesIO(raw)) as image:
                    width, height = image.size
                    if not (MIN_DIMENSION <= width <= MAX_DIMENSION and MIN_DIMENSION <= height <= MAX_DIMENSION):
                        raise ImageValidationError("图片宽高须在 256~8192 像素之间")
                    if width * height > MAX_PIXELS:
                        raise ImageValidationError("图片总像素超过 4000 万限制")
                    image.load()
                    oriented = ImageOps.exif_transpose(image)
                    display = _to_display_mode(oriented, image_format)
                    display.info.clear()
                    cleaned = _encode(display, image_format)
                    if len(cleaned) > max_bytes:
                        raise ImageValidationError("处理后图片超过 1MB 限制，请降低分辨率或质量")
                    thumbnail = _make_thumbnail(display)
                    out_width, out_height = display.size
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
                if isinstance(exc, ImageValidationError):
                    raise
                raise ImageValidationError("图片无法解码或文件已损坏") from exc
            except Image.DecompressionBombError as exc:
                raise ImageValidationError("图片像素过大，已拒绝解码") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit

    if not (MIN_DIMENSION <= out_width <= MAX_DIMENSION and MIN_DIMENSION <= out_height <= MAX_DIMENSION):
        raise ImageValidationError("图片宽高须在 256~8192 像素之间")
    return SanitizedImage(
        width=out_width,
        height=out_height,
        image_format=image_format,
        extension=extension,
        content_type=content_type,
        cleaned=cleaned,
        thumbnail=thumbnail,
        sha256=hashlib.sha256(cleaned).hexdigest(),
    )
