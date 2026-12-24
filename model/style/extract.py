"""风格特征提取（P2-16）：ViT 编码器 + 512 维投影层。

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


class StyleModelNotReady(RuntimeError):
    code = "STYLE_MODEL_NOT_READY"


def build_vit_style_encoder(
    *, image_size: int = 224, patch_size: int = 16, embedding_dim: int = 256
) -> Any:
    """构建简化 ViT（patch embedding + 2 层 Transformer Encoder + 512 维投影头）；需 torch。"""

    import torch
    from torch import nn

    class ViTStyleEncoder(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.patch_embed = nn.Conv2d(
                3, embedding_dim, kernel_size=patch_size, stride=patch_size
            )
            self.cls_token = nn.Parameter(torch.zeros(1, 1, embedding_dim))
            layer = nn.TransformerEncoderLayer(
                d_model=embedding_dim,
                nhead=4,
                dim_feedforward=embedding_dim * 2,
                dropout=0.1,
                activation="gelu",
                batch_first=True,
            )
            self.encoder = nn.TransformerEncoder(layer, num_layers=2)
            self.norm = nn.LayerNorm(embedding_dim)
            self.projection = nn.Linear(embedding_dim, STYLE_VECTOR_DIM)
            self.patch_count = (image_size // patch_size) ** 2

        def forward(self, inputs: torch.Tensor) -> torch.Tensor:
            tokens = self.patch_embed(inputs).flatten(2).transpose(1, 2)
            cls_tokens = self.cls_token.expand(inputs.shape[0], -1, -1)
            encoded = self.encoder(torch.cat([cls_tokens, tokens], dim=1))
            pooled = self.norm(encoded[:, 0])
            return torch.nn.functional.normalize(self.projection(pooled), dim=-1)

    return ViTStyleEncoder()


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
    except (
        Exception
    ) as exc:  # noqa: BLE001 - torch 缺失或权重损坏统一视为风格模型不可用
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
