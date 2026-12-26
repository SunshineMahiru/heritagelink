"""EfficientNet-B0 + SE 注意力图像模型（P2-13/P2-14/P2-15，PyTorch 实现）。

- `features` 为最后卷积特征图，供 Grad-CAM 使用；
- 输出结构为“级联分类 + 风格多任务头”：工艺大类头（craft）先给出一级分类，
  子类头按工艺大类分别设置（ceramic / embroidery 各一个 2 类分类器），
  推理时按一级结果选用对应子类分类器；风格多标签头（style）为 10 维 BCEWithLogits；
- 支持加载 ImageNet 预训练 EfficientNet-B0 主干权重进行微调（见 ``load_imagenet_pretrained``）；
  推理运行时不依赖 torchvision；
- 权重与标签映射通过清单校验后加载。
"""

from __future__ import annotations

import re
from typing import Any

import torch
from torch import nn

from ..taxonomy import CRAFT_LABELS, CRAFT_SUB_TYPES, CRAFT_TYPES, STYLE_TAGS

MODEL_VERSION = "efficientnet_b0_se-v3"

_B0_CONFIG = [
    # (expand_ratio, kernel, stride, out_channels, repeats, se_ratio)
    (1, 3, 1, 16, 1, 0.25),
    (6, 3, 2, 24, 2, 0.25),
    (6, 5, 2, 40, 2, 0.25),
    (6, 3, 2, 80, 3, 0.25),
    (6, 5, 1, 112, 3, 0.25),
    (6, 5, 2, 192, 4, 0.25),
    (6, 3, 1, 320, 1, 0.25),
]


class SqueezeExcitation(nn.Module):
    def __init__(self, channels: int, reduction_channels: int) -> None:
        super().__init__()
        hidden = max(1, reduction_channels)
        self.pool = nn.AdaptiveAvgPool2d(1)
        self.reduce = nn.Conv2d(channels, hidden, 1, bias=True)
        self.activate = nn.SiLU()
        self.expand = nn.Conv2d(hidden, channels, 1, bias=True)
        self.gate = nn.Sigmoid()

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        scale = self.pool(inputs)
        scale = self.gate(self.expand(self.activate(self.reduce(scale))))
        return inputs * scale


class ConvBNAct(nn.Sequential):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int,
        stride: int = 1,
        groups: int = 1,
    ):
        padding = kernel_size // 2
        super().__init__(
            nn.Conv2d(
                in_channels,
                out_channels,
                kernel_size,
                stride=stride,
                padding=padding,
                groups=groups,
                bias=False,
            ),
            nn.BatchNorm2d(out_channels),
            nn.SiLU(inplace=True),
        )


class MBConvBlock(nn.Module):
    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        *,
        expand_ratio: int,
        kernel_size: int,
        stride: int,
        se_ratio: float,
    ) -> None:
        super().__init__()
        self.use_residual = stride == 1 and in_channels == out_channels
        expanded_channels = in_channels * expand_ratio
        layers: list[nn.Module] = []
        if expand_ratio != 1:
            layers.append(ConvBNAct(in_channels, expanded_channels, 1))
        layers.append(
            ConvBNAct(
                expanded_channels,
                expanded_channels,
                kernel_size,
                stride,
                groups=expanded_channels,
            )
        )
        if se_ratio > 0:
            layers.append(
                SqueezeExcitation(expanded_channels, int(in_channels * se_ratio))
            )
        layers.append(
            nn.Sequential(
                nn.Conv2d(expanded_channels, out_channels, 1, bias=False),
                nn.BatchNorm2d(out_channels),
            )
        )
        self.block = nn.Sequential(*layers)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        output = self.block(inputs)
        if self.use_residual:
            return inputs + output
        return output


