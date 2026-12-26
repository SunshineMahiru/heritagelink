"""Grad-CAM 可解释性分析（P2-19）：基于最后卷积特征图生成热力图叠加图。

仅在主模型（PyTorch）可用时运行；无模型权重或缺少 torch 时明确报错，不输出伪造热力图。
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from model.taxonomy import (
    CRAFT_SUB_TYPES,
    SUB_TYPE_LABEL_NAMES,
    SUB_TYPE_TO_CRAFT,
)
from model.utils.image import load_rgb, preprocess_image
from model.utils.weights import require_weights


def _colormap(values: np.ndarray) -> np.ndarray:
    """简单蓝-绿-黄-红渐变（0~1 → RGB uint8）。"""

    clipped = np.clip(values, 0.0, 1.0)
    red = np.clip(1.5 - np.abs(4 * clipped - 3), 0, 1)
    green = np.clip(1.5 - np.abs(4 * clipped - 2), 0, 1)
    blue = np.clip(1.5 - np.abs(4 * clipped - 1), 0, 1)
    return (np.stack([red, green, blue], axis=-1) * 255).astype(np.uint8)


def compute_gradcam(
    model: Any,
    image: Image.Image,
    *,
    target_index: int,
    device: str = "cpu",
) -> tuple[np.ndarray, float]:
    """返回 (归一化热力图 H×W，目标类置信度)；target_index 为全局子类索引（0~3）。

    级联分类下按目标子类所属工艺大类选择对应的子类分类器计算 Grad-CAM 梯度。
    """

    import torch

    target_sub_type = SUB_TYPE_LABEL_NAMES[target_index]
    craft_type = SUB_TYPE_TO_CRAFT[target_sub_type]
    local_target = CRAFT_SUB_TYPES[craft_type].index(target_sub_type)
    input_tensor = (
        torch.from_numpy(preprocess_image(image)).float().unsqueeze(0).to(device)
    )
    activations: list[Any] = []
    gradients: list[Any] = []

    def forward_hook(_module, _inputs, output):
        activations.append(output)

    def backward_hook(_module, _grad_input, grad_output):
        gradients.append(grad_output[0])

    handle_forward = model.head_conv.register_forward_hook(forward_hook)
    handle_backward = model.head_conv.register_full_backward_hook(backward_hook)
    try:
        model.zero_grad(set_to_none=True)
        logits = model(input_tensor)["subtypes"][craft_type]
        score = logits[0, local_target]
        score.backward()
        confidence = float(torch.softmax(logits.detach(), dim=1)[0, local_target])
    finally:
        handle_forward.remove()
        handle_backward.remove()
    if not activations or not gradients or gradients[0] is None:
        raise RuntimeError("未捕获到 Grad-CAM 特征图或梯度")
    activation = activations[0].detach()[0].cpu().numpy()
    gradient = gradients[0].detach()[0].cpu().numpy()
    weights = gradient.mean(axis=(1, 2), keepdims=True)
    cam = np.maximum((weights * activation).sum(axis=0), 0.0)
    if cam.max() > 0:
        cam = cam / cam.max()
    return cam, confidence


def render_gradcam_overlay_image(
    cam: np.ndarray, image: Image.Image, *, alpha: float = 0.45
) -> Image.Image:
    """把热力图双线性放大并与原图叠加，返回 PNG 可编码的叠加图像。"""

    base = image.convert("RGB")
    heat = Image.fromarray((np.clip(cam, 0, 1) * 255).astype(np.uint8), mode="L")
    heat = heat.resize(base.size, Image.Resampling.BILINEAR)
    heat = heat.resize((64, 64), Image.Resampling.BILINEAR).resize(
        base.size, Image.Resampling.BILINEAR
    )
    values = np.asarray(heat, dtype=np.float32) / 255.0
    color = Image.fromarray(_colormap(values), mode="RGB")
    return Image.blend(base, color, alpha)


def render_gradcam_overlay_png(
    cam: np.ndarray, image: Image.Image, *, alpha: float = 0.45
) -> bytes:
    """返回热力图叠加的 PNG 字节流（供推理服务落盘或内联输出）。"""

    import io

    buffer = io.BytesIO()
    render_gradcam_overlay_image(cam, image, alpha=alpha).save(buffer, format="PNG")
    return buffer.getvalue()


def save_gradcam_overlay(
    cam: np.ndarray,
    image: Image.Image,
    output_path: str | Path,
    *,
    alpha: float = 0.45,
) -> Path:
    """将热力图双线性放大并与原图叠加保存为 PNG。"""

    blended = render_gradcam_overlay_image(cam, image, alpha=alpha)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    blended.save(target, format="PNG")
    return target


def run_gradcam_for_image(
    *,
    weights_dir: str | Path,
    image_path: str | Path,
    output_path: str | Path,
    target: str | None = None,
) -> dict[str, Any]:
    require_weights(weights_dir)
    import torch

    from model.train.efficientnet_se import EfficientNetB0SE

    weights_path = Path(weights_dir)
    checkpoint = torch.load(
        weights_path / "efficientnet_b0_se.pt", map_location="cpu", weights_only=False
    )
    model = EfficientNetB0SE(
        num_craft=len(checkpoint["craft_labels"]),
        num_style=sum(len(tags) for tags in checkpoint["style_labels"].values()),
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    for parameter in model.parameters():
        parameter.requires_grad_(True)
    image = load_rgb(image_path)
    index = SUB_TYPE_LABEL_NAMES.index(target) if target else 0
    cam, confidence = compute_gradcam(model, image, target_index=index)
    saved = save_gradcam_overlay(cam, image, output_path)
    return {
        "image": str(image_path),
        "output": str(saved),
        "target": SUB_TYPE_LABEL_NAMES[index],
        "confidence": round(confidence, 4),
    }


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(description="生成 Grad-CAM 热力图叠加图")
    parser.add_argument("--weights-dir", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--target", default=None)
    args = parser.parse_args(argv)
    result = run_gradcam_for_image(
        weights_dir=args.weights_dir,
        image_path=args.image,
        output_path=args.output,
        target=args.target,
    )
    print(result)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
