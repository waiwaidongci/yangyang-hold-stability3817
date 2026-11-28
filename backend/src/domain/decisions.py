"""从训练侧证据形成跨店复核建议，并生成汇总相关对照清单。"""

from .fitting import effect_direction, within_consensus
from .spec import FEATURE_LABELS, FEATURES

PORTABLE = "portable"
SITE_SPECIFIC = "site_specific"
INVESTIGATE = "investigate_simpson_reversal"
DECISION_LABELS = {PORTABLE: "可跨店迁移", SITE_SPECIFIC: "门店内复核", INVESTIGATE: "复核辛普森反转"}


def feature_decisions(
    by_store: dict[str, dict[str, float | None]], pooled: dict[str, float | None], settings: dict[str, float]
) -> tuple[list[dict], list[dict]]:
    stores = sorted(by_store)
    threshold = settings["min_abs_rho"]
    minimum = settings["min_store_agreement"]
    decisions = []
    folds = []
    for feature in FEATURES:
        evidence = [by_store[store][feature] for store in stores]
        full = within_consensus(evidence, threshold, minimum)
        pooled_sign = effect_direction(pooled[feature], threshold)
        confirmed = 0
        for index, store in enumerate(stores):
            fold = within_consensus(evidence[:index] + evidence[index + 1:], threshold, minimum)
            agrees = full.direction != 0 and full.direction == fold.direction
            confirmed += agrees
            folds.append({
                "feature": feature, "excluded_store_id": store, "direction": fold.direction,
                "median_rho": fold.median_rho, "store_agreement": fold.agreement,
                "agrees_with_full_direction": agrees,
            })
        stability = confirmed / len(stores)
        reversal = full.direction != 0 and pooled_sign == -full.direction
        if reversal:
            decision = INVESTIGATE
            reason = "汇总相关与店内共同方向相反，先核对门店间的批次分布和评审基线。"
        elif full.direction and stability >= settings["min_loso_consensus"]:
            decision = PORTABLE
            reason = "店内相关达到强度和方向要求，逐店留一仍达到同向通过率。"
        else:
            decision = SITE_SPECIFIC
            if full.positive and full.negative:
                reason = "不同门店出现达到阈值的相反方向。"
            elif full.direction:
                reason = "逐店留一同向通过率不足。"
            else:
                reason = "店内证据未达到共同方向和强度要求。"
        decisions.append({
            "feature": feature, "feature_label": FEATURE_LABELS[feature], "decision": decision,
            "decision_label": DECISION_LABELS[decision], "reason": reason, "pooled_rho": pooled[feature],
            "within_median_rho": full.median_rho, "within_direction": full.direction,
            "positive_stores": full.positive, "negative_stores": full.negative, "measurable_stores": full.measurable,
            "store_agreement": full.agreement, "loso_confirmed_folds": confirmed, "loso_consensus": stability,
            "simpson_reversal": reversal,
        })
    return decisions, folds


def build_slates(assessment: list[dict]) -> dict[str, dict[str, int]]:
    portable = {item["feature"]: item["within_direction"] for item in assessment if item["decision"] == PORTABLE}
    candidates = [item for item in assessment if item["pooled_rho"] is not None]
    ordered = sorted(candidates, key=lambda item: (-abs(item["pooled_rho"]), item["feature"]))
    pooled = {}
    for item in ordered[:len(portable)]:
        rho = item["pooled_rho"]
        pooled[item["feature"]] = (rho > 0) - (rho < 0)
    return {"portable": portable, "naive_pooled": pooled}
