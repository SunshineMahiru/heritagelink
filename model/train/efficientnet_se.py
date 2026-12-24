"""EfficientNet-B0 + SE 注意力图像模型（P2-13/P2-14/P2-15，PyTorch 实现）。

- `features` 为最后卷积特征图，供 Grad-CAM 使用；
- 三个输出头：工艺大类（craft）、子类（subtype）、风格多标签（style）；
- 损失：子类交叉熵（支持困难样本权重）与风格 BCEWithLogits；
- 仅依赖 torch，不依赖 torchvision；权重与标签映射通过清单校验后加载。
"""

from __future__ import annotations

import torch
from torch import nn

from ..taxonomy import CRAFT_LABELS, STYLE_TAGS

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
        hidden = max(8, reduction_channels)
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
    """EfficientNet-B0 主干 + SE 注意力 + 工艺/子类/风格三头。"""

    def __init__(
        self,
        *,
        num_craft: int = len(CRAFT_LABELS),
        num_subtype: int = 4,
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
        self.subtype_head = nn.Linear(1280, num_subtype)
        self.style_head = nn.Linear(1280, num_style)

    def forward_features(self, inputs: torch.Tensor) -> torch.Tensor:
        """返回最后卷积特征图（供 Grad-CAM 捕获）。"""

        features = self.features(self.stem(inputs))
        return self.head_conv(features)

    def embedding(self, inputs: torch.Tensor) -> torch.Tensor:
        pooled = self.pool(self.forward_features(inputs)).flatten(1)
        return self.dropout(pooled)

    def heads(self, embedding: torch.Tensor) -> dict[str, torch.Tensor]:
        return {
            "craft": self.craft_head(embedding),
            "subtype": self.subtype_head(embedding),
            "style": self.style_head(embedding),
        }

    def forward(self, inputs: torch.Tensor) -> dict[str, torch.Tensor]:
        return self.heads(self.embedding(inputs))


def build_efficientnet_b0_se(**kwargs) -> EfficientNetB0SE:
    return EfficientNetB0SE(**kwargs)
