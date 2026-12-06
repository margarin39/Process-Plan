"""F8 カレンダー: 稼働可能日と日ごとの湯入れ回数(db/schema.md「稼働可能日の決め方」)。

1. 既定: 月〜金で holidays にない日は稼働(回数 = plant_settings.default_pours_per_day)。土日と祝日は休み。
2. calendar_overrides があればそれで上書きする(pour_count が NULL なら既定の回数)。
稼働日(遅れ日数を数える日)は 1・2 で稼働となる日。湯入れできる日と同じ決め方。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import psycopg


@dataclass(frozen=True)
class DayStatus:
    day: date
    holiday_name: str | None
    default_working: bool
    override: dict | None       # {"is_working", "pour_count", "reason"} または None
    is_available: bool
    pour_count: int             # 使えない日は 0


def days_between(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


class CalendarData:
    """期間の holidays と calendar_overrides を持ち、日ごとの状態を決める(DB を読み終えた後は純粋な計算)。"""

    def __init__(self, holidays: dict[date, str], overrides: dict[date, dict], default_pours_per_day: int):
        self.holidays = holidays
        self.overrides = overrides
        self.default_ppd = default_pours_per_day

    @classmethod
    def load(cls, conn: psycopg.Connection, start: date, end: date, default_pours_per_day: int) -> "CalendarData":
        hol = {r["day"]: r["name"] for r in conn.execute(
            "SELECT day, name FROM holidays WHERE day BETWEEN %s AND %s", (start, end))}
        ov = {r["day"]: {"is_working": r["is_working"], "pour_count": r["pour_count"], "reason": r["reason"]}
              for r in conn.execute(
                  "SELECT day, is_working, pour_count, reason FROM calendar_overrides WHERE day BETWEEN %s AND %s",
                  (start, end))}
        return cls(hol, ov, default_pours_per_day)

    def status(self, d: date) -> DayStatus:
        holiday = self.holidays.get(d)
        default_working = d.isoweekday() <= 5 and holiday is None
        ov = self.overrides.get(d)
        if ov is not None:
            available = bool(ov["is_working"])
            count = (ov["pour_count"] or self.default_ppd) if available else 0
        else:
            available = default_working
            count = self.default_ppd if available else 0
        return DayStatus(d, holiday, default_working, ov, available, count)

    def available_days(self, start: date, end: date) -> list[dict]:
        """エンジンへ渡す available_days(date の昇順)。"""
        out = []
        for d in days_between(start, end):
            s = self.status(d)
            if s.is_available:
                out.append({"date": d.isoformat(), "pour_count": s.pour_count})
        return out

    def working_days(self, start: date, end: date) -> list[str]:
        return [d.isoformat() for d in days_between(start, end) if self.status(d).is_available]

    def snapshot(self) -> dict:
        """plan_runs.calendar_snapshot に残す、その時点の holidays と calendar_overrides。"""
        return {
            "default_pours_per_day": self.default_ppd,
            "holidays": [{"date": d.isoformat(), "name": n} for d, n in sorted(self.holidays.items())],
            "overrides": [{"date": d.isoformat(), **o} for d, o in sorted(self.overrides.items())],
        }
