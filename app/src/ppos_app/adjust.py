"""カレンダー上の手直し(F5)を、計画の湯入れの並びに当てる(純粋な計算。DB とエンジンを呼ばない)。

手直し後の並びはエンジンの evaluate に渡して検証・再評価する。1回の湯入れが下限〜上限を外れる、
使えない日に置く、などはここでは拒まず、エンジンが violations に出す(オーナー決定 2026-12-06)。
ここで 422 にするのは、操作そのものが成り立たないとき(ない湯入れを指す、移す個数が足りない など)だけ。
"""
from __future__ import annotations

import copy

from .errors import ApiError
from .validation import Validator

KINDS = ("move_item", "move_pour", "swap_pours", "revert", "lock_pour", "unlock_pour", "confirm_items", "unconfirm_items")
LOCK_KINDS = ("lock_pour", "unlock_pour")
CONFIRM_KINDS = ("confirm_items", "unconfirm_items")
MAX_POUR_INDEX = 10


def schedule_from_result(result: dict) -> list[dict]:
    """PlanResult.schedule → EvaluateRequest.schedule の形({date, pour_index, lot_id, items[{order_id, quantity}]})。"""
    return [{"date": s["date"], "pour_index": s["pour_index"], "lot_id": s["lot"]["lot_id"],
             "items": [{"order_id": it["order_id"], "quantity": it["quantity"]} for it in s["lot"]["items"]]}
            for s in result["schedule"]]


def parse_input(body) -> tuple[dict, list[dict]]:
    """AdjustmentInput を検証して (正規化した detail, 誤りの一覧) を返す。"""
    v = Validator(body, required=["kind", "reason"], allowed=["kind", "base_version", "reason", *KINDS])
    kind = v.string("kind")
    if kind is not None and kind not in KINDS:
        v.add("kind", "move_item / move_pour / swap_pours / revert / lock_pour / unlock_pour / confirm_items / "
                      "unconfirm_items のどれかを指定してください")
    base_version = v.integer("base_version", minimum=0)
    v.string("reason", min_len=0, max_len=2000, nullable=True)
    for k in KINDS:
        if k != kind and k in v.body:
            v.add(k, f"kind={kind} のときは指定できません")
    detail: dict = {}
    if kind in KINDS and kind not in v.body:
        v.add(kind, "必須です")
    elif kind == "move_item":
        # from_lot_no = null は「計画に入らなかった部品(unassigned)から入れる」(アプリ API 0.2.1)
        s = v.sub("move_item", required=["order_id", "quantity"],
                  allowed=["order_id", "quantity", "from_lot_no", "to_lot_no", "to_new_pour"])
        if s:
            detail = {"order_id": s.integer("order_id"), "quantity": s.integer("quantity", minimum=1),
                      "from_lot_no": s.string("from_lot_no", max_len=64, nullable=True),
                      "to_lot_no": s.string("to_lot_no", max_len=64, nullable=True), "to_new_pour": None}
            if s.has("to_new_pour") and s.body["to_new_pour"] is not None:
                t = s.sub("to_new_pour", required=["date", "pour_index"], allowed=["date", "pour_index"])
                if t:
                    d = t.date_("date")
                    detail["to_new_pour"] = {"date": d.isoformat() if d else None,
                                             "pour_index": t.integer("pour_index", minimum=1, maximum=MAX_POUR_INDEX)}
            if (detail["to_lot_no"] is None) == (detail["to_new_pour"] is None):
                s.add("to_lot_no", "to_lot_no か to_new_pour のどちらか一方を指定してください")
    elif kind == "move_pour":
        s = v.sub("move_pour", required=["lot_no", "to_date", "to_pour_index"],
                  allowed=["lot_no", "to_date", "to_pour_index"])
        if s:
            d = s.date_("to_date")
            detail = {"lot_no": s.string("lot_no", max_len=64), "to_date": d.isoformat() if d else None,
                      "to_pour_index": s.integer("to_pour_index", minimum=1, maximum=MAX_POUR_INDEX)}
    elif kind == "swap_pours":
        s = v.sub("swap_pours", required=["lot_no_a", "lot_no_b"], allowed=["lot_no_a", "lot_no_b"])
        if s:
            detail = {"lot_no_a": s.string("lot_no_a", max_len=64), "lot_no_b": s.string("lot_no_b", max_len=64)}
            if detail["lot_no_a"] is not None and detail["lot_no_a"] == detail["lot_no_b"]:
                s.add("lot_no_b", "別の湯入れを指定してください")
    elif kind == "revert":
        s = v.sub("revert", required=["to_version"], allowed=["to_version"])
        if s:
            detail = {"to_version": s.integer("to_version", minimum=0)}
    elif kind in LOCK_KINDS:
        # 鍵: 再計算(replan)で動かさない湯入れの印。湯入れの中身と日は変えない
        s = v.sub(kind, required=["lot_no"], allowed=["lot_no"])
        if s:
            detail = {"lot_no": s.string("lot_no", max_len=64)}
    elif kind in CONFIRM_KINDS:
        # 受注・部品ごとの確定(アプリ API 0.4.0): lot_no を省けば受注ごと(その受注の、計画に入っている部品すべて)、
        # lot_no を指定すればその湯入れの部品だけ。湯入れの中身と日は変えない
        s = v.sub(kind, required=["order_id"], allowed=["order_id", "lot_no"])
        if s:
            detail = {"order_id": s.integer("order_id"), "lot_no": s.string("lot_no", max_len=64, nullable=True)}
    v.done()
    return {"kind": kind, "base_version": base_version, "reason": body.get("reason"), "detail": detail}


