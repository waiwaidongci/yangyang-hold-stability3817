"""晚到检定记录的更正规则：暂停范围、更正后台账与结果差异判定。"""

from copy import deepcopy
from hashlib import sha256

from .spec import FEATURES, TARGET, VALUE_RANGES

# 仅读数与盲评分可更正；编号、门店、训练/留出分区保持不可变，避免破坏整店分区。
CORRECTABLE_FIELDS = (*FEATURES, TARGET)


def find_row_index(rows: list[dict[str, str]], record_id: str) -> int:
    for index, row in enumerate(rows):
        if row["id"] == record_id:
            return index
    raise LookupError(f"找不到换批记录编号 {record_id}。")


def validate_field(field: str) -> None:
    if field not in CORRECTABLE_FIELDS:
        raise ValueError(
            "仅可更正读数或盲评分字段：" + "、".join(CORRECTABLE_FIELDS) + "。"
        )


def validate_value(field: str, value: float) -> None:
    low, high = VALUE_RANGES[field]
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{field} 的更正值必须是 {low} 到 {high} 之间的数值。")


def affected_features(field: str) -> tuple[str, ...]:
    """改测项读数只暂停该测项；改盲评分暂停所有用过该分数的测项。"""
    validate_field(field)
    if field == TARGET:
        return tuple(FEATURES)
    return (field,)


def apply_corrections(rows: list[dict[str, str]], entries: list[dict]) -> list[dict[str, str]]:
    """按更正顺序在原始台账副本上落账，原始行不被修改。"""
    corrected = deepcopy(rows)
    for entry in entries:
        index = find_row_index(corrected, entry["record_id"])
        field = entry["field"]
        validate_field(field)
        validate_value(field, float(entry["new_value"]))
        corrected[index][field] = _format_number(entry["new_value"])
    return corrected


def correction_signature(entries: list[dict]) -> str:
    """台账更正版本的稳定签名，随每次入账递增。"""
    material = [
        {"record_id": entry["record_id"], "field": entry["field"], "new_value": float(entry["new_value"])}
        for entry in entries
    ]
    return sha256(repr(material).encode("utf-8")).hexdigest()


def compare_results(old_result: dict, new_result: dict) -> dict:
    """比对店内方向与跨店稳定性，再看业务判定是否一致。"""
    old_items = {item["feature"]: item for item in old_result["items"]}
    new_items = {item["feature"]: item for item in new_result["items"]}
    changed = []
    for feature in sorted(set(old_items) | set(new_items)):
        before, after = old_items.get(feature), new_items.get(feature)
        if before is None or after is None:
            changed.append({"feature": feature, "kind": "item_set"})
            continue
        direction_changed = before["within_direction"] != after["within_direction"]
        stability_changed = round(before["loso_consensus"], 12) != round(after["loso_consensus"], 12)
        decision_changed = before["decision"] != after["decision"]
        if direction_changed or stability_changed or decision_changed:
            changed.append({
                "feature": feature,
                "direction_changed": direction_changed,
                "stability_changed": stability_changed,
                "decision_changed": decision_changed,
            })
    return {
        "unchanged": not changed,
        "changed_features": changed,
        "direction_or_decision_changed": any(
            item.get("direction_changed") or item.get("decision_changed") or item.get("kind") == "item_set"
            for item in changed
        ),
    }


def _format_number(value) -> str:
    numeric = float(value)
    text = f"{numeric:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"
