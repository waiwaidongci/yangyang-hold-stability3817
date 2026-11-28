"""攀岩馆换批测项台账和跨店复核参数。"""

from math import isfinite

TITLE = "攀岩馆岩点换批测项迁移复核"
DIRECTION = "跨门店稳定特征选择"
TARGET = "panel_score_delta"
FEATURE_LABELS = {
    "texture_delta_ra_um": "表面粗糙度变化（μm Ra）",
    "edge_radius_delta_mm": "边缘圆角半径变化（mm）",
    "mass_delta_g": "样本平均质量变化（g）",
    "gloss_delta_gu": "表面光泽变化（GU）",
    "profile_depth_delta_mm": "岩点轮廓深度变化（mm）",
    "color_delta_e": "新旧批综合色差（ΔE）",
}
FEATURES = tuple(FEATURE_LABELS)
SPLITS = ("train", "holdout")
COLUMNS = ("id", "store_id", "split", *FEATURES, TARGET)
VALUE_RANGES = {
    "texture_delta_ra_um": (-200, 200),
    "edge_radius_delta_mm": (-30, 30),
    "mass_delta_g": (-5000, 5000),
    "gloss_delta_gu": (-100, 100),
    "profile_depth_delta_mm": (-100, 100),
    "color_delta_e": (0, 200),
    TARGET: (-100, 100),
}
MIN_TRAIN_STORES = 3
MIN_ROWS_PER_STORE = 6

PARAMETERS = {
    "min_abs_rho": {"label": "最低有效秩相关绝对值", "type": "number", "default": 0.35, "min": 0.05, "max": 1.0, "step": 0.05},
    "min_store_agreement": {"label": "门店同向达标率", "type": "number", "default": 0.75, "min": 0.5, "max": 1.0, "step": 0.05},
    "min_loso_consensus": {"label": "逐店留一同向通过率", "type": "number", "default": 0.8, "min": 0.5, "max": 1.0, "step": 0.05},
}
EXAMPLE_OPTIONS = {key: parameter["default"] for key, parameter in PARAMETERS.items()}


def parse_options(options: dict) -> dict[str, float]:
    if not isinstance(options, dict):
        raise ValueError("运行参数必须是对象。")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError("未知运行参数 " + "、".join(sorted(map(str, unknown))) + "。")
    values = {}
    for key, definition in PARAMETERS.items():
        raw = options.get(key, definition["default"])
        if type(raw) not in (int, float, str):
            raise ValueError(f"{key} 必须填写数值。")
        try:
            value = float(raw)
        except (ValueError, OverflowError):
            raise ValueError(f"{key} 必须填写数值。") from None
        if not isfinite(value) or not definition["min"] <= value <= definition["max"]:
            raise ValueError(f"{key} 必须在 {definition['min']} 到 {definition['max']} 之间。")
        values[key] = value
    return values
