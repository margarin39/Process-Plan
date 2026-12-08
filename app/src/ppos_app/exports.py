"""F7 記録の出力。期間(計画を作った日、PPOS_TIMEZONE の暦日)の記録を、CSV を入れた ZIP で返す。

CSV は UTF-8(BOM 付き、Excel で開ける)。列の定義は COLUMNS が正本で、columns.csv と app/docs/records-csv.md に同じ内容を出す。
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, timedelta

from .plans import Masters, PlanState, violation_message
from .units import g_to_kg

# (ファイル, 列, 単位, 説明)
COLUMNS: list[tuple[str, str, str, str]] = [
    ("plan_runs.csv", "plan_id", "", "計画作成の ID(アプリ API の plan_id)"),
    ("plan_runs.csv", "request_id", "", "エンジンへの依頼の ID"),
    ("plan_runs.csv", "created_at", "日時", "計画を作った日時(ISO 8601、タイムゾーン付き)"),
    ("plan_runs.csv", "period_from", "日付", "湯入れを置き始める日"),
    ("plan_runs.csv", "period_to", "日付", "湯入れを置く最後の日"),
    ("plan_runs.csv", "status", "", "succeeded = 計画ができた / failed = エンジンが失敗した"),
    ("plan_runs.csv", "error_code", "", "失敗したときのエンジンのエラーコード"),
    ("plan_runs.csv", "app_version", "", "アプリ層の版"),
    ("plan_runs.csv", "engine_version", "", "エンジンの版"),
    ("plan_runs.csv", "contract_version", "", "エンジン API 契約の版"),
    ("plan_runs.csv", "pour_capacity_kg", "kg", "湯入れ1回の上限(その時点の設定)"),
    ("plan_runs.csv", "min_fill_kg", "kg", "湯入れ1回の下限(その時点の設定)"),
    ("plan_runs.csv", "default_pours_per_day", "回", "1日の湯入れ回数の既定(その時点の設定)"),
    ("plan_runs.csv", "unit_price_yen_per_kg", "円/kg", "アルミの購入単価(空欄 = 未設定)"),
    ("plan_runs.csv", "remelt_loss_rate", "率", "再溶解の損失率(空欄 = 未設定)"),
    ("plan_runs.csv", "order_count", "行", "計画に入れた受注の行数"),
    ("plan_runs.csv", "available_day_count", "日", "湯入れできる日の数"),
    ("plan_runs.csv", "pour_count", "回", "エンジンが出した計画(版 0)の湯入れ回数"),
    ("plan_runs.csv", "total_remainder_kg", "kg", "版 0 の余りの合計"),
    ("plan_runs.csv", "remainder_rate", "率", "版 0 の余り率"),
    ("plan_runs.csv", "unassigned_kg", "kg", "版 0 で計画に入らなかった重量"),
    ("plan_runs.csv", "late_order_count", "件", "版 0 で納期に遅れる受注の数"),
    ("plan_runs.csv", "objective_total", "", "版 0 の目的関数の値(小さいほど良い)"),
    ("plan_runs.csv", "baseline_objective_total", "", "比較基準(納期順に詰めただけ)の目的関数の値"),
    ("plan_runs.csv", "remelt_amount_yen", "円", "版 0 の再溶解に回る金額(空欄 = 単価未設定)"),
    ("plan_runs.csv", "loss_amount_yen", "円", "版 0 の損失額(空欄 = 単価か損失率が未設定)"),
    ("plan_runs.csv", "elapsed_ms", "ミリ秒", "エンジンの所要時間"),
    ("plan_runs.csv", "adjustment_count", "回", "手直しの回数"),
    ("plan_runs.csv", "confirmed_version", "", "確定した版(空欄 = 確定していない)"),
    ("plan_runs.csv", "note", "", "計画を作るときのメモ"),
    ("plan_runs.csv", "base_plan_id", "", "再計算の元にした計画の ID(空欄 = 再計算でない)"),
    ("plan_runs.csv", "as_of", "日付", "再計算の基準日(この日より前の湯入れは済み)"),
    ("plan_runs.csv", "fixed_until", "日付", "再計算で直近として固定した最後の日"),
    ("plan_runs.csv", "fixed_pour_count", "回", "再計算で固定した湯入れの数"),
    ("plan_lots.csv", "plan_id", "", "計画作成の ID"),
    ("plan_lots.csv", "version", "", "版(0 = エンジンの出力、1〜 = 手直し後)"),
    ("plan_lots.csv", "date", "日付", "湯入れの日"),
    ("plan_lots.csv", "pour_index", "", "その日の何回目か(1 から)"),
    ("plan_lots.csv", "lot_no", "", "湯入れ(ロット)の番号"),
    ("plan_lots.csv", "total_kg", "kg", "湯入れの合計"),
    ("plan_lots.csv", "remainder_kg", "kg", "余り(上限 − 合計)"),
    ("plan_lots.csv", "remainder_rate", "率", "余り ÷ 上限"),
    ("plan_lots.csv", "has_late", "", "納期を過ぎる部品を含むか(true/false)"),
    ("plan_lots.csv", "remelt_amount_yen", "円", "再溶解に回る金額"),
    ("plan_lots.csv", "loss_amount_yen", "円", "損失額"),
    ("plan_lots.csv", "fixed", "", "再計算で固定した湯入れか(true/false)"),
    ("plan_lots.csv", "locked", "", "その版で鍵が付いていたか(true/false)"),
    ("plan_items.csv", "plan_id", "", "計画作成の ID"),
    ("plan_items.csv", "version", "", "版"),
    ("plan_items.csv", "lot_no", "", "湯入れの番号(空欄 = 計画に入らなかった部品)"),
    ("plan_items.csv", "date", "日付", "湯入れの日"),
    ("plan_items.csv", "pour_index", "", "その日の何回目か"),
    ("plan_items.csv", "order_id", "", "受注の ID"),
    ("plan_items.csv", "order_code", "", "受注コード(その時点)"),
    ("plan_items.csv", "part_code", "", "部品コード(その時点)"),
    ("plan_items.csv", "part_name", "", "部品名(その時点)"),
    ("plan_items.csv", "part_weight_kg", "kg", "部品1個の重量(その時点)"),
    ("plan_items.csv", "quantity", "個", "個数"),
    ("plan_items.csv", "weight_kg", "kg", "個数 × 1個の重量"),
    ("plan_items.csv", "due_date", "日付", "納期"),
    ("plan_items.csv", "late_days", "日", "遅れ日数(稼働日で数える。0 = 納期内)"),
    ("plan_items.csv", "unassigned_reason", "", "計画に入らなかった理由(CANNOT_FILL = 下限に届かない / NO_AVAILABLE_DAY = 枠が足りない)"),
    ("plan_items.csv", "confirmed", "", "その版で受注・部品ごとに確定していたか(true/false。計画に入らなかった部品は空欄)"),
    ("plan_adjustments.csv", "plan_id", "", "計画作成の ID"),
    ("plan_adjustments.csv", "version", "", "この手直しでできた版"),
    ("plan_adjustments.csv", "created_at", "日時", "手直しした日時"),
    ("plan_adjustments.csv", "kind", "", "move_item = 部品を移す / move_pour = 湯入れを動かす / swap_pours = 入れ替え / revert = 元に戻す / "
     "lock_pour・unlock_pour = 鍵を付ける・外す / confirm_items・unconfirm_items = 受注・部品ごとに確定する・外す"),
    ("plan_adjustments.csv", "detail", "JSON", "何をどう変えたか"),
    ("plan_adjustments.csv", "reason", "", "手直しの理由(空欄可)"),
    ("plan_adjustments.csv", "violation_count", "件", "手直し後に残った、確定を妨げる箇所の数"),
    ("plan_adjustments.csv", "violations", "", "確定を妨げる箇所の説明(改行区切り)"),
    ("plan_adjustments.csv", "pour_count", "回", "手直し後の湯入れ回数"),
    ("plan_adjustments.csv", "total_remainder_kg", "kg", "手直し後の余りの合計"),
    ("plan_adjustments.csv", "late_order_count", "件", "手直し後に納期に遅れる受注の数"),
    ("plan_adjustments.csv", "objective_total", "", "手直し後の目的関数の値"),
    ("plan_confirmations.csv", "plan_id", "", "計画作成の ID"),
    ("plan_confirmations.csv", "version", "", "確定した版"),
    ("plan_confirmations.csv", "confirmed_at", "日時", "確定した日時"),
    ("plan_confirmations.csv", "pour_count", "回", "確定した計画の湯入れ回数"),
    ("plan_confirmations.csv", "total_remainder_kg", "kg", "確定した計画の余りの合計"),
    ("plan_confirmations.csv", "remainder_rate", "率", "確定した計画の余り率"),
    ("plan_confirmations.csv", "late_order_count", "件", "確定した計画で納期に遅れる受注の数"),
    ("plan_confirmations.csv", "objective_total", "", "確定した計画の目的関数の値"),
    ("plan_confirmations.csv", "remelt_amount_yen", "円", "確定した計画の再溶解に回る金額"),
    ("plan_confirmations.csv", "loss_amount_yen", "円", "確定した計画の損失額"),
    ("plan_confirmations.csv", "note", "", "確定のときのメモ"),
    ("plan_notes.csv", "plan_id", "", "計画作成の ID"),
    ("plan_notes.csv", "created_at", "日時", "メモを書いた日時"),
    ("plan_notes.csv", "body", "", "メモ"),
]
FILES = list(dict.fromkeys(f for f, *_ in COLUMNS))


def header(file: str) -> list[str]:
    return [c for f, c, *_ in COLUMNS if f == file]


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return v


def _csv(rows: list[dict], file: str) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    cols = header(file)
    w.writerow(cols)
    for r in rows:
        w.writerow([_cell(r.get(c)) for c in cols])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _eval_cols(e: dict) -> dict:
    return {"pour_count": e["pour_count"], "total_remainder_kg": g_to_kg(e["total_remainder_g"]),
            "remainder_rate": e["remainder_rate"], "unassigned_kg": g_to_kg(e["unassigned_g"]),
            "late_order_count": e["late_order_count"], "objective_total": e["objective"]["total"],
            "remelt_amount_yen": e["money"]["remelt_amount_yen"], "loss_amount_yen": e["money"]["loss_amount_yen"]}


def _lots_and_items(plan_id: int, version: int, result: dict, m: Masters, req: dict,
                    locks: set[str], confirmed: set[tuple[str, str]]) -> tuple[list, list]:
    lots, items = [], []
    for s in result["schedule"]:
        lot = s["lot"]
        late = {li["order_id"]: li["late_days"] for li in s["late_items"]}
        lots.append({"plan_id": plan_id, "version": version, "date": s["date"], "pour_index": s["pour_index"],
                     "lot_no": lot["lot_id"], "total_kg": g_to_kg(lot["total_g"]), "remainder_kg": g_to_kg(lot["remainder_g"]),
                     "remainder_rate": s["remainder_rate"], "has_late": bool(s["late_items"]),
                     "remelt_amount_yen": s["money"]["remelt_amount_yen"], "loss_amount_yen": s["money"]["loss_amount_yen"],
                     "fixed": bool(s.get("fixed", False)), "locked": lot["lot_id"] in locks})
        for it in lot["items"]:
            items.append(_item_row(plan_id, version, it, m, req, lot_no=lot["lot_id"], date=s["date"],
                                   pour_index=s["pour_index"], late_days=late.get(it["order_id"], 0),
                                   confirmed=(lot["lot_id"], it["order_id"]) in confirmed))
    for u in result["unassigned"]:
        items.append(_item_row(plan_id, version, u, m, req, unassigned_reason=u["reason"]))
    return lots, items


def _item_row(plan_id, version, it, m: Masters, req, **extra) -> dict:
    o = m.order(it["order_id"])
    part = m.parts.get(next((ro["part_id"] for ro in req["orders"] if ro["order_id"] == it["order_id"]), ""), {})
    return {"plan_id": plan_id, "version": version, "order_id": o["order_id"], "order_code": o["order_code"],
            "part_code": o["part_code"], "part_name": o["part_name"], "part_weight_kg": g_to_kg(part.get("weight_g")),
            "quantity": it["quantity"], "weight_kg": g_to_kg(it["weight_g"]), "due_date": o["due_date"], **extra}


def build_zip(conn, start: date, end: date) -> bytes:
    runs = conn.execute("SELECT * FROM plan_runs WHERE created_at >= %s::date AND created_at < %s::date ORDER BY id",
                        (start, end + timedelta(days=1))).fetchall()
    out: dict[str, list[dict]] = {f: [] for f in FILES}
    for run in runs:
        pid = run["id"]
        req = run["engine_request"]
        adjs = conn.execute("SELECT * FROM plan_adjustments WHERE plan_run_id = %s ORDER BY version", (pid,)).fetchall()
        conf = conn.execute("SELECT * FROM plan_confirmations WHERE plan_run_id = %s", (pid,)).fetchone()
        ok = run["status"] == "succeeded"
        row = {"plan_id": pid, "request_id": run["request_id"], "created_at": run["created_at"],
               "period_from": run["period_from"], "period_to": run["period_to"], "status": run["status"],
               "error_code": None if ok else (run["engine_response"].get("error") or {}).get("code"),
               "app_version": run["app_version"], "engine_version": run["engine_version"],
               "contract_version": run["contract_version"],
               "pour_capacity_kg": g_to_kg(req["constraints"]["pour_capacity_g"]),
               "min_fill_kg": g_to_kg(req["constraints"]["min_fill_g"]),
               "default_pours_per_day": req["constraints"]["default_pours_per_day"],
               "unit_price_yen_per_kg": req["pricing"]["unit_price_yen_per_kg"],
               "remelt_loss_rate": req["pricing"]["remelt_loss_rate"], "order_count": len(req["orders"]),
               "available_day_count": len(req["available_days"]), "elapsed_ms": run["elapsed_ms"],
               "adjustment_count": len(adjs), "confirmed_version": conf["version"] if conf else None, "note": run["note"],
               "base_plan_id": run["base_plan_run_id"], "as_of": run["as_of"], "fixed_until": run["fixed_until"],
               "fixed_pour_count": len(req.get("fixed_pours", []))}
        if ok:
            res = run["engine_response"]
            row.update(_eval_cols(res["evaluation"]))
            row["baseline_objective_total"] = res["baseline"]["evaluation"]["objective"]["total"]
        out["plan_runs.csv"].append(row)
        if not ok:
            continue
        m = Masters(run)
        ps = PlanState(run, adjs, conf)
        for v in range(0, ps.version + 1):
            lots, items = _lots_and_items(pid, v, ps.result(v), m, req, ps.locked(v), ps.confirmed(v))
            out["plan_lots.csv"] += lots
            out["plan_items.csv"] += items
        for a in adjs:
            res = a["result"]
            out["plan_adjustments.csv"].append({
                "plan_id": pid, "version": a["version"], "created_at": a["created_at"], "kind": a["kind"],
                "detail": a["detail"], "reason": a["reason"], "violation_count": a["violation_count"],
                "violations": "\n".join(violation_message(v) for v in res.get("violations", [])),
                **{k: v for k, v in _eval_cols(res["evaluation"]).items()
                   if k in ("pour_count", "total_remainder_kg", "late_order_count", "objective_total")}})
        if conf:
            out["plan_confirmations.csv"].append({"plan_id": pid, "version": conf["version"],
                                                   "confirmed_at": conf["confirmed_at"], "note": conf["note"],
                                                   **_eval_cols(conf["result"]["evaluation"])})
    if runs:
        for n in conn.execute("SELECT * FROM plan_notes WHERE plan_run_id = ANY(%s) ORDER BY id",
                              ([r["id"] for r in runs],)):
            out["plan_notes.csv"].append({"plan_id": n["plan_run_id"], "created_at": n["created_at"], "body": n["body"]})

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.writestr(f, _csv(out[f], f))
        cbuf = io.StringIO()
        w = csv.writer(cbuf, lineterminator="\r\n")
        w.writerow(["file", "column", "unit", "description"])
        w.writerows(COLUMNS)
        z.writestr("columns.csv", ("﻿" + cbuf.getvalue()).encode("utf-8"))
    return buf.getvalue()


def render_markdown() -> str:
    """app/docs/records-csv.md の本文(COLUMNS から作る)。"""
    lines = ["# 記録の CSV(F7)の列の定義", "",
             "`GET /api/v1/exports/records.zip?from=YYYY-MM-DD&to=YYYY-MM-DD` が返す ZIP の中身。",
             "期間は計画を作った日(PPOS_TIMEZONE、既定 Asia/Tokyo の暦日)で選ぶ。",
             "CSV は UTF-8(BOM 付き)、改行は CRLF。空欄は値がない(未設定・該当なし)ことを表し、0 で埋めない。",
             "ZIP の中の `columns.csv` にも同じ定義を入れる。この文書は `python -m ppos_app docs` で作り直す(手で編集しない)。", ""]
    for f in FILES:
        lines += [f"## {f}", "", "| 列 | 単位 | 内容 |", "|---|---|---|"]
        lines += [f"| {c} | {u} | {d} |" for ff, c, u, d in COLUMNS if ff == f]
        lines.append("")
    return "\n".join(lines)
