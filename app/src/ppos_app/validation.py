"""入力検証。誤りは項目ごとに集めて 422(VALIDATION_ERROR)で返す。"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .errors import ApiError

CODE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MISSING = object()


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def to_decimal(x) -> Decimal:
    return Decimal(str(x))


def parse_date(s) -> date | None:
    if not isinstance(s, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


class Validator:
    """JSON オブジェクトの検証。使い方:

        v = Validator(body, required=["code"], allowed=["code", "note"])
        code = v.string("code", max_len=64, pattern=CODE_RE)
        v.done()   # 誤りがあれば ApiError(422)
    """

    def __init__(self, body, *, required=(), allowed=(), prefix: str = "", min_props: int = 0):
        self.errors: list[dict] = []
        self.prefix = prefix
        if not isinstance(body, dict):
            self.body = {}
            self.add("", "JSON のオブジェクトを送ってください")
            return
        self.body = body
        for k in body:
            if k not in allowed:
                self.add(k, "この項目は受け付けません")
        for k in required:
            if k not in body:
                self.add(k, "必須です")
        if min_props and len(body) < min_props:
            self.add("", "変更する項目を1つ以上指定してください")

    # --- 共通 ---
    def add(self, field: str, message: str) -> None:
        name = f"{self.prefix}{field}" if field else (self.prefix.rstrip(".") or "body")
        self.errors.append({"field": name, "message": message})

    def has(self, key: str) -> bool:
        return key in self.body

    def done(self) -> None:
        if self.errors:
            raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります", fields=self.errors)

    def _get(self, key, nullable):
        v = self.body.get(key, _MISSING)
        if v is _MISSING:
            return _MISSING
        if v is None:
            if not nullable:
                self.add(key, "空にできません")
                return _MISSING
            return None
        return v

    # --- 型ごと ---
    def string(self, key, *, min_len=1, max_len=None, pattern=None, nullable=False, default=None):
        v = self._get(key, nullable)
        if v is _MISSING:
            return default
        if v is None:
            return None
        if not isinstance(v, str):
            self.add(key, "文字列で入力してください")
            return default
        if len(v) < min_len:
            self.add(key, "入力してください")
        elif max_len is not None and len(v) > max_len:
            self.add(key, f"{max_len} 文字以内で入力してください")
        elif pattern is not None and not pattern.fullmatch(v):
            self.add(key, "英数字と . _ - だけで入力してください")
        return v

    def integer(self, key, *, minimum=None, maximum=None, nullable=False, default=None):
        v = self._get(key, nullable)
        if v is _MISSING:
            return default
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, int):
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            else:
                self.add(key, "整数で入力してください")
                return default
        if minimum is not None and v < minimum:
            self.add(key, f"{minimum} 以上で入力してください")
        if maximum is not None and v > maximum:
            self.add(key, f"{maximum} 以下で入力してください")
        return v

    def boolean(self, key, *, default=None):
        v = self._get(key, False)
        if v is _MISSING:
            return default
        if not isinstance(v, bool):
            self.add(key, "true か false で指定してください")
            return default
        return v

    def number(self, key, *, minimum=None, maximum=None, exclusive_min=None, places=None,
               nullable=False, default=None) -> Decimal | None:
        v = self._get(key, nullable)
        if v is _MISSING:
            return default
        if v is None:
            return None
        if not _is_number(v):
            self.add(key, "数値で入力してください")
            return default
        try:
            d = to_decimal(v)
        except InvalidOperation:
            self.add(key, "数値で入力してください")
            return default
        if not d.is_finite():
            self.add(key, "数値で入力してください")
            return default
        if exclusive_min is not None and d <= exclusive_min:
            self.add(key, f"{exclusive_min} より大きい値を入力してください")
        if minimum is not None and d < minimum:
            self.add(key, f"{minimum} 以上で入力してください")
        if maximum is not None and d > maximum:
            self.add(key, f"{maximum} 以下で入力してください")
        if places is not None and d != d.quantize(Decimal(1).scaleb(-places)):
            self.add(key, f"小数 {places} 桁までで入力してください")
        return d

    def kg(self, key, **kw) -> Decimal | None:
        return self.number(key, places=3, **kw)

    def date_(self, key, *, nullable=False, default=None) -> date | None:
        v = self._get(key, nullable)
        if v is _MISSING:
            return default
        if v is None:
            return None
        d = parse_date(v)
        if d is None:
            self.add(key, "日付は YYYY-MM-DD で入力してください")
            return default
        return d

    def obj(self, key, *, nullable=False):
        v = self._get(key, nullable)
        if v is _MISSING or v is None:
            return None
        if not isinstance(v, dict):
            self.add(key, "オブジェクトで指定してください")
            return None
        return v

    def int_list(self, key, *, nullable=False):
        v = self._get(key, nullable)
        if v is _MISSING or v is None:
            return None
        if not isinstance(v, list) or any(isinstance(x, bool) or not isinstance(x, int) for x in v):
            self.add(key, "整数の配列で指定してください")
            return None
        return v

    def sub(self, key, *, required=(), allowed=()) -> "Validator | None":
        """入れ子のオブジェクトを同じ誤りの一覧に集めて検証する。"""
        v = self.obj(key)
        if v is None:
            return None
        child = Validator(v, required=required, allowed=allowed, prefix=f"{self.prefix}{key}.")
        child.errors = self.errors + child.errors
        self.errors = child.errors
        return child


def query_int(params: dict, key: str, *, default: int, minimum: int, maximum: int | None = None) -> int:
    raw = params.get(key)
    if raw is None:
        return default
    try:
        v = int(raw)
    except ValueError:
        raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                       fields=[{"field": key, "message": "整数で指定してください"}]) from None
    if v < minimum or (maximum is not None and v > maximum):
        rng = f"{minimum}〜{maximum}" if maximum is not None else f"{minimum} 以上"
        raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                       fields=[{"field": key, "message": f"{rng} で指定してください"}])
    return v


def query_date(params: dict, key: str, *, required: bool = True) -> date | None:
    raw = params.get(key)
    if raw is None:
        if required:
            raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                           fields=[{"field": key, "message": "必須です"}])
        return None
    d = parse_date(raw)
    if d is None:
        raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                       fields=[{"field": key, "message": "日付は YYYY-MM-DD で指定してください"}])
    return d


def query_bool(params: dict, key: str, *, default: bool) -> bool:
    raw = params.get(key)
    if raw is None:
        return default
    if raw in ("true", "1"):
        return True
    if raw in ("false", "0"):
        return False
    raise ApiError(422, "VALIDATION_ERROR", "入力に誤りがあります",
                   fields=[{"field": key, "message": "true か false で指定してください"}])
