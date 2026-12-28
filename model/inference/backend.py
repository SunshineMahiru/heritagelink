"""推理服务模型后端（P2-22）：ONNX Runtime 主路径、PyTorch 检查点与 HOG+SVM 基线降级路径。

所有后端启动前必须通过权重清单 SHA-256 校验；权重缺失或哈希不符时不得就绪，
不返回伪造预测。后端只读权重与输入图片，不访问业务数据库。

输出契约（IL657P）：
- 工艺/子类分类置信度来自实际推理；
- 复杂度由 ``model.evaluate.complexity`` 的确定性规则从主图计算（可复算）；
- Grad-CAM 由 PyTorch 梯度计算并返回 PNG 字节（由推理服务落盘后给出 URL）；ONNX 主路径
  在存在同目录 ``.pt`` 检查点时复用 PyTorch 后端计算热力图，否则显式降级；
- 风格标签/风格向量仅在权重清单/检查点声明 ``style_head_trained`` 或提供已训练风格投影时输出；
  未训练时返回空值并设置 ``degraded=true`` 与 ``degradation_reasons=["STYLE_MODEL_NOT_READY"]``，
  不再以 ``degraded=false`` 掩盖空输出。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from model.evaluate.complexity import COMPLEXITY_VERSION, estimate_complexity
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

_STYLE_ENCODER_CACHE: dict[str, tuple[Any, dict[str, Any]] | None] = {}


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


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-values))


def _add_reason(reasons: list[str], reason: str) -> None:
    if reason not in reasons:
        reasons.append(reason)


def _style_pairs(style_labels: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (craft, code) for craft, codes in style_labels.items() for code in list(codes)
    ]


def _style_tags_from_scores(
    scores: np.ndarray,
    style_labels: dict[str, Any],
    craft_type: str,
    *,
    threshold: float = 0.5,
    thresholds: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """按标签独立阈值判定风格多标签；未配置阈值的标签回退到全局默认阈值。"""

    per_label = thresholds or {}
    tags: list[dict[str, Any]] = []
    for index, (craft, code) in enumerate(_style_pairs(style_labels)):
        if index >= len(scores):
            break
        if craft != craft_type:
            continue
        label_threshold = per_label.get(f"{craft}:{code}", per_label.get(code, threshold))
        if float(scores[index]) >= float(label_threshold):
            tags.append({"code": code, "confidence": round(float(scores[index]), 4)})
    tags.sort(key=lambda item: item["confidence"], reverse=True)
    return tags


def _normalize_style_thresholds(manifest: dict[str, Any]) -> dict[str, float]:
    raw = manifest.get("style_thresholds")
    if not isinstance(raw, dict):
        return {}
    result: dict[str, float] = {}
    for key, value in raw.items():
        if isinstance(value, bool):
            continue
        try:
            result[str(key)] = min(max(float(value), 0.0), 1.0)
        except (TypeError, ValueError):
            continue
    return result


def _optional_style_vector(
    weights_dir: Path, image: Image.Image
) -> dict[str, Any] | None:
    """若同目录 ``style/`` 含已训练 ViT-B/16 投影权重则返回 512 维向量，否则返回 None。"""

    key = str(weights_dir.resolve())
    if key not in _STYLE_ENCODER_CACHE:
        try:
            from model.style.extract import load_style_encoder

            _STYLE_ENCODER_CACHE[key] = load_style_encoder(weights_dir / "style")
        except Exception:  # noqa: BLE001 - 风格权重缺失/未训练均按不可用处理
            _STYLE_ENCODER_CACHE[key] = None
    cached = _STYLE_ENCODER_CACHE[key]
    if cached is None:
        return None
    encoder, meta = cached
    try:
        import torch

        tensor = torch.from_numpy(preprocess_image(image)).float().unsqueeze(0)
        with torch.no_grad():
            vector = encoder(tensor)[0].numpy().astype(np.float32)
        return {
            "style_vector": [round(float(value), 6) for value in vector.tolist()],
            "style_embedding_model": str(meta.get("model_name") or "vit-b16-style"),
            "style_embedding_version": str(meta.get("model_version") or "v1"),
        }
    except Exception:  # noqa: BLE001 - 编码失败不输出伪造向量
        return None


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
        complexity = estimate_complexity(image)
        return {
            "craft_type": craft_type,
            "craft_confidence": round(craft_confidence, 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(probabilities[best]), 4),
            "style_tags": [],
            "style_vector": None,
            "style_embedding_model": None,
            "style_embedding_version": None,
            "complexity_score": complexity["score"],
            "complexity_components": {
                **complexity["components"],
                "backend": "hog_svm",
                "formula_version": COMPLEXITY_VERSION,
            },
            "quality_score": None,
            "grad_cam_urls": [],
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": True,
            "degradation_reasons": [
                "baseline_model_without_style_head",
                "GRADCAM_UNAVAILABLE",
            ],
        }


class TorchEfficientNetBackend:
    """EfficientNet-B0 + SE PyTorch 检查点后端（含 Grad-CAM 与风格头/投影按训练状态输出）。"""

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
        self._weights_dir = root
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
        self._style_head_trained = bool(
            checkpoint.get(
                "style_head_trained", manifest.get("style_head_trained", False)
            )
        )
        self._style_thresholds = _normalize_style_thresholds(manifest)
        self.model_version = str(
            manifest.get("model_version") or checkpoint.get("model_version") or "v1"
        )
        self._ready_result: tuple[bool, str] | None = None

    def gradcam_overlay_png(self, image: Image.Image, sub_type: str) -> bytes:
        """对预测子类计算最后卷积层 Grad-CAM 并返回叠加 PNG 字节。"""

        from model.evaluate.gradcam import compute_gradcam, render_gradcam_overlay_png

        target_index = SUB_TYPE_LABELS[sub_type]
        cam, _confidence = compute_gradcam(
            self._model, image, target_index=target_index, device=self._device
        )
        return render_gradcam_overlay_png(cam, image)

    def readiness(self) -> tuple[bool, str]:
        """就绪自检：零输入最小前向推理并校验输出形状与数值有限性（缓存结果）。"""

        if self._ready_result is not None:
            return self._ready_result
        torch = self._torch
        try:
            with torch.no_grad():
                outputs = self._model(
                    torch.zeros(
                        1, 3, 224, 224, dtype=torch.float32, device=self._device
                    )
                )
            craft = outputs["craft"].detach().cpu().numpy()
            if craft.shape != (1, len(self._craft_labels)):
                raise RuntimeError(f"craft 输出形状异常：{craft.shape}")
            if not np.isfinite(craft).all():
                raise RuntimeError("craft 输出包含非有限值")
            for craft, subs in self._subtype_by_craft.items():
                logits = outputs["subtypes"][craft].detach().cpu().numpy()
                if logits.shape != (1, len(subs)):
                    raise RuntimeError(f"{craft} 子类输出形状异常：{logits.shape}")
                if not np.isfinite(logits).all():
                    raise RuntimeError(f"{craft} 子类输出包含非有限值")
            style = outputs["style"].detach().cpu().numpy()
            if style.ndim != 2 or style.shape[0] != 1 or not np.isfinite(style).all():
                raise RuntimeError("style 输出异常")
            self._ready_result = (True, "ok")
        except Exception as exc:  # noqa: BLE001 - 自检失败明确报未就绪
            self._ready_result = (False, f"自检推理失败：{type(exc).__name__}: {exc}")
        return self._ready_result

    def predict(self, image: Image.Image) -> dict[str, Any]:
        torch = self._torch
        reasons: list[str] = []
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
        if self._style_head_trained:
            # 风格头已加载：无标签超过阈值是正常低置信输出，不视为模型未就绪、不置降级。
            tags = _style_tags_from_scores(
                style_probs,
                self._style_labels,
                craft_type,
                thresholds=self._style_thresholds,
            )
        else:
            # 风格头未经有效 style_tags 监督训练：不把随机/全零监督权重当真实风格标签输出
            tags = []
            _add_reason(reasons, "STYLE_MODEL_NOT_READY")

        style_vector = _optional_style_vector(self._weights_dir, image)
        if style_vector is None:
            _add_reason(reasons, "STYLE_VECTOR_NOT_READY")

        grad_cam_png: bytes | None = None
        try:
            grad_cam_png = self.gradcam_overlay_png(image, sub_type)
        except Exception:  # noqa: BLE001 - Grad-CAM 失败降级，不影响分类结果
            _add_reason(reasons, "GRADCAM_UNAVAILABLE")

        complexity = estimate_complexity(image)
        return {
            "craft_type": craft_type,
            "craft_confidence": round(float(craft_probs[craft_index]), 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(subtype_probs[sub_index]), 4),
            "style_tags": tags,
            "style_vector": (style_vector or {}).get("style_vector"),
            "style_embedding_model": (style_vector or {}).get("style_embedding_model"),
            "style_embedding_version": (style_vector or {}).get(
                "style_embedding_version"
            ),
            "complexity_score": complexity["score"],
            "complexity_components": {
                **complexity["components"],
                "backend": "efficientnet_b0_se",
                "formula_version": COMPLEXITY_VERSION,
            },
            "quality_score": None,
            "grad_cam_urls": [],
            "grad_cam_png": grad_cam_png,
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": bool(reasons),
            "degradation_reasons": reasons,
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
        except Exception as exc:
            raise ModelNotReadyError(f"ONNX 权重加载失败：{exc}") from exc
        self._weights_dir = root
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
        self._style_labels = labels.get("style") or {
            craft: list(tags) for craft, tags in STYLE_TAGS.items()
        }
        self._style_head_trained = bool(manifest.get("style_head_trained", False))
        self._style_thresholds = _normalize_style_thresholds(manifest)
        self.model_version = str(manifest.get("model_version") or "v1")
        self._extra = manifest
        self._ready_result: tuple[bool, str] | None = None
        self._gradcam_backend: TorchEfficientNetBackend | None = None
        self._gradcam_checked = False

    def _gradcam(self) -> TorchEfficientNetBackend | None:
        if self._gradcam_checked:
            return self._gradcam_backend
        self._gradcam_checked = True
        checkpoint = self._weights_dir / "efficientnet_b0_se.pt"
        if not checkpoint.is_file():
            return None
        try:
            self._gradcam_backend = TorchEfficientNetBackend(self._weights_dir)
        except Exception:  # noqa: BLE001 - 缺少 torch 或检查点不可用时仅缺 Grad-CAM
            self._gradcam_backend = None
        return self._gradcam_backend

    def readiness(self) -> tuple[bool, str]:
        """就绪自检：零输入执行一次 ONNX 会话并校验分类输出形状与数值有限性。"""

        if self._ready_result is not None:
            return self._ready_result
        try:
            probe = np.zeros((1, 3, 224, 224), dtype=np.float32)
            outputs = self._session.run(None, {self._input_name: probe})
            named = {
                meta.name: np.asarray(value)
                for meta, value in zip(
                    self._session.get_outputs(), outputs, strict=False
                )
            }
            craft = self._pick(named, "craft", index=2)
            if craft.shape != (1, len(self._craft_labels)):
                raise RuntimeError(f"craft 输出形状异常：{craft.shape}")
            if not np.isfinite(craft).all():
                raise RuntimeError("craft 输出包含非有限值")
            for keyword in ("subtype_ceramic", "subtype_embroidery"):
                matched = [
                    value for name, value in named.items() if keyword in name.lower()
                ]
                if matched and not np.isfinite(matched[0]).all():
                    raise RuntimeError(f"{keyword} 输出包含非有限值")
            self._ready_result = (True, "ok")
        except Exception as exc:  # noqa: BLE001 - 自检失败明确报未就绪
            self._ready_result = (False, f"自检推理失败：{type(exc).__name__}: {exc}")
        return self._ready_result

    def predict(self, image: Image.Image) -> dict[str, Any]:
        reasons: list[str] = []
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
        routed_logits = ceramic_logits if craft_type == "ceramic" else embroidery_logits
        subtype_probs = _softmax(routed_logits.astype(np.float64))[0]
        best = int(subtype_probs.argmax())
        sub_type = self._subtype_by_craft[craft_type][best]

        # 风格头：ONNX 需导出 style_logits 且权重声明 style_head_trained 才输出标签
        style_output = next(
            (value for name, value in named.items() if "style" in name.lower()), None
        )
        tags: list[dict[str, Any]] = []
        if self._style_head_trained and style_output is not None:
            probs = _sigmoid(np.asarray(style_output).astype(np.float64)[0])
            tags = _style_tags_from_scores(
                probs,
                self._style_labels,
                craft_type,
                thresholds=self._style_thresholds,
            )
        elif self._style_head_trained:
            _add_reason(reasons, "STYLE_OUTPUT_MISSING")
        else:
            _add_reason(reasons, "STYLE_MODEL_NOT_READY")

        style_vector = _optional_style_vector(self._weights_dir, image)
        if style_vector is None:
            _add_reason(reasons, "STYLE_VECTOR_NOT_READY")

        grad_cam_png: bytes | None = None
        gradcam_backend = self._gradcam()
        if gradcam_backend is None:
            _add_reason(reasons, "GRADCAM_UNAVAILABLE")
        else:
            try:
                grad_cam_png = gradcam_backend.gradcam_overlay_png(image, sub_type)
            except Exception:  # noqa: BLE001
                _add_reason(reasons, "GRADCAM_UNAVAILABLE")

        complexity = estimate_complexity(image)
        return {
            "craft_type": craft_type,
            "craft_confidence": round(float(craft_probs[craft_index]), 4),
            "sub_type": sub_type,
            "sub_confidence": round(float(subtype_probs[best]), 4),
            "style_tags": tags,
            "style_vector": (style_vector or {}).get("style_vector"),
            "style_embedding_model": (style_vector or {}).get("style_embedding_model"),
            "style_embedding_version": (style_vector or {}).get(
                "style_embedding_version"
            ),
            "complexity_score": complexity["score"],
            "complexity_components": {
                **complexity["components"],
                "backend": "onnxruntime_cpu",
                "formula_version": COMPLEXITY_VERSION,
            },
            "quality_score": None,
            "grad_cam_urls": [],
            "grad_cam_png": grad_cam_png,
            "style_description": None,
            "visible_details": [],
            "model_versions": {"image_model": self.model_version},
            "analysis_version": "analysis-v1",
            "degraded": bool(reasons),
            "degradation_reasons": reasons,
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
