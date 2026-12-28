"""从逐样本预测导出文件计算温度缩放与阈值扫描 JSON（A-ML-07 / v3 重训配套）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from model.evaluate.calibration import calibrate_prediction_rows
from model.taxonomy import SUB_TYPE_LABEL_NAMES


def _load(path: str | Path) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} 必须为逐样本预测数组")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="温度缩放与人工确认阈值校准")
    parser.add_argument("--validation-predictions", required=True)
    parser.add_argument("--test-predictions", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    result = calibrate_prediction_rows(
        _load(args.validation_predictions),
        _load(args.test_predictions),
        label_names=SUB_TYPE_LABEL_NAMES,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "temperature": result["temperature"],
                "test_ece_before": result["test_ece_before"],
                "test_ece_after": result["test_ece_after"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
