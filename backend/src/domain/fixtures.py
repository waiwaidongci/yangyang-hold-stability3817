"""石径攀岩馆跨店换批抽样合成台账，含可复现的门店偏移和混杂。"""

from random import Random

from .spec import COLUMNS

DEMO_SEED = 20261129
STORE_LAYOUT = (
    ("SJ-XH", "train", -34, -120, 1),
    ("SJ-QJ", "train", -17, -60, -1),
    ("SJ-HS", "train", 0, 0, 1),
    ("SJ-BJ", "train", 17, 60, -1),
    ("SJ-YC", "train", 34, 120, 1),
    ("SJ-XL", "holdout", -25, -94, -1),
    ("SJ-JA", "holdout", 25, 94, 1),
)


def demo_rows() -> list[dict[str, str]]:
    rng = Random(DEMO_SEED)
    rows = []
    for store, split, score_shift, mass_shift, gloss_sign in STORE_LAYOUT:
        for index in range(18):
            gradient = (index - 8.5) / 2
            score = score_shift + 2.2 * gradient + rng.gauss(0, 0.7)
            texture = 1.7 * gradient + rng.gauss(0, 1.0)
            radius = -0.19 * gradient + rng.gauss(0, 0.17)
            mass = mass_shift - 3.0 * gradient + rng.gauss(0, 1.5)
            gloss = 2.5 * gloss_sign * gradient + rng.gauss(0, 0.9)
            depth = score_shift * 0.48 + rng.uniform(-2.8, 2.8)
            color = round(rng.uniform(3.0, 5.0) * 2) / 2
            if store == "SJ-XL" and index == 0:
                texture = 140.0  # 留出门店故意保留一个极端粗糙度读数。
            values = (
                f"{store}-B{index + 1:02}", store, split, f"{texture:.2f}", f"{radius:.2f}", f"{mass:.2f}",
                f"{gloss:.2f}", f"{depth:.2f}", f"{color:.2f}", f"{score:.2f}",
            )
            rows.append(dict(zip(COLUMNS, values, strict=True)))
    return rows
