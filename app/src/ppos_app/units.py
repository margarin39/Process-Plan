"""単位の変換。DB とアプリ API は kg(小数 3 桁)、エンジン契約は整数の g。"""
from __future__ import annotations

from decimal import ROUND_CEILING, Decimal


def kg_to_g(kg: Decimal) -> int:
    g = Decimal(kg) * 1000
    if g != g.to_integral_value():
        raise ValueError(f"not a whole gram: {kg}")
    return int(g)


def g_to_kg(g: int | None) -> float | None:
    """g → kg(JSON の数値)。1000 で割った値は小数 3 桁で正確に表せる。"""
    if g is None:
        return None
    return float(Decimal(g) / 1000)


def dec_to_kg(d: Decimal | None) -> float | None:
    return None if d is None else float(d)


def min_fill_g(capacity_kg: Decimal, tolerance_rate: Decimal) -> int:
    """下限 = ceil(上限 × (1 − 余り許容率)) を g 単位で(db/schema.md「下限の計算」)。既定では 116400 g。"""
    return int((Decimal(capacity_kg) * 1000 * (1 - Decimal(tolerance_rate))).to_integral_value(rounding=ROUND_CEILING))


def json_number(d: Decimal | None):
    """DB の numeric を JSON の数値に。整数なら int、そうでなければ float。"""
    if d is None:
        return None
    d = Decimal(d)
    if d == d.to_integral_value():
        return int(d)
    return float(d.normalize())
