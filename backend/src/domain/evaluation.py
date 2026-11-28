"""以冻结的训练侧测项方向，在预留门店比较两份清单的迁移表现。"""

from dataclasses import astuple
from hashlib import sha256
from json import dumps
from statistics import fmean

from .decisions import INVESTIGATE, PORTABLE, SITE_SPECIFIC, build_slates, feature_decisions
from .fitting import rank_associations
from .records import Record, group_stores, parse_rows
from .spec import DIRECTION, MIN_ROWS_PER_STORE, MIN_TRAIN_STORES, TARGET, TITLE, parse_options


def _evaluate_slates(
    slates: dict[str, dict[str, int]], holdout: dict[str, list[Record]], threshold: float
) -> tuple[dict, list[dict], list[dict]]:
    scores = {}
    scores_by_store = []
    evidence = []
    associations = {store: rank_associations(rows) for store, rows in holdout.items()}
    for name, slate in slates.items():
        comparisons = []
        for store, rows in holdout.items():
            store_effects = []
            for feature, direction in slate.items():
                rho = associations[store][feature]
                signed = direction * rho if rho is not None else 0.0
                store_effects.append(signed)
                evidence.append({
                    "slate": name, "store_id": store, "feature": feature, "row_count": len(rows),
                    "training_direction": direction, "holdout_rho": rho, "signed_rho": signed,
                    "direction_hit": signed >= threshold,
                })
            comparisons.extend(store_effects)
            scores_by_store.append({"slate": name, "store_id": store, **_transfer_scores(store_effects, threshold)})
        scores.update({f"{name}_{key}": value for key, value in _transfer_scores(comparisons, threshold).items()})
    return scores, scores_by_store, evidence


def _transfer_scores(signed_effects: list[float], threshold: float) -> dict:
    count = len(signed_effects)
    hits = sum(effect >= threshold for effect in signed_effects)
    return {
        "pairs": count,
        "hits": hits,
        "hit_rate": hits / count if count else None,
        "mean_signed_rho": fmean(signed_effects) if count else None,
    }


def analyze(rows: list[Record] | list[dict[str, str]], options: dict) -> dict:
    settings = parse_options(options)
    typed = rows if isinstance(rows, list) and all(isinstance(row, Record) for row in rows) else parse_rows(rows)
    ordered = sorted(typed, key=lambda row: (row.store_id, row.id))
    groups = group_stores(ordered)
    train, holdout = groups["train"], groups["holdout"]
    if len(train) < MIN_TRAIN_STORES or not holdout:
        raise ValueError(f"至少需要 {MIN_TRAIN_STORES} 家训练门店和 1 家独立留出门店。")
    for store, store_rows in (*train.items(), *holdout.items()):
        if len(store_rows) < MIN_ROWS_PER_STORE:
            raise ValueError(f"门店 {store} 至少需要 {MIN_ROWS_PER_STORE} 条换批记录。")
    train_rows = [row for store_rows in train.values() for row in store_rows]
    pooled = rank_associations(train_rows)
    within = {store: rank_associations(store_rows) for store, store_rows in train.items()}
    items, folds = feature_decisions(within, pooled, settings)
    slates = build_slates(items)
    transfer_scores, transfer_by_store, transfer_evidence = _evaluate_slates(slates, holdout, settings["min_abs_rho"])
    ledger = dumps([astuple(row) for row in ordered], ensure_ascii=False, separators=(",", ":"))
    return {
        "metrics": {
            "train_stores": len(train), "holdout_stores": len(holdout),
            "train_rows": len(train_rows), "holdout_rows": sum(map(len, holdout.values())),
            "portable_features": sum(item["decision"] == PORTABLE for item in items),
            "site_specific_features": sum(item["decision"] == SITE_SPECIFIC for item in items),
            "simpson_reversal_features": sum(item["decision"] == INVESTIGATE for item in items),
            **transfer_scores,
        },
        "items": items,
        "details": {
            "title": TITLE, "direction": DIRECTION, "target": TARGET, "options": settings,
            "scope": "石径攀岩馆研发组复核换批抽样台账。每行是一组旧批与新批配对测量，评审目标为新批减旧批的盲评均分。",
            "ledger_sha256": sha256(ledger.encode("utf-8")).hexdigest(),
            "store_manifest": [
                {"store_id": store, "split": split, "row_count": len(store_rows)}
                for split, stores in groups.items() for store, store_rows in stores.items()
            ],
            "training_associations_by_store": [
                {"store_id": store, "feature": feature, "rho": rho, "row_count": len(train[store])}
                for store, associations in within.items() for feature, rho in associations.items()
            ],
            "leave_one_store_out": folds,
            "slates": slates,
            "holdout_by_store": transfer_by_store,
            "holdout_evidence": transfer_evidence,
            "selection_method": (
                "训练门店等权复核 Spearman 秩相关。有效方向须达到相关阈值，同向门店比例按所有训练门店计，"
                "有达到阈值的反向门店即无共同方向。逐店留一重算方向，检查与完整训练共识的一致率。"
                "常量特征或常量盲评分数的相关为空。"
            ),
            "holdout_method": (
                "两份清单的测项和方向在训练门店冻结。对照按训练汇总相关绝对值取同数量的可计算测项，汇总相关为零时方向记零。"
                "每个留出门店与测项组合等权，用训练方向乘店内相关，达到正向阈值计命中。"
                "未定义的相关按零记分且不计为命中，空清单的比率和均值为空。"
            ),
        },
    }