def _bad(field: str, message: str) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message, fields=[{"field": field, "message": message}])


bad = _bad


def confirm_targets(result: dict, detail: dict, order_ids: dict[int, str], kind: str) -> list[tuple[str, str]]:
    """確定(を外す)対象の部品 [(lot_no, エンジンの order_id)](枠の順)。"""
    eid = order_ids.get(detail["order_id"])
    lot_no = detail.get("lot_no")
    if lot_no is not None and lot_no not in {s["lot"]["lot_id"] for s in result["schedule"]}:
        raise _bad(f"{kind}.lot_no", f"湯入れ {lot_no} はこの計画にありません")
    out = [(s["lot"]["lot_id"], eid) for s in result["schedule"]
           if (lot_no is None or s["lot"]["lot_id"] == lot_no) and any(it["order_id"] == eid for it in s["lot"]["items"])]
    if not out:
        msg = f"湯入れ {lot_no} にその受注の部品はありません" if lot_no else "その受注の部品は計画に入っていません"
        raise _bad(f"{kind}.order_id", msg)
    return out


def check_confirmed(result: dict, kind: str, detail: dict, order_ids: dict[int, str],
                    confirmed: set[tuple[str, str]]) -> None:
    """確定した部品を動かす手直しを 422 にする(確定を外してから動かす)。確定した部品のある湯入れは、
    ほかの部品を出し入れできるが、湯入れごと動かしたり、確定した部品と同じ受注を足したりはできない。"""
    msg_pour = "確定した部品のある湯入れ {lot} は動かせません。先に確定を外してください"
    if kind == "move_pour":
        lots = [(detail["lot_no"], "move_pour.lot_no")]
    elif kind == "swap_pours":
        lots = [(detail["lot_no_a"], "swap_pours.lot_no_a"), (detail["lot_no_b"], "swap_pours.lot_no_b")]
    elif kind == "move_item":
        eid = order_ids.get(detail["order_id"])
        for lot, field in ((detail["from_lot_no"], "move_item.from_lot_no"), (detail["to_lot_no"], "move_item.to_lot_no")):
            if lot is not None and (lot, eid) in confirmed:
                raise _bad(field, f"湯入れ {lot} のこの部品は確定しています。先に確定を外してください")
        return
    else:
        return
    for lot, field in lots:
        if any(c[0] == lot for c in confirmed):
            raise _bad(field, msg_pour.format(lot=lot))


