"""风格特征提取（P2-16）：ViT-B/16 编码器 + 512 维投影层。

选型对齐：骨干为 torchvision ``vit_b_16``（768 维、14×14=196 patch + CLS token，
内置可学习位置编码 ``encoder.pos_embedding`` 形状 (1, 197, 768)），支持加载
ImageNet 预训练权重（``pretrained=True``）；投影层 ``Linear(768, 512)`` 输出归一化
512 维风格向量。

投影层训练见 ``model/style/train.py``（输出 ``vit_style.pt`` 与 ``style_meta.json``），
UMAP 可视化见 ``model/scripts/visualize_style_umap.py``（``umap-learn`` 按需依赖）。
投影层未训练完成或权重缺失时抛出 ``StyleModelNotReady``（STYLE_MODEL_NOT_READY），
不生成随机向量；只有清单声明 ``projection_trained=true`` 且权重校验通过才返回向量。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from model.utils.image import preprocess_image
from model.utils.weights import require_weights

STYLE_VECTOR_DIM = 512
STYLE_BACKBONE_NAME = "vit_b_16"
STYLE_EMBEDDING_DIM = 768
STYLE_IMAGE_SIZE = 224
STYLE_PATCH_SIZE = 16
STYLE_MODEL_NAME = "vit-b16-style"


class StyleModelNotReady(RuntimeError):
    code = "STYLE_MODEL_NOT_READY"


def build_vit_style_encoder(
    *,
    pretrained: bool = False,
    image_size: int = STYLE_IMAGE_SIZE,
    patch_size: int = STYLE_PATCH_SIZE,
    embedding_dim: int = STYLE_EMBEDDING_DIM,
) -> Any:
    """构建 ViT-B/16 风格编码器（位置编码 + 768 维骨干 + 512 维投影头）；需 torch/torchvision。

    - 骨干使用 torchvision ``vit_b_16``：patch embedding → 拼接 CLS token → 加上可学习位置编码
      ``encoder.pos_embedding`` → 12 层 Transformer Encoder → CLS 输出（768 维）；
    - ``pretrained=True`` 加载 torchvision ``IMAGENET1K_V1`` 预训练骨干权重（224×224 输入，
      仅加载骨干，投影头重新初始化，用于后续风格投影有标签微调）；注意 ``IMAGENET1K_SWAG_E2E_V1``
      权重为 384×384 分辨率，与本模块 224 输入及位置编码形状不一致，不能用于此路径；
    - 仅支持 ViT-B/16 固定规格（224/16/768），其它参数直接拒绝，避免再次静默偏离选型。
    """

    if (image_size, patch_size, embedding_dim) != (
        STYLE_IMAGE_SIZE,
        STYLE_PATCH_SIZE,
        STYLE_EMBEDDING_DIM,
    ):
        raise ValueError(
            f"风格编码器固定为 ViT-B/16（image_size=224, patch_size=16, embedding_dim=768），"
            f"收到 image_size={image_size}, patch_size={patch_size}, embedding_dim={embedding_dim}"
        )
    import torch
    from torch import nn

    try:
        from torchvision.models import ViT_B_16_Weights, vit_b_16
    except ImportError as exc:  # pragma: no cover - 取决于训练环境
        raise StyleModelNotReady(
            "STYLE_MODEL_NOT_READY：缺少 torchvision，无法构建 ViT-B/16 风格编码器"
        ) from exc

    # 必须使用 224×224 的 IMAGENET1K_V1；SWAG_E2E_V1 为 384 输入（位置编码 577），会导致前向报错
    weights = ViT_B_16_Weights.IMAGENET1K_V1 if pretrained else None
    try:
        backbone = vit_b_16(weights=weights)
    except Exception as exc:
        raise StyleModelNotReady(
            f"STYLE_MODEL_NOT_READY：ViT-B/16 预训练权重加载失败（{exc}）"
        ) from exc

    class ViTStyleEncoder(nn.Module):
        def __init__(self, vit: nn.Module) -> None:
            super().__init__()
            self.backbone = vit
            self.backbone.heads = nn.Identity()
            self.projection = nn.Linear(vit.hidden_dim, STYLE_VECTOR_DIM)
            self.image_size = image_size
            self.patch_size = patch_size
            self.embedding_dim = embedding_dim
            self.has_positional_encoding = tuple(
                self.backbone.encoder.pos_embedding.shape
            ) == (
                1,
                1 + (image_size // patch_size) ** 2,
                embedding_dim,
            )

        def forward(self, inputs: torch.Tensor) -> torch.Tensor:
            # torchvision VisionTransformer.forward 内部完成 patch 展开、CLS 拼接与位置编码相加
            features = self.backbone(inputs)
            return torch.nn.functional.normalize(self.projection(features), dim=-1)

    return ViTStyleEncoder(backbone)


def load_style_encoder(weights_dir: str | Path) -> tuple[Any, dict[str, Any]]:
    """校验权重清单与元数据；未训练投影层时拒绝加载。"""

    root = Path(weights_dir)
    manifest = require_weights(root)
    meta_path = root / "style_meta.json"
    if not meta_path.is_file():
        raise StyleModelNotReady("STYLE_MODEL_NOT_READY：缺少风格模型元数据")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not (meta.get("projection_trained") is True and meta.get("trained") is True):
        raise StyleModelNotReady("STYLE_MODEL_NOT_READY：投影层尚未完成训练")
    checkpoint_path = root / "vit_style.pt"
    if not checkpoint_path.is_file():
        raise StyleModelNotReady("STYLE_MODEL_NOT_READY：缺少风格模型权重")
    try:
        import torch

        encoder = build_vit_style_encoder()
        encoder.load_state_dict(
            torch.load(checkpoint_path, map_location="cpu", weights_only=False)
        )
        encoder.eval()
    except Exception as exc:
        raise StyleModelNotReady("STYLE_MODEL_NOT_READY：风格模型权重无法加载") from exc
    return encoder, {**meta, "model_version": manifest.get("model_version")}


def extract_style_vector(
    image: Image.Image, *, weights_dir: str | Path
) -> dict[str, Any]:
    """提取归一化 512 维风格向量；未训练则抛 ``StyleModelNotReady``，不使用随机初始化顶替。"""

    encoder, meta = load_style_encoder(weights_dir)
    import torch

    tensor = torch.from_numpy(preprocess_image(image)).float().unsqueeze(0)
    with torch.no_grad():
        vector = encoder(tensor)[0].numpy().astype(np.float32)
    return {
        "style_vector": [round(float(value), 6) for value in vector.tolist()],
        "style_embedding_model": str(meta.get("model_name") or "vit-style"),
        "style_embedding_version": str(meta.get("model_version") or "v1"),
    }


def style_vector_is_valid(vector: list[float] | None) -> bool:
    return (
        isinstance(vector, list)
        and len(vector) == STYLE_VECTOR_DIM
        and all(
            isinstance(value, (int, float)) and np.isfinite(value) for value in vector
        )
    )
