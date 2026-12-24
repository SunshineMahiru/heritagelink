"""推理服务模型后端（P2-22）：ONNX Runtime 主路径、PyTorch 检查点与 HOG+SVM 基线降级路径。

所有后端启动前必须通过权重清单 SHA-256 校验；权重缺失或哈希不符时不得就绪，
不返回伪造预测。后端只读权重与输入图片，不访问业务数据库。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from model.taxonomy import (
    CRAFT_LABELS,
    CRAFT_SUB_TYPES,
    STYLE_TAGS,
    SUB_TYPE_LABEL_NAMES,
    SUB_TYPE_LABELS,
    SUB_TYPE_TO_CRAFT,
)
from model.utils.image import preprocess_image
from model.utils.weights import WeightIntegrityError, require_weights


class ModelNotReadyError(RuntimeError):
    """未找到可用权重或后端依赖缺失。"""


class ModelBackend(Protocol):
    model_version: str

    def readiness(self) -> tuple[bool, str]: ...

    def predict(self, image: Image.Image) -> dict[str, Any]: ...


def _softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - values.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


class HogSvmBackend:
    """HOG + 线性 SVM 基线后端（CPU，无 torch/onnx 依赖时可用；风格标签不输出）。"""

    def __init__(self, weights_dir: str | Path) -> None:
        root = Path(weights_dir)
        manifest = require_weights(root)
        weights_path = root / "hog_svm.npz"
        if not weights_path.is_file():
            raise ModelNotReadyError("缺少基线权重 hog_svm.npz")
        from model.baseline.hog_svm import LinearSVM

        self._model = LinearSVM.load(weights_path)
        self.model_version = str(manifest.get("model_version") or "baseline-hog-svm-v1")
        self._labels = list(self._model.classes)
        for label in self._labels:
            if label not in SUB_TYPE_TO_CRAFT:
                raise ModelNotReadyError(f"基线模型标签不合法：{label}")

    def readiness(self) -> tuple[bool, str]:
        return True, "ok"

    def predict(self, image: Image.Image) -> dict[str, Any]:
        from model.baseline.hog_svm import hog_features

        features = hog_features(image).reshape(1, -1)
        scores = self._model.scores(features)[0]
        probabilities = _softmax(scores.astype(np.float64))
        best = int(probabilities.argmax())
        sub_type = self._labels[best]
        craft_type = SUB_TYPE_TO_CRAFT[sub_type]
        craft_confidence = float(
            sum(
                probabilities[index]
                for index, label in enumerate(self._labels)
                if SUB_TYPE_TO_CRAFT[label] == craft_type
            )
        )
        return {
            "craft_type": craft_type,
            "craft_confidence": round(craft_confidence, 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(probabilities[best]), 4),
            "style_tags": [],
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "complexity_score": None,
            "complexity_components": {
                "backend": "hog_svm",
                "note": "基线模型不输出复杂度评分",
            },
            "quality_score": None,
            "grad_cam_urls": [],
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": True,
            "degradation_reasons": ["baseline_model_without_style_head"],
        }


class TorchEfficientNetBackend:
    """EfficientNet-B0 + SE PyTorch 检查点后端。"""

    def __init__(self, weights_dir: str | Path, *, device: str = "cpu") -> None:
        root = Path(weights_dir)
        manifest = require_weights(root)
        checkpoint_path = root / "efficientnet_b0_se.pt"
        if not checkpoint_path.is_file():
            raise ModelNotReadyError("缺少主模型检查点 efficientnet_b0_se.pt")
        try:
            import torch
        except ImportError as exc:  # pragma: no cover - 依环境而定
            raise ModelNotReadyError(
                "当前环境未安装 torch，无法加载主模型检查点"
            ) from exc
        from model.train.efficientnet_se import EfficientNetB0SE

        self._torch = torch
        checkpoint = torch.load(
            checkpoint_path, map_location=device, weights_only=False
        )
        self._model = EfficientNetB0SE(
            num_craft=len(checkpoint["craft_labels"]),
            num_style=sum(len(tags) for tags in checkpoint["style_labels"].values()),
        ).to(device)
        self._model.load_state_dict(checkpoint["state_dict"])
        self._model.eval()
        self._device = device
        self._craft_labels = list(checkpoint["craft_labels"])
        self._subtype_by_craft = {
            craft: list(subs) for craft, subs in CRAFT_SUB_TYPES.items()
        }
        for craft, subs in (checkpoint.get("subtype_by_craft") or {}).items():
            if craft in self._subtype_by_craft:
                self._subtype_by_craft[craft] = list(subs)
        self._style_labels = checkpoint["style_labels"]
        self.model_version = str(
            manifest.get("model_version") or checkpoint.get("model_version") or "v1"
        )

    def readiness(self) -> tuple[bool, str]:
        return True, "ok"

    def predict(self, image: Image.Image) -> dict[str, Any]:
        torch = self._torch
        tensor = (
            torch.from_numpy(preprocess_image(image))
            .float()
            .unsqueeze(0)
            .to(self._device)
        )
        with torch.no_grad():
            outputs = self._model(tensor)
            craft_probs = torch.softmax(outputs["craft"], dim=1)[0].cpu().numpy()
            style_probs = torch.sigmoid(outputs["style"])[0].cpu().numpy()
        craft_index = int(craft_probs.argmax())
        craft_type = self._craft_labels[craft_index]
        # 级联分类：按工艺头结果选用对应子类分类器
        subtype_logits = outputs["subtypes"][craft_type]
        subtype_probs = torch.softmax(subtype_logits, dim=1)[0].cpu().numpy()
        sub_index = int(subtype_probs.argmax())
        sub_type = self._subtype_by_craft[craft_type][sub_index]
        style_pairs = [
            (craft, code)
            for craft, codes in self._style_labels.items()
            for code in codes
        ]
        tags = []
        for index, (craft, code) in enumerate(style_pairs):
            if craft == craft_type and float(style_probs[index]) >= 0.5:
                tags.append(
                    {"code": code, "confidence": round(float(style_probs[index]), 4)}
                )
        tags.sort(key=lambda item: item["confidence"], reverse=True)
        return {
            "craft_type": craft_type,
            "craft_confidence": round(float(craft_probs[craft_index]), 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(subtype_probs[sub_index]), 4),
            "style_tags": tags,
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "complexity_score": None,
            "complexity_components": {"backend": "efficientnet_b0_se"},
            "quality_score": None,
            "grad_cam_urls": [],
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": False,
            "degradation_reasons": [],
        }


class OnnxEfficientNetBackend:
    """ONNX Runtime CPU 推理后端（生产默认路径；只读权重，不依赖 GPU）。"""

    def __init__(self, weights_dir: str | Path, *, intra_threads: int = 1) -> None:
        root = Path(weights_dir)
        manifest = require_weights(root)
        model_path = root / "efficientnet_b0_se.onnx"
        if not model_path.is_file():
            raise ModelNotReadyError("缺少 ONNX 权重 efficientnet_b0_se.onnx")
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - 依环境而定
            raise ModelNotReadyError(
                "当前环境未安装 onnxruntime，无法加载 ONNX 权重"
            ) from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, intra_threads)
        options.inter_op_num_threads = 1
        try:
            self._session = ort.InferenceSession(
                str(model_path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:  # noqa: BLE001 - 权重损坏或算子不兼容统一报未就绪
            raise ModelNotReadyError(f"ONNX 权重加载失败：{exc}") from exc
        self._input_name = self._session.get_inputs()[0].name
        labels = manifest.get("labels") or {}
        self._craft_labels = list(labels.get("craft", {}).keys())
        self._subtype_by_craft = {
            craft: list(subs) for craft, subs in CRAFT_SUB_TYPES.items()
        }
        manifest_by_craft = labels.get("subtype_by_craft") or {}
        for craft, subs in manifest_by_craft.items():
            if craft in self._subtype_by_craft:
                self._subtype_by_craft[craft] = list(subs)
        if not self._craft_labels:
            raise ModelNotReadyError("权重清单缺少分类标签映射")
        self.model_version = str(manifest.get("model_version") or "v1")
        self._extra = manifest

    def readiness(self) -> tuple[bool, str]:
        return True, "ok"

    def predict(self, image: Image.Image) -> dict[str, Any]:
        tensor = preprocess_image(image).reshape(1, 3, 224, 224).astype(np.float32)
        outputs = self._session.run(None, {self._input_name: tensor})
        named: dict[str, np.ndarray] = {}
        for meta, value in zip(self._session.get_outputs(), outputs, strict=False):
            named[meta.name] = np.asarray(value)
        craft_logits = self._pick(named, "craft", index=2)
        ceramic_logits = self._pick(named, "subtype_ceramic", index=0)
        embroidery_logits = self._pick(named, "subtype_embroidery", index=1)
        craft_probs = _softmax(craft_logits.astype(np.float64))[0]
        craft_index = int(craft_probs.argmax())
        craft_type = self._craft_labels[craft_index]
        # 级联分类：按工艺头结果选用对应子类分类器
        routed_logits = (
            ceramic_logits if craft_type == "ceramic" else embroidery_logits
        )
        subtype_probs = _softmax(routed_logits.astype(np.float64))[0]
        best = int(subtype_probs.argmax())
        sub_type = self._subtype_by_craft[craft_type][best]
        return {
            "craft_type": craft_type,
            "craft_confidence": round(float(craft_probs[craft_index]), 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(subtype_probs[best]), 4),
            "style_tags": [],
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "complexity_score": None,
            "complexity_components": {"backend": "onnxruntime_cpu"},
            "quality_score": None,
            "grad_cam_urls": [],
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": False,
            "degradation_reasons": [],
        }

    @staticmethod
    def _pick(named: dict[str, np.ndarray], keyword: str, *, index: int) -> np.ndarray:
        for name, value in named.items():
            if keyword in name.lower():
                return value
        if len(named) > index:
            return list(named.values())[index]
        raise ModelNotReadyError(f"ONNX 输出缺少 {keyword} 结果")


def build_backend(
    name: str, weights_dir: str | Path, *, device: str = "cpu"
) -> ModelBackend:
    """按 ``auto|onnx|torch|hog_svm`` 构建后端；auto 按 onnx → torch → hog_svm 顺序尝试。"""

    root = Path(weights_dir)
    resolved = (name or "auto").lower()
    if resolved == "hog_svm":
        return HogSvmBackend(root)
    if resolved == "torch":
        return TorchEfficientNetBackend(root, device=device)
    if resolved == "onnx":
        return OnnxEfficientNetBackend(root)
    if resolved != "auto":
        raise ModelNotReadyError(f"未知推理后端：{name}")
    errors: list[str] = []
    for candidate, backend_cls in (
        ("onnx", OnnxEfficientNetBackend),
        ("torch", TorchEfficientNetBackend),
        ("hog_svm", HogSvmBackend),
    ):
        try:
            if candidate == "onnx" and not (root / "efficientnet_b0_se.onnx").is_file():
                continue
            if candidate == "torch" and not (root / "efficientnet_b0_se.pt").is_file():
                continue
            if candidate == "hog_svm" and not (root / "hog_svm.npz").is_file():
                continue
            backend = backend_cls(root)
            return backend
        except (ModelNotReadyError, WeightIntegrityError, ImportError) as exc:
            errors.append(f"{candidate}: {exc}")
    raise ModelNotReadyError("未找到可用模型权重：" + "；".join(errors))


def labels_for_manifest(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """辅助生成权重清单中的标签映射（供 ONNX 后端解析输出）。"""

    payload: dict[str, Any] = {
        "craft": CRAFT_LABELS,
        "subtype": SUB_TYPE_LABELS,
        "subtype_by_craft": {
            craft: list(subs) for craft, subs in CRAFT_SUB_TYPES.items()
        },
        "style": {craft: list(tags) for craft, tags in STYLE_TAGS.items()},
    }
    if extra:
        payload.update(extra)
    return payload


def canonical_response_fields() -> dict[str, Any]:
    """响应字段基线（测试与文档引用）：与后端 ``parse_prediction`` 契约一致。"""

    return {
        "craft_type": "ceramic",
        "sub_type_options": list(CRAFT_SUB_TYPES["ceramic"]),
        "subtype_labels": list(SUB_TYPE_LABEL_NAMES),
        "note": "必须由模型实际推理填充，禁止使用本字典作为伪造预测输出",
    }
