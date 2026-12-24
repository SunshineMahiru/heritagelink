# 模型与数据流水线冒烟执行：生成合成数据 → 数据流水线 → 基线训练/评估 →（可选）主模型训练/评估/Grad-CAM。

from __future__ import annotations

import argparse
import json
import platform
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from model.baseline.hog_svm import train_and_evaluate_baseline
from model.data.pipeline import build_dataset
from model.scripts.make_smoke_dataset import generate


def _torch_available() -> bool:
    try:
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


def run_smoke(
    workdir: str | Path,
    *,
    per_class: int = 20,
    run_torch: bool = True,
    epochs_craft: int = 1,
    epochs_subtype: int = 1,
    max_train_samples: int = 16,
) -> dict[str, Any]:
    base = Path(workdir)
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    dataset_dir = base / "dataset"
    manifest_dir = base / "manifest"
    baseline_dir = base / "baseline"
    main_dir = base / "main_model"
    eval_dir = base / "evaluation"

    generation = generate(dataset_dir, per_class=per_class)
    manifest = build_dataset(dataset_dir, manifest_dir)
    baseline_metrics = train_and_evaluate_baseline(
        dataset_root=dataset_dir,
        manifest_dir=manifest_dir,
        output_dir=baseline_dir,
        epochs=30,
    )

    summary: dict[str, Any] = {
        "synthetic_smoke": True,
        "generated_at": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "note": "合成冒烟数据仅用于验证数据/训练/评估/推理代码链路，所有指标不代表真实工艺分类效果。",
        "dataset": {
            "generated_images": generation["generated_images"],
            "total_kept": manifest["total_kept"],
            "splits": manifest["splits"],
        },
        "baseline": {
            "model_version": baseline_metrics["model_version"],
            "validation_accuracy": baseline_metrics["validation"]["accuracy"],
            "test_accuracy": baseline_metrics["test"]["accuracy"],
            "test_macro_f1": baseline_metrics["test"]["macro_f1"],
            "test_sample_count": baseline_metrics["test"]["sample_count"],
        },
        "torch_available": _torch_available(),
    }
    if run_torch and _torch_available():
        from model.evaluate.evaluate import evaluate_model
        from model.evaluate.gradcam import run_gradcam_for_image
        from model.train.train import train_progressive

        try:
            training = train_progressive(
                dataset_root=dataset_dir,
                manifest_dir=manifest_dir,
                output_dir=main_dir,
                epochs_craft=epochs_craft,
                epochs_subtype=epochs_subtype,
                batch_size=8,
                seed=20261224,
                device="cpu",
                export_onnx=True,
                max_train_samples=max_train_samples,
                pretrained=False,  # 合成冒烟不下载 ImageNet 预训练权重
            )
            evaluation = evaluate_model(
                dataset_root=dataset_dir,
                manifest_dir=manifest_dir,
                weights_dir=main_dir / "weights",
                output_dir=eval_dir,
                baseline_metrics=baseline_dir / "baseline_metrics.json",
                split="test",
            )
            gradcam = run_gradcam_for_image(
                weights_dir=main_dir / "weights",
                image_path=dataset_dir
                / "ceramic"
                / "blue_and_white"
                / "blue_and_white_001.jpg",
                output_path=base / "gradcam" / "overlay.png",
                target="blue_and_white",
            )
            onnx_verified: dict[str, Any] = {"executed": False}
            onnx_path = main_dir / "weights" / "efficientnet_b0_se.onnx"
            if onnx_path.is_file():
                try:
                    from model.inference.backend import OnnxEfficientNetBackend
                    from model.utils.image import load_rgb

                    onnx_backend = OnnxEfficientNetBackend(main_dir / "weights")
                    sample_image = load_rgb(
                        dataset_dir
                        / "ceramic"
                        / "blue_and_white"
                        / "blue_and_white_001.jpg"
                    )
                    onnx_prediction = onnx_backend.predict(sample_image)
                    onnx_verified = {
                        "executed": True,
                        "model_version": onnx_backend.model_version,
                        "sample_prediction": {
                            "craft_type": onnx_prediction["craft_type"],
                            "sub_type": onnx_prediction["sub_type"],
                            "sub_confidence": onnx_prediction["sub_confidence"],
                        },
                    }
                except (
                    Exception
                ) as exc:  # noqa: BLE001 - 记录真实失败，不伪造 ONNX 验证结果
                    onnx_verified = {
                        "executed": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            summary["main_model"] = {
                "executed": True,
                "history": training["history"],
                "test_accuracy": evaluation["metrics"]["accuracy"],
                "test_macro_f1": evaluation["metrics"]["macro_f1"],
                "baseline_comparison": evaluation.get("baseline_comparison"),
                "gradcam_output": gradcam["output"],
                "gradcam_confidence": gradcam["confidence"],
                "onnx_verified": onnx_verified,
            }
        except Exception as exc:  # noqa: BLE001 - 记录真实失败，不伪造主模型结果
            summary["main_model"] = {
                "executed": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
    else:
        summary["main_model"] = {
            "executed": False,
            "reason": "torch 未安装" if run_torch else "命令行跳过 torch 步骤",
        }
    (base / "smoke_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 命令行入口
    parser = argparse.ArgumentParser(
        description="运行模型模块合成数据冒烟流水线（非真实指标）"
    )
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--per-class", type=int, default=20)
    parser.add_argument("--epochs-craft", type=int, default=1)
    parser.add_argument("--epochs-subtype", type=int, default=1)
    parser.add_argument("--max-train-samples", type=int, default=16)
    parser.add_argument("--skip-torch", action="store_true")
    args = parser.parse_args(argv)
    summary = run_smoke(
        args.workdir,
        per_class=args.per_class,
        run_torch=not args.skip_torch,
        epochs_craft=args.epochs_craft,
        epochs_subtype=args.epochs_subtype,
        max_train_samples=args.max_train_samples,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