class EfficientNetB0SE(nn.Module):
    """EfficientNet-B0 主干 + SE 注意力 + 工艺头 / 级联子类头 / 风格多标签头。"""

    def __init__(
        self,
        *,
        num_craft: int = len(CRAFT_LABELS),
        num_style: int = sum(len(tags) for tags in STYLE_TAGS.values()),
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        self.stem = ConvBNAct(3, 32, 3, stride=2)
        blocks: list[nn.Module] = []
        in_channels = 32
        for (
            expand_ratio,
            kernel_size,
            stride,
            out_channels,
            repeats,
            se_ratio,
        ) in _B0_CONFIG:
            for index in range(repeats):
                blocks.append(
                    MBConvBlock(
                        in_channels,
                        out_channels,
                        expand_ratio=expand_ratio,
                        kernel_size=kernel_size,
                        stride=stride if index == 0 else 1,
                        se_ratio=se_ratio,
                    )
                )
                in_channels = out_channels
        self.features = nn.Sequential(*blocks)
        self.head_conv = ConvBNAct(in_channels, 1280, 1)
        self.pool = nn.AdaptiveAvgPool2d(1)
        self.dropout = nn.Dropout(dropout)
        self.craft_head = nn.Linear(1280, num_craft)
        # 级联分类：每个工艺大类有独立的子类分类器（陶瓷 2 类、刺绣 2 类）
        self.subtype_heads = nn.ModuleDict(
            {
                craft: nn.Linear(1280, len(CRAFT_SUB_TYPES[craft]))
                for craft in CRAFT_TYPES
            }
        )
        self.style_head = nn.Linear(1280, num_style)

    def forward_features(self, inputs: torch.Tensor) -> torch.Tensor:
        """返回最后卷积特征图（供 Grad-CAM 捕获）。"""

        features = self.features(self.stem(inputs))
        return self.head_conv(features)

    def embedding(self, inputs: torch.Tensor) -> torch.Tensor:
        pooled = self.pool(self.forward_features(inputs)).flatten(1)
        return self.dropout(pooled)

    def heads(self, embedding: torch.Tensor) -> dict[str, Any]:
        return {
            "craft": self.craft_head(embedding),
            "subtypes": {
                craft: head(embedding)
                for craft, head in self.subtype_heads.items()
            },
            "style": self.style_head(embedding),
        }

    def forward(self, inputs: torch.Tensor) -> dict[str, Any]:
        return self.heads(self.embedding(inputs))


_B0_STAGE_REPEATS = [config[4] for config in _B0_CONFIG]
_PRETRAINED_SOURCE = "torchvision:EfficientNet_B0_Weights.IMAGENET1K_V1"
_HEAD_KEY_PREFIXES = ("craft_head.", "subtype_heads.", "style_head.")


def map_torchvision_state_dict(tv_state: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
    """把 torchvision ``efficientnet_b0`` 的 state_dict 映射到本模型主干键名。

    torchvision 与本地 MBConv 块结构一一对应（expand/depthwise/SE/project 顺序一致）；
    SE 的 ``fc1``/``fc2`` 对应本地 ``reduce``/``expand``；分类头不映射（重新初始化训练）。
    """

    mapped: dict[str, torch.Tensor] = {}
    for key, tensor in tv_state.items():
        if key == "features.0.0.weight":
            new_key = "stem.0.weight"
        elif key.startswith("features.0.1."):
            new_key = key.replace("features.0.1.", "stem.1.", 1)
        elif key.startswith("features.8.0."):
            new_key = key.replace("features.8.0.", "head_conv.0.", 1)
        elif key.startswith("features.8.1."):
            new_key = key.replace("features.8.1.", "head_conv.1.", 1)
        else:
            match = re.match(r"features\.([1-7])\.(\d+)\.block\.(.+)", key)
            if match is None:
                continue  # classifier、stochastic_depth 等非主干键
            stage = int(match.group(1))
            block = int(match.group(2))
            rest = match.group(3)
            global_index = sum(_B0_STAGE_REPEATS[: stage - 1]) + block
            rest = rest.replace(".fc1.", ".reduce.").replace(".fc2.", ".expand.")
            new_key = f"features.{global_index}.block.{rest}"
        mapped[new_key] = tensor
    return mapped


def load_imagenet_pretrained(
    model: EfficientNetB0SE, *, device: torch.device | None = None
) -> dict[str, Any]:
    """加载 ImageNet 预训练 EfficientNet-B0 主干权重（微调入口，A1）。

    需要训练环境安装 torchvision 且可访问/缓存 ``EfficientNet_B0_Weights.IMAGENET1K_V1``；
    不可用时抛出明确 ``RuntimeError``，不静默退回随机初始化。仅加载主干特征层，
    craft/subtype/style 头保持随机初始化用于后续微调。
    """

    try:
        from torchvision.models import EfficientNet_B0_Weights, efficientnet_b0
    except ImportError as exc:  # pragma: no cover - 取决于训练环境
        raise RuntimeError(
            "加载 ImageNet 预训练 EfficientNet-B0 需要 torchvision；"
            "请安装 model/requirements-train.txt 中的训练依赖"
        ) from exc
    weights = EfficientNet_B0_Weights.IMAGENET1K_V1
    try:
        reference = efficientnet_b0(weights=weights)
    except Exception as exc:  # noqa: BLE001 - 下载/缓存失败需明确报错
        raise RuntimeError(
            f"无法加载 ImageNet 预训练 EfficientNet-B0 权重（{weights.url}）：{exc}"
        ) from exc

    mapped = map_torchvision_state_dict(reference.state_dict())
    own_state = model.state_dict()
    for key, tensor in mapped.items():
        if key not in own_state:
            raise RuntimeError(f"预训练权重映射键不在模型结构中：{key}")
        if tuple(own_state[key].shape) != tuple(tensor.shape):
            raise RuntimeError(
                f"预训练权重形状不匹配：{key} {tuple(tensor.shape)} != {tuple(own_state[key].shape)}"
            )
    incompatible = model.load_state_dict(mapped, strict=False)
    missing = [
        key
        for key in incompatible.missing_keys
        if not key.startswith(_HEAD_KEY_PREFIXES)
    ]
    if missing or incompatible.unexpected_keys:
        raise RuntimeError(
            f"预训练权重加载不完整：missing={missing} unexpected={list(incompatible.unexpected_keys)}"
        )
    if device is not None:
        model.to(device)
    return {
        "source": _PRETRAINED_SOURCE,
        "loaded_keys": len(mapped),
    }


def build_efficientnet_b0_se(**kwargs) -> EfficientNetB0SE:
    return EfficientNetB0SE(**kwargs)
