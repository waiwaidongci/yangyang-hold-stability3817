"""校验每行一个换批测项记录，按整店划分开发和留出数据。"""

from dataclasses import dataclass
from math import isfinite

from .spec import COLUMNS, FEATURES, SPLITS, TARGET, VALUE_RANGES

COLUMN_SET = frozenset(COLUMNS)


@dataclass(frozen=True, slots=True)
class Record:
    id: str
    store_id: str
    split: str
    texture_delta_ra_um: float
    edge_radius_delta_mm: float
    mass_delta_g: float
    gloss_delta_gu: float
    profile_depth_delta_mm: float
    color_delta_e: float
    panel_score_delta: float

    def __post_init__(self) -> None:
        for key in ("id", "store_id"):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip() or len(value) > 80 or not value.isprintable():
                raise ValueError(f"{key} 必须填写 1 到 80 个可打印字符。")
        if self.split not in SPLITS:
            raise ValueError("split 必须为 train 或 holdout。")
        for key, (low, high) in VALUE_RANGES.items():
            value = getattr(self, key)
            if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
                raise ValueError(f"{key} 必须是 {low} 到 {high} 之间的有限数值。")


def _parse_row(raw: dict[str, str], line: int) -> Record:
    if not isinstance(raw, dict):
        raise ValueError(f"CSV 第 {line} 行必须是字段对象。")
    if raw.keys() != COLUMN_SET:
        missing = "、".join(sorted(COLUMN_SET - raw.keys())) or "无"
        extra = "、".join(sorted(map(str, raw.keys() - COLUMN_SET))) or "无"
        raise ValueError(f"CSV 第 {line} 行字段不匹配（缺少 {missing}，多出 {extra}）。")
    if any(not isinstance(raw[key], str) for key in COLUMNS):
        raise ValueError(f"CSV 第 {line} 行的所有字段都必须是 CSV 文本。")
    values = {key: raw[key].strip() for key in COLUMNS}
    measurements = {}
    for key in (*FEATURES, TARGET):
        try:
            measurements[key] = float(values[key])
        except ValueError:
            raise ValueError(f"CSV 第 {line} 行的 {key} 必须填写数值。") from None
    try:
        return Record(values["id"], values["store_id"], values["split"], **measurements)
    except ValueError as error:
        raise ValueError(f"CSV 第 {line} 行有误，{error}") from None


def group_stores(rows: list[Record]) -> dict[str, dict[str, list[Record]]]:
    if not rows:
        raise ValueError("换批台账至少需要一行数据。")
    seen_ids = set()
    store_split = {}
    groups = {split: {} for split in SPLITS}
    for row in rows:
        if row.id in seen_ids:
            raise ValueError(f"换批记录编号 {row.id} 重复。")
        seen_ids.add(row.id)
        if store_split.setdefault(row.store_id, row.split) != row.split:
            raise ValueError(f"门店 {row.store_id} 同时出现在训练和留出分区，需按整店划分。")
        groups[row.split].setdefault(row.store_id, []).append(row)
    return groups


def parse_rows(raw_rows: list[dict[str, str]]) -> list[Record]:
    if not isinstance(raw_rows, list):
        raise ValueError("换批台账必须是 CSV 行列表。")
    records = [_parse_row(row, line) for line, row in enumerate(raw_rows, start=2)]
    group_stores(records)
    return records
