"""用平均秩与店内方向共识筛选测项。"""

from dataclasses import dataclass
from math import fsum, sqrt
from statistics import median

from .records import Record
from .spec import FEATURES, TARGET


def _centered_ranks(values: list[float]) -> list[float]:
    """并列值用平均秩，输出以 (n + 1) / 2 为中心的秩。"""
    indices = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    start = 0
    while start < len(indices):
        end = start + 1
        while end < len(indices) and values[indices[end]] == values[indices[start]]:
            end += 1
        rank = (start + end - len(indices)) / 2
        for position in range(start, end):
            ranks[indices[position]] = rank
        start = end
    return ranks


def rank_associations(rows: list[Record]) -> dict[str, float | None]:
    """Spearman ρ 是特征和评审分数的平均秩相关。常量列的相关未定义。"""
    target = _centered_ranks([getattr(row, TARGET) for row in rows])
    target_energy = fsum(value * value for value in target)
    associations = {}
    for feature in FEATURES:
        x = _centered_ranks([getattr(row, feature) for row in rows])
        energy = fsum(value * value for value in x)
        if target_energy and energy:
            rho = fsum(a * b for a, b in zip(x, target, strict=True)) / sqrt(energy * target_energy)
            associations[feature] = max(-1.0, min(1.0, rho))
        else:
            associations[feature] = None
    return associations


def effect_direction(rho: float | None, cutoff: float) -> int:
    if rho is None or abs(rho) < cutoff:
        return 0
    return 1 if rho > 0 else -1


@dataclass(frozen=True, slots=True)
class Consensus:
    median_rho: float | None
    measurable: int
    positive: int
    negative: int
    direction: int
    agreement: float


def within_consensus(effects: list[float | None], min_rho: float, min_agreement: float) -> Consensus:
    """门店等权。同向达标率包含全部门店，任一达标反向即否决方向共识。"""
    measurable = [rho for rho in effects if rho is not None]
    signs = [effect_direction(rho, min_rho) for rho in effects]
    middle = median(measurable) if measurable else None
    positive, negative = signs.count(1), signs.count(-1)
    agreement = max(positive, negative) / len(effects)
    direction = effect_direction(middle, min_rho)
    if (positive and negative) or agreement < min_agreement:
        direction = 0
    return Consensus(middle, len(measurable), positive, negative, direction, agreement)
