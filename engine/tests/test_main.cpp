// ppos-engine のテスト。使い方: ppos-engine-tests unit <名前> | dataset <名前>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>

#include "ppos/e1/lots.hpp"
#include "ppos/e2/schedule.hpp"
#include "ppos/json.hpp"
#include "ppos/model.hpp"
#include "run.hpp"

using ppos::json::Value;

namespace {

int failures = 0;

#define EXPECT(cond, msg)                                                                  \
    do {                                                                                   \
        if (!(cond)) {                                                                     \
            ++failures;                                                                    \
            std::cerr << __FILE__ << ":" << __LINE__ << ": FAILED: " << #cond << " — " << msg << "\n"; \
        }                                                                                  \
    } while (0)

std::string read_file(const std::string& rel) {
    std::ifstream f(std::string(PPOS_REPO_ROOT) + "/" + rel, std::ios::binary);
    if (!f) throw std::runtime_error("cannot open " + rel);
    std::ostringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

const Value& at(const Value& v, const std::string& key) {
    const Value* f = v.find(key);
    if (f == nullptr) throw std::runtime_error("missing key " + key);
    return *f;
}

// engine と stats を除いて比べる(例はエンジンの版と時間が違う)
Value without(const Value& v, const std::set<std::string>& keys) {
    Value out;
    for (const auto& kv : v.as_object()) {
        if (keys.count(kv.first) == 0) out.set(kv.first, kv.second);
    }
    return out;
}

// stats.elapsed_ms を 0 にした出力(決定性の比較用)
std::string strip_elapsed(const std::string& out) {
    Value v = ppos::json::parse(out);
    for (auto& kv : v.as_object()) {
        if (kv.first != "stats") continue;
        for (auto& s : kv.second.as_object()) {
            if (s.first == "elapsed_ms") s.second = Value(0);
        }
    }
    return ppos::json::dump(v);
}

ppos::CommandResult run(const std::string& cmd, const std::string& input) { return ppos::run_command(cmd, input); }

// ---- 単体 ----

void unit_json() {
    const std::string text = R"({"a":[1,-2,3.5e1,true,false,null],"s":"あ😀\n","n":0.05})";
    Value v = ppos::json::parse(text);
    EXPECT(at(v, "a").as_array()[1].as_int() == -2, "int");
    EXPECT(at(v, "s").as_string() == "\xE3\x81\x82\xF0\x9F\x98\x80\n", "unicode escapes");
    EXPECT(ppos::json::dump(v) == R"({"a":[1,-2,3.5e1,true,false,null],"s":"あ😀\n","n":0.05})", ppos::json::dump(v));
    bool threw = false;
    try {
        ppos::json::parse(R"({"a":1,"a":2})");
    } catch (const ppos::json::ParseError&) {
        threw = true;
    }
    EXPECT(threw, "duplicate key must be rejected");
    threw = false;
    try {
        ppos::json::parse("{\"a\":1} x");
    } catch (const ppos::json::ParseError&) {
        threw = true;
    }
    EXPECT(threw, "trailing garbage must be rejected");
}

void unit_rate() {
    using ppos::e2::rate_text;
    EXPECT(rate_text(1200, 120000) == "0.01", rate_text(1200, 120000));
    EXPECT(rate_text(40000, 120000) == "0.333333", rate_text(40000, 120000));
    EXPECT(rate_text(81200, 120000) == "0.676667", rate_text(81200, 120000));
    EXPECT(rate_text(0, 120000) == "0.0", rate_text(0, 120000));
    EXPECT(rate_text(120000, 120000) == "1.0", rate_text(120000, 120000));
}

void unit_late_days() {
    // 金曜 2027-01-08 納期、翌週月曜 01-11 湯入れ → 稼働日で1日(土日は数えない)
    const std::vector<std::string> wd = {"2027-01-07", "2027-01-08", "2027-01-11", "2027-01-12", "2027-01-13"};
    EXPECT(ppos::late_working_days(wd, "2027-01-08", "2027-01-11") == 1, "fri -> mon");
    EXPECT(ppos::late_working_days(wd, "2027-01-08", "2027-01-08") == 0, "on time");
    EXPECT(ppos::late_working_days(wd, "2027-01-08", "2027-01-07") == 0, "early");
    EXPECT(ppos::late_working_days(wd, "2027-01-09", "2027-01-13") == 3, "due on saturday");
    // ブロックした日(01-12 を外す)は数えない
    const std::vector<std::string> blocked = {"2027-01-08", "2027-01-11", "2027-01-13"};
    EXPECT(ppos::late_working_days(blocked, "2027-01-08", "2027-01-13") == 2, "blocked day not counted");
}

void unit_best_fill() {
    ppos::PlanRequest req;
    req.constraints = {120000, 116400, 1};
    for (int i = 0; i < 3; ++i) {
        ppos::Order o;
        o.order_id = "O" + std::to_string(i);
        o.due_date = "2027-01-0" + std::to_string(i + 1);
        req.orders.push_back(o);
    }
    req.orders[0].unit_g = 50000;  // 2個まで
    req.orders[1].unit_g = 7300;
    req.orders[2].unit_g = 3100;
    std::vector<std::int64_t> avail = {2, 10, 10};
    auto fill = ppos::e1::best_fill(req, {0, 1, 2}, avail, 116400, 120000);
    EXPECT(fill.has_value(), "should find a combination");
    std::int64_t total = 0;
    std::map<int, std::int64_t> used;
    for (const auto& it : *fill) {
        total += it.quantity * req.orders[static_cast<std::size_t>(it.order)].unit_g;
        used[it.order] += it.quantity;
    }
    EXPECT(total >= 116400 && total <= 120000, total);
    for (const auto& [o, q] : used) EXPECT(q <= avail[static_cast<std::size_t>(o)], "uses at most avail");
    // 届く最大: 50000*2 + 7300*1 + 3100*4 = 119700? 全探索で確かめる
    std::int64_t best = -1;
    for (int a = 0; a <= 2; ++a)
        for (int b = 0; b <= 10; ++b)
            for (int c = 0; c <= 10; ++c) {
                const std::int64_t s = 50000LL * a + 7300LL * b + 3100LL * c;
                if (s >= 116400 && s <= 120000) best = std::max(best, s);
            }
    EXPECT(total == best, total << " != " << best);
    auto none = ppos::e1::best_fill(req, {1}, {0, 3, 0}, 116400, 120000);
    EXPECT(!none.has_value(), "cannot reach the window");
}

void unit_errors() {
    auto r = run("plan", "{not json");
    EXPECT(r.exit_code == 2, r.exit_code);
    EXPECT(at(at(ppos::json::parse(r.output), "error"), "code").as_string() == "INVALID_JSON", r.output);

    Value req = ppos::json::parse(read_file("contracts/engine/examples/tiny.plan_request.json"));
    // 契約の版違い
    {
        Value bad = req;
        for (auto& kv : bad.as_object())
            if (kv.first == "contract_version") kv.second = Value("0.1.0");
        r = run("plan", ppos::json::dump(bad));
        EXPECT(r.exit_code == 2, r.exit_code);
        EXPECT(at(at(ppos::json::parse(r.output), "error"), "code").as_string() == "CONTRACT_VERSION_MISMATCH", r.output);
        EXPECT(at(ppos::json::parse(r.output), "request_id").as_string() == "example-tiny", r.output);
    }
    // 契約の例 tiny.error.json: 不明な部品
    {
        Value bad = req;
        Value o;
        o.set("order_id", "O9");
        o.set("part_id", "Z");
        o.set("quantity", 1);
        o.set("due_date", "2027-01-05");
        for (auto& kv : bad.as_object())
            if (kv.first == "orders") kv.second.as_array().push_back(o);
        r = run("plan", ppos::json::dump(bad));
        EXPECT(r.exit_code == 2, r.exit_code);
        const Value expected = ppos::json::parse(read_file("contracts/engine/examples/tiny.error.json"));
        EXPECT(ppos::json::parse(r.output) == expected, r.output);
    }
    // 重すぎる部品、重複 ID、未知のキー
    {
        Value bad = req;
        for (auto& kv : bad.as_object())
            if (kv.first == "parts")
                for (auto& p : kv.second.as_array())
                    for (auto& f : p.as_object())
                        if (f.first == "weight_g") f.second = Value(static_cast<std::int64_t>(120001));
        r = run("lots", ppos::json::dump(bad));
        EXPECT(at(at(ppos::json::parse(r.output), "error"), "code").as_string() == "PART_TOO_HEAVY", r.output);
    }
    {
        Value bad = req;
        for (auto& kv : bad.as_object())
            if (kv.first == "parts") kv.second.as_array().push_back(kv.second.as_array()[0]);
        r = run("lots", ppos::json::dump(bad));
        EXPECT(at(at(ppos::json::parse(r.output), "error"), "code").as_string() == "DUPLICATE_ID", r.output);
    }
    {
        Value bad = req;
        bad.set("time_limit_ms", 1000);  // v0.1.0 で廃止した項目
        r = run("plan", ppos::json::dump(bad));
        EXPECT(at(at(ppos::json::parse(r.output), "error"), "code").as_string() == "SCHEMA_VIOLATION", r.output);
    }
    r = run("frobnicate", "{}");
    EXPECT(r.exit_code == 2, r.exit_code);
}

void unit_example_tiny() {
    const std::string req = read_file("contracts/engine/examples/tiny.plan_request.json");
    auto lots = run("lots", req);
    EXPECT(lots.exit_code == 0, lots.output);
    EXPECT(ppos::json::parse(lots.output) == ppos::json::parse(read_file("contracts/engine/examples/tiny.lots.json")),
           lots.output);

    auto plan = run("plan", req);
    EXPECT(plan.exit_code == 0, plan.output);
    const Value expected = ppos::json::parse(read_file("contracts/engine/examples/tiny.plan_result.json"));
    EXPECT(without(ppos::json::parse(plan.output), {"engine", "stats"}) == without(expected, {"engine", "stats"}),
           plan.output);

    // schedule(例の ScheduleRequest)も同じ結果
    auto sched = run("schedule", read_file("contracts/engine/examples/tiny.schedule_request.json"));
    EXPECT(sched.exit_code == 0, sched.output);
    EXPECT(strip_elapsed(sched.output) == strip_elapsed(plan.output), sched.output);
}

void unit_example_out_of_range() {
    auto r = run("evaluate", read_file("contracts/engine/examples/tiny_out_of_range.evaluate_request.json"));
    EXPECT(r.exit_code == 0, r.output);
    const Value expected = ppos::json::parse(read_file("contracts/engine/examples/tiny_out_of_range.plan_result.json"));
    EXPECT(without(ppos::json::parse(r.output), {"engine", "stats"}) == without(expected, {"engine", "stats"}),
           r.output);
    EXPECT(at(at(ppos::json::parse(r.output), "stats"), "stopped_by").as_string() == "not_optimized", r.output);
}

void unit_evaluate_violations() {
    // 使えない日、回数を超える枠、同じ枠の重複、不明な受注、数量の超過
    Value input = ppos::json::parse(read_file("contracts/engine/examples/tiny_out_of_range.evaluate_request.json"));
    auto entry = [](const char* date, int idx, const char* lot, const char* order, int qty) {
        Value item;
        item.set("order_id", order);
        item.set("quantity", qty);
        Value e;
        e.set("date", date);
        e.set("pour_index", idx);
        e.set("lot_id", lot);
        e.set("items", ppos::json::Array{item});
        return e;
    };
    ppos::json::Array sched = {entry("2027-01-06", 1, "L1", "O1", 3), entry("2027-01-04", 2, "L2", "O2", 1),
                               entry("2027-01-05", 1, "L3", "O2", 1), entry("2027-01-05", 1, "L4", "ZZ", 1)};
    for (auto& kv : input.as_object())
        if (kv.first == "schedule") kv.second = Value(sched);
    auto r = run("evaluate", ppos::json::dump(input));
    EXPECT(r.exit_code == 0, r.output);
    const Value out = ppos::json::parse(r.output);
    std::multiset<std::string> codes;
    for (const auto& v : at(out, "violations").as_array()) codes.insert(at(v, "code").as_string());
    EXPECT(codes.count("DAY_NOT_AVAILABLE") == 1, r.output);
    EXPECT(codes.count("POUR_SLOT_FULL") == 1, r.output);
    EXPECT(codes.count("DUPLICATE_SLOT") == 1, r.output);
    EXPECT(codes.count("UNKNOWN_ORDER") == 1, r.output);
    EXPECT(codes.count("QUANTITY_MISMATCH") == 1, r.output);
    EXPECT(codes.count("LOT_OUT_OF_RANGE") == 2, r.output);
    for (const auto& o : at(out, "orders").as_array()) {
        EXPECT(at(o, "unassigned_quantity").as_int() >= 0, r.output);
    }
}

// 再計算(v0.3.0 fixed_pours): 契約の例と同じ結果
void unit_example_replan() {
    auto r = run("plan", read_file("contracts/engine/examples/tiny_replan.plan_request.json"));
    EXPECT(r.exit_code == 0, r.output);
    const Value expected = ppos::json::parse(read_file("contracts/engine/examples/tiny_replan.plan_result.json"));
    EXPECT(without(ppos::json::parse(r.output), {"engine", "stats"}) == without(expected, {"engine", "stats"}), r.output);
}

// 再計算: 大きい工場の計画の最初の 3 回を固定し、急な注文を足して組み直す
void unit_replan_large() {
    const std::string text = read_file("testdata/engine/large.plan_request.json");
    Value req = ppos::json::parse(text);
    const Value first = ppos::json::parse(run("plan", text).output);
    ppos::json::Array fixed;
    std::vector<std::string> fixed_dump;
    for (std::size_t i = 0; i < 3; ++i) {
        const Value& s = at(first, "schedule").as_array()[i];
        Value f;
        f.set("date", at(s, "date"));
        f.set("pour_index", at(s, "pour_index"));
        // 前の計画の番号(ほかの湯入れの連番と重なるように L0005〜L0007 にする)
        f.set("lot_id", "L000" + std::to_string(i + 5));
        ppos::json::Array items;
        for (const auto& it : at(at(s, "lot"), "items").as_array()) {
            Value x;
            x.set("order_id", at(it, "order_id"));
            x.set("quantity", at(it, "quantity"));
            items.push_back(x);
        }
        f.set("items", items);
        fixed.push_back(f);
        fixed_dump.push_back(ppos::json::dump(at(at(s, "lot"), "items")));
    }
    req.set("fixed_pours", fixed);
    // 急な注文: 最初の受注の部品を 40 個、納期は計画の 2 日目
    const Value& o0 = at(req, "orders").as_array()[0];
    Value rush;
    rush.set("order_id", "RUSH-1");
    rush.set("part_id", at(o0, "part_id"));
    rush.set("quantity", 40);
    rush.set("due_date", at(at(req, "available_days").as_array()[1], "date"));
    for (auto& kv : req.as_object())
        if (kv.first == "orders") kv.second.as_array().push_back(rush);
    const std::string req_text = ppos::json::dump(req);
    auto r1 = run("plan", req_text);
    auto r2 = run("plan", req_text);
    EXPECT(r1.exit_code == 0, r1.output.substr(0, 400));
    EXPECT(strip_elapsed(r1.output) == strip_elapsed(r2.output), "replan must be deterministic");
    const Value out = ppos::json::parse(r1.output);
    std::size_t fixed_seen = 0, rush_qty = 0;
    std::set<std::string> ids;
    for (const auto& s : at(out, "schedule").as_array()) {
        EXPECT(ids.insert(at(at(s, "lot"), "lot_id").as_string()).second, "lot_id must be unique");
        if (at(s, "fixed").as_bool()) {
            EXPECT(at(at(s, "lot"), "lot_id").as_string() == "L000" + std::to_string(fixed_seen + 5), "fixed lot_id kept");
            EXPECT(fixed_seen < 3 && at(s, "date") == at(fixed[fixed_seen], "date") &&
                       ppos::json::dump(at(at(s, "lot"), "items")) == fixed_dump[fixed_seen],
                   "fixed pour must stay as given");
            ++fixed_seen;
        }
        for (const auto& it : at(at(s, "lot"), "items").as_array())
            if (at(it, "order_id").as_string() == "RUSH-1") rush_qty += static_cast<std::size_t>(at(it, "quantity").as_int());
    }
    EXPECT(fixed_seen == 3, fixed_seen);
    EXPECT(rush_qty == 40, "rush order should be scheduled, got " << rush_qty);
    const std::int64_t total = at(at(at(out, "evaluation"), "objective"), "total").as_int();
    const std::int64_t base = at(at(at(at(out, "baseline"), "evaluation"), "objective"), "total").as_int();
    EXPECT(total <= base, total << " > " << base);

    // lots → schedule でも同じ
    auto lots = run("lots", req_text);
    Value sreq;
    sreq.set("contract_version", "0.4.0");
    sreq.set("request", req);
    sreq.set("lots", ppos::json::parse(lots.output));
    EXPECT(strip_elapsed(run("schedule", ppos::json::dump(sreq)).output) == strip_elapsed(r1.output), "schedule != plan");

    // 固定の湯入れを動かした手直しは FIXED_POUR_CHANGED
    Value ereq;
    ereq.set("contract_version", "0.4.0");
    ereq.set("request", req);
    ppos::json::Array esched;
    for (const auto& s : at(out, "schedule").as_array()) {
        Value e;
        e.set("date", at(s, "date"));
        e.set("pour_index", at(s, "pour_index"));
        e.set("lot_id", at(at(s, "lot"), "lot_id"));
        ppos::json::Array items;
        for (const auto& it : at(at(s, "lot"), "items").as_array()) {
            Value i;
            i.set("order_id", at(it, "order_id"));
            i.set("quantity", at(it, "quantity"));
            items.push_back(i);
        }
        e.set("items", items);
        esched.push_back(e);
    }
    Value same = ereq;
    same.set("schedule", esched);
    const Value ok = ppos::json::parse(run("evaluate", ppos::json::dump(same)).output);
    EXPECT(at(ok, "violations").as_array().empty(), ppos::json::dump(at(ok, "violations")));
    EXPECT(at(ok, "evaluation") == at(out, "evaluation"), "evaluate reproduces replan evaluation");
    // 1 回目と 4 回目の湯入れの日を入れ替える
    Value d0 = at(esched[0], "date"), d3 = at(esched[3], "date");
    for (auto& kv : esched[0].as_object())
        if (kv.first == "date") kv.second = d3;
    for (auto& kv : esched[3].as_object())
        if (kv.first == "date") kv.second = d0;
    Value moved = ereq;
    moved.set("schedule", esched);
    const Value bad = ppos::json::parse(run("evaluate", ppos::json::dump(moved)).output);
    std::size_t changed = 0;
    for (const auto& v : at(bad, "violations").as_array())
        if (at(v, "code").as_string() == "FIXED_POUR_CHANGED") ++changed;
    EXPECT(changed == 1, ppos::json::dump(at(bad, "violations")));

    // 範囲外の固定、使えない枠の固定は入力の誤り
    Value wrong = req;
    for (auto& kv : wrong.as_object())
        if (kv.first == "fixed_pours")
            for (auto& f : kv.second.as_array()[0].as_object())
                if (f.first == "date") f.second = Value("2026-01-01");
    auto e = run("plan", ppos::json::dump(wrong));
    EXPECT(e.exit_code == 2, e.exit_code);
    EXPECT(at(at(ppos::json::parse(e.output), "error"), "code").as_string() == "INVALID_FIXED_POUR", e.output);
}

// 計画の schedule → EvaluateRequest.schedule の形
ppos::json::Array eval_schedule(const Value& out) {
    ppos::json::Array esched;
    for (const auto& s : at(out, "schedule").as_array()) {
        Value e;
        e.set("date", at(s, "date"));
        e.set("pour_index", at(s, "pour_index"));
        e.set("lot_id", at(at(s, "lot"), "lot_id"));
        ppos::json::Array items;
        for (const auto& it : at(at(s, "lot"), "items").as_array()) {
            Value i;
            i.set("order_id", at(it, "order_id"));
            i.set("quantity", at(it, "quantity"));
            items.push_back(i);
        }
        e.set("items", items);
        esched.push_back(e);
    }
    return esched;
}

// 既にあるキーの値を置き換える(Value::set は同じキーを足してしまう)
void replace(Value& obj, const std::string& key, Value v) {
    for (auto& kv : obj.as_object()) {
        if (kv.first == key) {
            kv.second = std::move(v);
            return;
        }
    }
    obj.set(key, std::move(v));
}

std::multiset<std::string> violation_codes(const Value& out) {
    std::multiset<std::string> codes;
    for (const auto& v : at(out, "violations").as_array()) codes.insert(at(v, "code").as_string());
    return codes;
}

// v0.4.0 確定した部品だけ固定(refill): 契約の例と同じ結果。O2 を固定し、残りを O1 で埋める
void unit_example_refill() {
    const std::string req_text = read_file("contracts/engine/examples/tiny_refill.plan_request.json");
    auto r = run("plan", req_text);
    EXPECT(r.exit_code == 0, r.output);
    const Value expected = ppos::json::parse(read_file("contracts/engine/examples/tiny_refill.plan_result.json"));
    EXPECT(without(ppos::json::parse(r.output), {"engine", "stats"}) == without(expected, {"engine", "stats"}), r.output);

    // 手直しの検証: そのままなら violations 0 件。確定した O2 を動かすと FIXED_ITEM_CHANGED、埋めた O1 は動かしてよい
    const Value out = ppos::json::parse(r.output);
    const Value req = ppos::json::parse(req_text);
    Value ereq;
    ereq.set("contract_version", "0.4.0");
    ereq.set("request", req);
    ppos::json::Array esched = eval_schedule(out);
    Value same = ereq;
    same.set("schedule", esched);
    const Value ok = ppos::json::parse(run("evaluate", ppos::json::dump(same)).output);
    EXPECT(at(ok, "violations").as_array().empty(), ppos::json::dump(at(ok, "violations")));
    EXPECT(at(ok, "evaluation") == at(out, "evaluation"), "evaluate reproduces the refill plan");
    EXPECT(at(ok, "schedule").as_array()[0] == at(out, "schedule").as_array()[0], "fixed_order_ids reproduced");

    // 1/4 の O1 を 1 個だけ 1/5 へ(埋めた分): 範囲外にはなるが FIXED_ITEM_CHANGED ではない
    auto move = [&](const std::string& order) {
        Value v = ppos::json::parse(ppos::json::dump(Value(esched)));
        auto& arr = v.as_array();
        for (auto& kv : arr[0].as_object()) {
            if (kv.first != "items") continue;
            for (auto& it : kv.second.as_array()) {
                if (at(it, "order_id").as_string() != order) continue;
                for (auto& f : it.as_object())
                    if (f.first == "quantity") f.second = Value(at(it, "quantity").as_int() - 1);
            }
        }
        for (auto& kv : arr[1].as_object()) {
            if (kv.first != "items") continue;
            Value x;
            x.set("order_id", order);
            x.set("quantity", 1);
            kv.second.as_array().push_back(x);
        }
        Value e = ereq;
        e.set("schedule", v);
        return ppos::json::parse(run("evaluate", ppos::json::dump(e)).output);
    };
    const auto filler = violation_codes(move("O1"));
    EXPECT(filler.count("FIXED_ITEM_CHANGED") == 0 && filler.count("LOT_OUT_OF_RANGE") == 2, "filler may move");
    const Value pinned_out = move("O2");
    const auto pinned = violation_codes(pinned_out);
    EXPECT(pinned.count("FIXED_ITEM_CHANGED") == 1, ppos::json::dump(at(pinned_out, "violations")));
    for (const auto& v : at(pinned_out, "violations").as_array()) {
        if (at(v, "code").as_string() == "FIXED_ITEM_CHANGED") {
            EXPECT(at(v, "order_id").as_string() == "O2" && at(v, "lot_id").as_string() == "L0001", ppos::json::dump(v));
        }
    }

    // 確定した部品が上限を超えるのは入力の誤り
    Value heavy = req;
    for (auto& kv : heavy.as_object()) {
        if (kv.first != "fixed_pours") continue;
        for (auto& f : kv.second.as_array()[0].as_object()) {
            if (f.first != "items") continue;
            Value x;
            x.set("order_id", "O4");
            x.set("quantity", 3);
            f.second.as_array().push_back(x);
        }
    }
    auto e = run("plan", ppos::json::dump(heavy));
    EXPECT(e.exit_code == 2, e.output);
    EXPECT(at(at(ppos::json::parse(e.output), "error"), "code").as_string() == "INVALID_FIXED_POUR", e.output);
}

// refill を埋められないとき: 計画は出し、その湯入れを LOT_OUT_OF_RANGE で示す(確定した部品は動かさない)
void unit_refill_cannot_fill() {
    Value req = ppos::json::parse(read_file("contracts/engine/examples/tiny_refill.plan_request.json"));
    ppos::json::Array orders;
    for (const auto& o : at(req, "orders").as_array())
        if (at(o, "order_id").as_string() == "O3") orders.push_back(o);
    replace(req, "orders", orders);
    ppos::json::Array fixed;
    Value f;
    f.set("date", "2027-01-05");
    f.set("pour_index", 1);
    f.set("refill", true);
    Value item;
    item.set("order_id", "O3");
    item.set("quantity", 1);
    f.set("items", ppos::json::Array{item});
    fixed.push_back(f);
    replace(req, "fixed_pours", fixed);
    auto r = run("plan", ppos::json::dump(req));
    EXPECT(r.exit_code == 0, r.output);
    const Value out = ppos::json::parse(r.output);
    EXPECT(at(out, "schedule").as_array().size() == 1, r.output);
    const Value& s = at(out, "schedule").as_array()[0];
    EXPECT(at(s, "date").as_string() == "2027-01-05" && !at(s, "fixed").as_bool(), r.output);
    EXPECT(at(s, "fixed_order_ids").as_array().size() == 1, r.output);
    const auto codes = violation_codes(out);
    EXPECT(codes.size() == 1 && codes.count("LOT_OUT_OF_RANGE") == 1, r.output);
    EXPECT(at(out, "unassigned").as_array().empty(), r.output);
}

// 大きい工場: 最初の 3 回の湯入れから、先頭の部品だけを確定して組み直す
void unit_refill_large() {
    const std::string text = read_file("testdata/engine/large.plan_request.json");
    Value req = ppos::json::parse(text);
    const Value first = ppos::json::parse(run("plan", text).output);
    ppos::json::Array fixed;
    std::vector<std::pair<std::string, Value>> pinned;  // (order_id, quantity)
    for (std::size_t i = 0; i < 3; ++i) {
        const Value& s = at(first, "schedule").as_array()[i];
        const Value& it = at(at(s, "lot"), "items").as_array()[0];
        Value f;
        f.set("date", at(s, "date"));
        f.set("pour_index", at(s, "pour_index"));
        f.set("lot_id", at(at(s, "lot"), "lot_id"));
        f.set("refill", true);
        Value x;
        x.set("order_id", at(it, "order_id"));
        x.set("quantity", at(it, "quantity"));
        f.set("items", ppos::json::Array{x});
        fixed.push_back(f);
        pinned.emplace_back(at(it, "order_id").as_string(), at(it, "quantity"));
    }
    req.set("fixed_pours", fixed);
    const std::string req_text = ppos::json::dump(req);
    auto r1 = run("plan", req_text);
    auto r2 = run("plan", req_text);
    EXPECT(r1.exit_code == 0, r1.output.substr(0, 400));
    EXPECT(strip_elapsed(r1.output) == strip_elapsed(r2.output), "refill must be deterministic");
    const Value out = ppos::json::parse(r1.output);
    EXPECT(at(out, "violations").as_array().empty(), ppos::json::dump(at(out, "violations")));
    std::size_t seen = 0;
    std::map<std::string, std::int64_t> placed;
    for (const auto& s : at(out, "schedule").as_array()) {
        const std::int64_t total = at(at(s, "lot"), "total_g").as_int();
        EXPECT(total >= 116400 && total <= 120000, "invariant 1: " << total);
        for (const auto& it : at(at(s, "lot"), "items").as_array())
            placed[at(it, "order_id").as_string()] += at(it, "quantity").as_int();
        if (seen < 3 && at(s, "date") == at(fixed[seen], "date") && at(s, "pour_index") == at(fixed[seen], "pour_index")) {
            EXPECT(!at(s, "fixed").as_bool(), "refill pour is not fixed");
            EXPECT(at(at(s, "lot"), "lot_id") == at(fixed[seen], "lot_id"), "lot_id kept");
            const auto& ids = at(s, "fixed_order_ids").as_array();
            EXPECT(ids.size() == 1 && ids[0].as_string() == pinned[seen].first, ppos::json::dump(at(s, "fixed_order_ids")));
            bool found = false;
            for (const auto& it : at(at(s, "lot"), "items").as_array())
                found = found || (at(it, "order_id").as_string() == pinned[seen].first && at(it, "quantity") == pinned[seen].second);
            EXPECT(found, "pinned item kept as given");
            ++seen;
        } else {
            EXPECT(at(s, "fixed_order_ids").as_array().empty(), "only refill pours have fixed_order_ids");
        }
    }
    EXPECT(seen == 3, seen);
    for (const auto& u : at(out, "unassigned").as_array())
        placed[at(u, "order_id").as_string()] += at(u, "quantity").as_int();
    for (const auto& o : at(req, "orders").as_array())
        EXPECT(placed[at(o, "order_id").as_string()] == at(o, "quantity").as_int(), "invariant 2");
    const std::int64_t total = at(at(at(out, "evaluation"), "objective"), "total").as_int();
    const std::int64_t base = at(at(at(at(out, "baseline"), "evaluation"), "objective"), "total").as_int();
    EXPECT(total <= base, total << " > " << base);

    // lots → schedule でも同じ、evaluate でも同じ評価
    auto lots = run("lots", req_text);
    Value sreq;
    sreq.set("contract_version", "0.4.0");
    sreq.set("request", req);
    sreq.set("lots", ppos::json::parse(lots.output));
    EXPECT(strip_elapsed(run("schedule", ppos::json::dump(sreq)).output) == strip_elapsed(r1.output), "schedule != plan");
    Value ereq;
    ereq.set("contract_version", "0.4.0");
    ereq.set("request", req);
    ereq.set("schedule", eval_schedule(out));
    const Value ev = ppos::json::parse(run("evaluate", ppos::json::dump(ereq)).output);
    EXPECT(at(ev, "violations").as_array().empty(), ppos::json::dump(at(ev, "violations")));
    EXPECT(at(ev, "evaluation") == at(out, "evaluation"), "evaluate reproduces refill evaluation");
}

// ---- ダミーデータ ----

void dataset(const std::string& name, std::int64_t max_iterations = -1) {
    std::string req_text = read_file("testdata/engine/" + name + ".plan_request.json");
    if (max_iterations >= 0) {
        Value r = ppos::json::parse(req_text);
        for (auto& kv : r.as_object())
            if (kv.first == "settings")
                for (auto& s : kv.second.as_object())
                    if (s.first == "max_iterations") s.second = Value(max_iterations);
        req_text = ppos::json::dump(r);
    }
    const Value req = ppos::json::parse(req_text);
    const auto t0 = std::chrono::steady_clock::now();
    auto first = run("plan", req_text);
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count();
    std::cerr << name << ": plan took " << ms << " ms\n";
    EXPECT(first.exit_code == 0, first.output);
    if (first.exit_code != 0) return;
    EXPECT(ms < 60000, "plan must finish within 60 s, took " << ms << " ms");

    // 決定性(不変条件 4)
    auto second = run("plan", req_text);
    EXPECT(strip_elapsed(first.output) == strip_elapsed(second.output), "two runs differ");

    const Value out = ppos::json::parse(first.output);
    const Value& c = at(req, "constraints");
    const std::int64_t cap = at(c, "pour_capacity_g").as_int();
    const std::int64_t min = at(c, "min_fill_g").as_int();
    std::map<std::string, std::int64_t> pours;
    for (const auto& d : at(req, "available_days").as_array()) pours[at(d, "date").as_string()] = at(d, "pour_count").as_int();
    std::map<std::string, std::int64_t> unit;
    for (const auto& p : at(req, "parts").as_array()) unit[at(p, "part_id").as_string()] = at(p, "weight_g").as_int();
    std::map<std::string, std::int64_t> placed;

    std::string prev_slot;
    for (const auto& s : at(out, "schedule").as_array()) {
        const Value& lot = at(s, "lot");
        std::int64_t total = 0;
        for (const auto& it : at(lot, "items").as_array()) {
            EXPECT(at(it, "weight_g").as_int() == at(it, "quantity").as_int() * unit[at(it, "part_id").as_string()], "weight_g");
            total += at(it, "weight_g").as_int();
            placed[at(it, "order_id").as_string()] += at(it, "quantity").as_int();
        }
        EXPECT(total == at(lot, "total_g").as_int(), "total_g");
        EXPECT(min <= total && total <= cap, "invariant 1: lot " << at(lot, "lot_id").as_string() << " total " << total);
        EXPECT(at(lot, "remainder_g").as_int() == cap - total, "remainder_g");
        const std::string date = at(s, "date").as_string();
        const std::int64_t idx = at(s, "pour_index").as_int();
        EXPECT(pours.count(date) == 1 && idx >= 1 && idx <= pours[date], "slot " << date << "#" << idx << " not available");
        char key[64];
        std::snprintf(key, sizeof key, "%s#%02d", date.c_str(), static_cast<int>(idx));
        EXPECT(prev_slot < key, "schedule must be in ascending slot order");
        prev_slot = key;
    }
    std::string prev_unassigned;
    for (const auto& u : at(out, "unassigned").as_array()) {
        placed[at(u, "order_id").as_string()] += at(u, "quantity").as_int();
        EXPECT(prev_unassigned < at(u, "order_id").as_string(), "unassigned sorted by order_id");
        prev_unassigned = at(u, "order_id").as_string();
    }
    const auto& in_orders = at(req, "orders").as_array();
    const auto& out_orders = at(out, "orders").as_array();
    EXPECT(in_orders.size() == out_orders.size(), "orders count");
    std::int64_t late_orders = 0;
    for (std::size_t i = 0; i < in_orders.size() && i < out_orders.size(); ++i) {
        const std::string oid = at(in_orders[i], "order_id").as_string();
        const std::int64_t q = at(in_orders[i], "quantity").as_int();
        EXPECT(at(out_orders[i], "order_id").as_string() == oid, "orders in input order");
        EXPECT(placed[oid] == q, "invariant 2: order " << oid);
        EXPECT(at(out_orders[i], "scheduled_quantity").as_int() + at(out_orders[i], "unassigned_quantity").as_int() == q,
               "invariant 2 summary " << oid);
        const Value& ld = at(out_orders[i], "late_days");
        if (!ld.is_null() && ld.as_int() > 0) ++late_orders;
    }
    // 不変条件 3: 遅れは late_items と orders の両方に出る
    std::set<std::string> late_in_items;
    for (const auto& s : at(out, "schedule").as_array())
        for (const auto& li : at(s, "late_items").as_array()) late_in_items.insert(at(li, "order_id").as_string());
    for (const auto& o : out_orders) {
        const Value& ld = at(o, "late_days");
        if (!ld.is_null() && ld.as_int() > 0)
            EXPECT(late_in_items.count(at(o, "order_id").as_string()) == 1, "invariant 3: " << at(o, "order_id").as_string());
    }
    const Value& ev = at(out, "evaluation");
    EXPECT(at(ev, "late_order_count").as_int() == late_orders, "late_order_count");
    const Value& obj = at(ev, "objective");
    EXPECT(at(obj, "total").as_int() == at(obj, "unfilled").as_int() + at(obj, "lateness").as_int() + at(obj, "remainder").as_int(),
           "objective total");
    const std::int64_t base_total = at(at(at(at(out, "baseline"), "evaluation"), "objective"), "total").as_int();
    EXPECT(at(obj, "total").as_int() <= base_total, "quality: plan " << at(obj, "total").as_int() << " > baseline " << base_total);
    EXPECT(at(out, "violations").as_array().empty(), "plan has no violations");
    std::cerr << name << ": objective " << at(obj, "total").as_int() << " (baseline " << base_total << "), pours "
              << at(ev, "pour_count").as_int() << ", remainder " << at(ev, "total_remainder_g").as_int() << " g, unassigned "
              << at(ev, "unassigned_g").as_int() << " g, late orders " << late_orders << ", iterations "
              << at(at(out, "stats"), "iterations").as_int() << " (" << at(at(out, "stats"), "stopped_by").as_string() << ")\n";

    // lots → schedule が plan と同じ(E1→E2 の受け渡し形式が欠けていない)
    auto lots = run("lots", req_text);
    EXPECT(lots.exit_code == 0, lots.output);
    Value sreq;
    sreq.set("contract_version", "0.4.0");
    sreq.set("request", req);
    sreq.set("lots", ppos::json::parse(lots.output));
    auto sched = run("schedule", ppos::json::dump(sreq));
    EXPECT(sched.exit_code == 0, sched.output);
    EXPECT(strip_elapsed(sched.output) == strip_elapsed(first.output), "schedule(lots(req)) != plan(req)");

    // 計画をそのまま evaluate すると同じ評価で violations 0 件
    Value ereq;
    ereq.set("contract_version", "0.4.0");
    ereq.set("request", req);
    ppos::json::Array esched;
    for (const auto& s : at(out, "schedule").as_array()) {
        Value e;
        e.set("date", at(s, "date"));
        e.set("pour_index", at(s, "pour_index"));
        e.set("lot_id", at(at(s, "lot"), "lot_id"));
        ppos::json::Array items;
        for (const auto& it : at(at(s, "lot"), "items").as_array()) {
            Value i;
            i.set("order_id", at(it, "order_id"));
            i.set("quantity", at(it, "quantity"));
            items.push_back(i);
        }
        e.set("items", items);
        esched.push_back(e);
    }
    ereq.set("schedule", esched);
    auto evr = run("evaluate", ppos::json::dump(ereq));
    EXPECT(evr.exit_code == 0, evr.output);
    const Value eout = ppos::json::parse(evr.output);
    EXPECT(at(eout, "violations").as_array().empty(), evr.output.substr(0, 500));
    EXPECT(at(eout, "evaluation") == ev, "evaluate must reproduce the evaluation");
    EXPECT(at(eout, "unassigned") == at(out, "unassigned"), "evaluate must reproduce unassigned");
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        std::cerr << "usage: ppos-engine-tests unit <name> | dataset <name> | perf <name>\n";
        return 2;
    }
    const std::string kind = argv[1], name = argv[2];
    const std::map<std::string, std::function<void()>> units = {
        {"json", unit_json},
        {"rate", unit_rate},
        {"late_days", unit_late_days},
        {"best_fill", unit_best_fill},
        {"errors", unit_errors},
        {"example_tiny", unit_example_tiny},
        {"example_out_of_range", unit_example_out_of_range},
        {"evaluate_violations", unit_evaluate_violations},
        {"example_replan", unit_example_replan},
        {"replan_large", unit_replan_large},
        {"example_refill", unit_example_refill},
        {"refill_cannot_fill", unit_refill_cannot_fill},
        {"refill_large", unit_refill_large},
    };
    try {
        if (kind == "unit") {
            auto it = units.find(name);
            if (it == units.end()) {
                std::cerr << "unknown unit test " << name << "\n";
                return 2;
            }
            it->second();
        } else if (kind == "dataset") {
            dataset(name);
        } else if (kind == "perf") {
            // 推奨する既定値 max_iterations = 10,000,000 で v1.0 の上限の規模を 60 秒以内に
            dataset(name, 10000000);
        } else {
            std::cerr << "unknown kind " << kind << "\n";
            return 2;
        }
    } catch (const std::exception& e) {
        std::cerr << "exception: " << e.what() << "\n";
        return 1;
    }
    if (failures > 0) {
        std::cerr << failures << " failure(s)\n";
        return 1;
    }
    std::cout << "ok\n";
    return 0;
}
