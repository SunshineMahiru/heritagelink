"""生成上传与接口边界测试素材（TD-06 / TD-08 / TD-09）。

对应《测试数据需求清单》：
- TD-06 边界与异常文件：4.9MB / 5MB / 5.1MB 原图、≤1MB 压缩图、>1MB 文件、gif/bmp、扩展名伪装、损坏图片
- TD-08 尺寸与像素边界图：宽高 256 与 8192 边界、总像素 >4000 万
- TD-09 含 EXIF 元数据图片：设备/时间等信息（用于验证上传清洗与 EXIF 清除）

约定：
- 生成的二进制素材不提交 Git（默认输出到 tests/fixtures/out/，已在 .gitignore 忽略）；
- 依赖 Pillow（测试侧工具，非后端运行时依赖）：`pip install pillow`；
- 脚本可重复执行，每次覆盖输出目录；同一天生成结果字节稳定（便于复现）。

用法：
    python tests/fixtures/generate_upload_fixtures.py
    python tests/fixtures/generate_upload_fixtures.py --out tests/fixtures/out
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

MB = 1024 * 1024
FIXTURE_VERSION = "0.1"


def _base_jpeg(width: int = 1024, height: int = 768, quality: int = 85) -> bytes:
    """生成一张内容有纹理的基础 JPEG（避免纯色导致压缩后过小）。"""
    img = Image.new("RGB", (width, height), (238, 232, 220))
    draw = ImageDraw.Draw(img)
    for i in range(0, width, 37):
        draw.line([(i, 0), (i, height)], fill=(80 + i % 120, 110, 160), width=3)
    for j in range(0, height, 29):
        draw.line([(0, j), (width, j)], fill=(200, 120 + j % 90, 90), width=2)
    draw.rectangle([width // 4, height // 4, width * 3 // 4, height * 3 // 4], outline=(40, 40, 60), width=6)
    import io

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _pad_to_size(data: bytes, target: int) -> bytes:
    """在 JPEG EOI 之后补 0x00 到目标字节数（解码器忽略尾部填充；用于精确构造体积边界）。"""
    if len(data) >= target:
        raise ValueError(f"base jpeg {len(data)} bytes already >= target {target}; lower quality or size")
    return data + b"\x00" * (target - len(data))


def _save_exif_jpeg(path: Path, width: int = 800, height: int = 600) -> dict:
    """写入带设备/时间等 EXIF 字段的合法 JPEG（若 Pillow 支持 GPS IFD 一并写入）。"""
    img = Image.new("RGB", (width, height), (230, 220, 205))
    draw = ImageDraw.Draw(img)
    draw.ellipse([width // 5, height // 5, width * 4 // 5, height * 4 // 5], fill=(70, 110, 170))
    exif = Image.Exif()
    exif[0x010F] = "HeritageLinkTestCam"  # Make
    exif[0x0110] = "Fixture-X1"  # Model
    exif[0x0131] = f"HeritageLink-Fixtures/{FIXTURE_VERSION}"  # Software
    exif[0x0132] = "2026:12:18 10:00:00"  # DateTime
    exif[0x9003] = "2026:12:18 10:00:00"  # DateTimeOriginal（Exif 子 IFD）
    gps_written = False
    try:
        gps = exif.get_ifd(0x8825)  # GPSInfo IFD
        gps[1] = "N"  # GPSLatitudeRef
        gps[2] = (28.0, 11.0, 0.0)  # GPSLatitude（示意）
        gps[3] = "E"  # GPSLongitudeRef
        gps[4] = (112.0, 58.0, 0.0)  # GPSLongitude（示意）
        gps_written = True
    except Exception:  # pragma: no cover - 取决于 Pillow 版本
        gps_written = False
    img.save(path, format="JPEG", quality=88, exif=exif)
    return {"exif_gps_written": gps_written}


def _dims_png(path: Path, width: int, height: int) -> None:
    """生成指定尺寸的轻量灰度 PNG（JPEG 不支持 >65535 或超大尺寸限制，统一用 PNG）。"""
    mode = "L"
    img = Image.new(mode, (width, height), 200)
    # 画一些结构，避免整块纯色压缩后过小且便于人工辨认方向
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, min(120, width - 1), min(120, height - 1)], fill=30)
    img.save(path, format="PNG", optimize=True)


def generate(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {
        "fixture_version": FIXTURE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "测试素材由脚本生成，不提交 Git；体积类文件在 JPEG EOI 后补零至目标字节数",
        "items": [],
    }

    def add(path: Path, td: str, purpose: str, **extra) -> None:
        entry = {"file": path.name, "td": td, "purpose": purpose, "bytes": path.stat().st_size}
        entry.update(extra)
        manifest["items"].append(entry)

    base = _base_jpeg()

    # ---- TD-06 体积边界（页面层 5MB 上下；服务端层 1MB 上下）----
    for name, target, purpose in [
        ("raw_4_9MB.jpg", int(4.9 * MB), "≤5MB 页面可接收原图（4.9MB）"),
        ("raw_5_0MB.jpg", 5 * MB, "5MB 页面边界值（应通过页面校验并压缩）"),
        ("raw_5_1MB.jpg", int(5.1 * MB), ">5MB 页面应拒绝（5.1MB）"),
        ("compressed_0_9MB.jpg", int(0.9 * MB), "≤1MB 服务端可接收压缩图"),
        ("over_1MB.jpg", int(1.1 * MB), ">1MB 服务端应返回 400/40003"),
    ]:
        p = out_dir / name
        p.write_bytes(_pad_to_size(base, target))
        add(p, "TD-06", purpose, expected_bytes=target)

    # ---- TD-06 格式与异常文件 ----
    gif = out_dir / "sample.gif"
    Image.new("P", (320, 240), 3).save(gif, format="GIF")
    add(gif, "TD-06", "非白名单格式 gif，应返回 400/40003")

    bmp = out_dir / "sample.bmp"
    Image.new("RGB", (320, 240), (160, 120, 80)).save(bmp, format="BMP")
    add(bmp, "TD-06", "非白名单格式 bmp，应返回 400/40003")

    webp = out_dir / "sample.webp"
    Image.new("RGB", (320, 240), (90, 140, 190)).save(webp, format="WEBP", quality=80)
    add(webp, "TD-06", "白名单格式 webp 正常样本")

    fake = out_dir / "fake_jpg.jpg"
    fake.write_bytes(b"This is not an image, only plain text renamed to .jpg\n" * 8)
    add(fake, "TD-06", "扩展名伪装为 .jpg 的文本文件，应返回 400/40003")

    corrupt = out_dir / "corrupted.jpg"
    corrupt.write_bytes(base[:180])
    add(corrupt, "TD-06", "截断损坏的 JPEG（仅保留文件头），应返回 400/40003")

    # ---- TD-08 尺寸与像素边界（宽高 256 / 8192；总像素 > 4000 万）----
    for name, w, h, purpose in [
        ("dim_255x255.png", 255, 255, "低于最小边 256 的边界外样本"),
        ("dim_256x256.png", 256, 256, "最小边 256 边界内样本"),
        ("dim_8192x1024.png", 8192, 1024, "宽 8192 边界内样本（8,388,608 像素）"),
        ("dim_1024x8192.png", 1024, 8192, "高 8192 边界内样本（8,388,608 像素）"),
        ("dim_8193x1024.png", 8193, 1024, "宽超过 8192 的边界外样本"),
        ("dim_8000x5200_41m.png", 8000, 5200, "总像素 41,600,000 > 4000 万，应拒绝"),
    ]:
        p = out_dir / name
        _dims_png(p, w, h)
        add(p, "TD-08", purpose, width=w, height=h, pixels=w * h)

    # ---- TD-09 含 EXIF 的合法图片 ----
    exif_path = out_dir / "exif_gps_device.jpg"
    info = _save_exif_jpeg(exif_path)
    add(exif_path, "TD-09", "含 Make/Model/DateTime 等 EXIF 的合法 JPEG（用于验证 EXIF 清除）", **info)

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    default_out = Path(__file__).resolve().parent / "out"
    parser = argparse.ArgumentParser(description="生成 TD-06/TD-08/TD-09 测试素材")
    parser.add_argument("--out", default=str(default_out), help="输出目录（默认 tests/fixtures/out）")
    parser.add_argument("--clean", action="store_true", help="生成前清空输出目录")
    args = parser.parse_args()

    out = Path(args.out)
    if args.clean and out.exists():
        shutil.rmtree(out)
    manifest = generate(out)
    total = sum(i["bytes"] for i in manifest["items"])
    print(f"[ok] {len(manifest['items'])} 个素材 -> {out}")
    print(f"[ok] 合计 {total / MB:.2f} MB；清单 -> {out / 'manifest.json'}")
    for item in manifest["items"]:
        print(f"  {item['td']}  {item['file']:<28} {item['bytes'] / MB:8.3f} MB  {item['purpose']}")


if __name__ == "__main__":
    main()