def _find(schedule: list[dict], lot_no: str, field: str) -> dict:
    for s in schedule:
        if s["lot_id"] == lot_no:
            return s
    raise _bad(field, f"湯入れ {lot_no} はこの計画にありません")


def new_lot_id(schedule: list[dict], new_version: int) -> str:
    used = {s["lot_id"] for s in schedule}
    base = f"A{new_version:03d}"
    if base not in used:
        return base
    n = 2
    while f"{base}-{n}" in used:
        n += 1
    return f"{base}-{n}"


def apply(schedule: list[dict], kind: str, detail: dict, *, order_ids: dict[int, str], new_version: int,
          unassigned: dict[str, int] | None = None) -> list[dict]:
    """手直しを当てた新しい並びを返す(元の並びは変えない)。order_ids は DB の受注 ID → エンジンの order_id、
    unassigned はエンジンの order_id → 計画に入っていない個数。"""
    sched = copy.deepcopy(schedule)
    if kind == "move_pour":
        s = _find(sched, detail["lot_no"], "move_pour.lot_no")
        s["date"], s["pour_index"] = detail["to_date"], detail["to_pour_index"]
    elif kind == "swap_pours":
        a = _find(sched, detail["lot_no_a"], "swap_pours.lot_no_a")
        b = _find(sched, detail["lot_no_b"], "swap_pours.lot_no_b")
        (a["date"], a["pour_index"]), (b["date"], b["pour_index"]) = (b["date"], b["pour_index"]), (a["date"], a["pour_index"])
    elif kind == "move_item":
        eid = order_ids.get(detail["order_id"])
        qty = detail["quantity"]
        src = item = None
        if detail["from_lot_no"] is None:   # 計画に入らなかった部品から入れる
            left = (unassigned or {}).get(eid, 0) if eid else 0
            if left == 0:
                raise _bad("move_item.order_id", "その受注に、計画に入っていない部品はありません")
            if qty > left:
                raise _bad("move_item.quantity", f"計画に入っていないのは {left} 個です")
        else:
            src = _find(sched, detail["from_lot_no"], "move_item.from_lot_no")
            item = next((it for it in src["items"] if it["order_id"] == eid), None) if eid else None
            if item is None:
                raise _bad("move_item.order_id", f"湯入れ {src['lot_id']} にその受注の部品はありません")
            if qty > item["quantity"]:
                raise _bad("move_item.quantity", f"湯入れ {src['lot_id']} にあるのは {item['quantity']} 個です")
        if detail["to_lot_no"] is not None:
            if src is not None and detail["to_lot_no"] == src["lot_id"]:
                raise _bad("move_item.to_lot_no", "移す先に別の湯入れを指定してください")
            dst = _find(sched, detail["to_lot_no"], "move_item.to_lot_no")
        else:
            dst = {"date": detail["to_new_pour"]["date"], "pour_index": detail["to_new_pour"]["pour_index"],
                   "lot_id": new_lot_id(sched, new_version), "items": []}
            sched.append(dst)
        if item is not None:
            item["quantity"] -= qty
            if item["quantity"] == 0:
                src["items"].remove(item)
        same = next((it for it in dst["items"] if it["order_id"] == eid), None)
        if same:
            same["quantity"] += qty
        else:
            dst["items"].append({"order_id": eid, "quantity": qty})
        if src is not None and not src["items"]:
            sched.remove(src)       # 空になった湯入れは消える
    else:
        raise ValueError(kind)
    sched.sort(key=lambda s: (s["date"], s["pour_index"], s["lot_id"]))
    return sched
