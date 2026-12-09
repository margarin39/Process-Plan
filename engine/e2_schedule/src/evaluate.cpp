// 評価(F4)、金額(F9)、PlanResult の組み立て、evaluate コマンド(手直しの検証)。
#include <algorithm>
#include <cmath>
#include <map>
#include <set>

#include "ppos/e2/schedule.hpp"

namespace ppos::e2 {

std::string rate_text(std::int64_t num, std::int64_t den) {
    // 四捨五入: round(num / den × 10^6)。整数だけで計算するので PC によらず同じ表記になる
    const std::int64_t scaled = (num * 2000000 + den) / (2 * den);
    std::string frac = std::to_string(scaled % 1000000);
    frac = std::string(6 - frac.size(), '0') + frac;
    while (frac.size() > 1 && frac.back() == '0') frac.pop_back();
    return std::to_string(scaled / 1000000) + "." + frac;
}

namespace {

// 余り g から金額(円、四捨五入)。単価や損失率が未設定なら値なし。
bool remelt_yen(const PlanRequest& req, std::int64_t remainder_g, std::int64_t& out) {
    if (!req.pricing.unit_price_yen_per_kg) return false;
    out = std::llround(static_cast<double>(remainder_g) * *req.pricing.unit_price_yen_per_kg / 1000.0);
    return true;
}

bool loss_yen(const PlanRequest& req, std::int64_t remainder_g, std::int64_t& out) {
    if (!req.pricing.unit_price_yen_per_kg || !req.pricing.remelt_loss_rate) return false;
    out = std::llround(static_cast<double>(remainder_g) * *req.pricing.unit_price_yen_per_kg / 1000.0 *
                       *req.pricing.remelt_loss_rate);
    return true;
}

json::Value money_json(bool has_remelt, std::int64_t remelt, bool has_loss, std::int64_t loss) {
    json::Value m;
    m.set("remelt_amount_yen", has_remelt ? json::Value(remelt) : json::Value(nullptr));
    m.set("loss_amount_yen", has_loss ? json::Value(loss) : json::Value(nullptr));
    return m;
}

std::int64_t lot_remainder(const PlanRequest& req, const Lot& lot) {
    return std::max<std::int64_t>(0, req.constraints.pour_capacity_g - lot.total_g);
}

// 受注ごとの最後の湯入れの日
std::vector<std::string> completion_dates(const PlanRequest& req, const ScheduleResult& plan) {
    std::vector<std::string> done(req.orders.size());
    for (const auto& p : plan.placements) {
        for (const auto& it : p.lot.items) {
            auto& d = done[static_cast<std::size_t>(it.order)];
            if (d.empty() || d < p.date) d = p.date;
        }
    }
    return done;
}

json::Value evaluation_json(const PlanRequest& req, const Evaluation& e) {
    json::Value v;
    v.set("pour_count", e.pour_count);
    v.set("total_metal_g", e.total_metal_g);
    v.set("total_remainder_g", e.total_remainder_g);
    v.set("remainder_rate", e.pour_count == 0
                                ? json::Value(nullptr)
                                : json::Value::raw_number(rate_text(e.total_remainder_g,
                                                                    e.pour_count * req.constraints.pour_capacity_g)));
    v.set("unassigned_g", e.unassigned_g);
    v.set("late_order_count", e.late_order_count);
    v.set("total_late_days", e.total_late_days);
    v.set("max_late_days", e.max_late_days);
    json::Value o;
    o.set("unfilled", e.obj_unfilled);
    o.set("lateness", e.obj_lateness);
    o.set("remainder", e.obj_remainder);
    o.set("total", e.obj_total);
    v.set("objective", std::move(o));
    v.set("money", money_json(e.has_remelt, e.remelt_yen, e.has_loss, e.loss_yen));
    return v;
}

}  // namespace

Evaluation evaluate(const PlanRequest& req, const ScheduleResult& plan) {
    Evaluation e;
    e.pour_count = static_cast<std::int64_t>(plan.placements.size());
    std::int64_t late_weighted = 0;  // Σ 遅れ日数 × 重量
    for (const auto& p : plan.placements) {
        e.total_metal_g += p.lot.total_g;
        e.total_remainder_g += lot_remainder(req, p.lot);
        for (const auto& it : p.lot.items) {
            const Order& o = req.orders[static_cast<std::size_t>(it.order)];
            late_weighted += late_working_days(req.working_days, o.due_date, p.date) * it.quantity * o.unit_g;
        }
    }
    for (std::size_t i = 0; i < req.orders.size(); ++i) e.unassigned_g += plan.unassigned[i] * req.orders[i].unit_g;
    const auto done = completion_dates(req, plan);
    for (std::size_t i = 0; i < req.orders.size(); ++i) {
        if (done[i].empty()) continue;
        const std::int64_t late = late_working_days(req.working_days, req.orders[i].due_date, done[i]);
        if (late > 0) ++e.late_order_count;
        e.total_late_days += late;
        e.max_late_days = std::max(e.max_late_days, late);
    }
    e.obj_unfilled = req.weights.unfilled * e.unassigned_g;
    e.obj_lateness = req.weights.lateness * late_weighted;
    e.obj_remainder = req.weights.remainder * e.total_remainder_g;
    e.obj_total = e.obj_unfilled + e.obj_lateness + e.obj_remainder;
    e.has_remelt = remelt_yen(req, e.total_remainder_g, e.remelt_yen);
    e.has_loss = loss_yen(req, e.total_remainder_g, e.loss_yen);
    return e;
}

json::Value plan_result_json(const PlanRequest& req, const ScheduleResult& plan, const ScheduleResult& baseline,
                             const json::Array& violations) {
    const Evaluation ev = evaluate(req, plan);
    const Evaluation be = evaluate(req, baseline);

    json::Value v;
    v.set("contract_version", kContractVersion);
    v.set("request_id", req.request_id);
    v.set("status", "ok");
    json::Value engine;
    engine.set("name", "ppos-engine");
    engine.set("version", PPOS_ENGINE_VERSION);
    v.set("engine", std::move(engine));

    json::Array schedule;
    for (const auto& p : plan.placements) {
        json::Value s;
        s.set("date", p.date);
        s.set("pour_index", p.pour_index);
        s.set("fixed", p.fixed);
        // 個数を固定した受注(lot.items の順)。v0.4.0
        json::Array fixed_ids;
        for (const auto& it : p.lot.items) {
            if (std::find(p.fixed_orders.begin(), p.fixed_orders.end(), it.order) != p.fixed_orders.end()) {
                fixed_ids.push_back(json::Value(req.orders[static_cast<std::size_t>(it.order)].order_id));
            }
        }
        s.set("fixed_order_ids", json::Value(std::move(fixed_ids)));
        s.set("lot", e1::lot_json(req, p.lot, p.lot_id));
        const std::int64_t rem = lot_remainder(req, p.lot);
        s.set("remainder_rate", json::Value::raw_number(rate_text(rem, req.constraints.pour_capacity_g)));
        json::Array late_items;
        for (const auto& it : p.lot.items) {
            const Order& o = req.orders[static_cast<std::size_t>(it.order)];
            const int late = late_working_days(req.working_days, o.due_date, p.date);
            if (late <= 0) continue;
            json::Value li;
            li.set("order_id", o.order_id);
            li.set("due_date", o.due_date);
            li.set("late_days", late);
            late_items.push_back(std::move(li));
        }
        s.set("late_items", std::move(late_items));
        std::int64_t remelt = 0, loss = 0;
        const bool hr = remelt_yen(req, rem, remelt);
        const bool hl = loss_yen(req, rem, loss);
        s.set("money", money_json(hr, remelt, hl, loss));
        schedule.push_back(std::move(s));
    }
    v.set("schedule", std::move(schedule));
    v.set("unassigned", e1::unassigned_json(req, plan.unassigned, plan.reason));

    json::Array orders;
    const auto done = completion_dates(req, plan);
    for (std::size_t i = 0; i < req.orders.size(); ++i) {
        const Order& o = req.orders[i];
        json::Value s;
        s.set("order_id", o.order_id);
        s.set("due_date", o.due_date);
        s.set("quantity", o.quantity);
        // evaluate で数量を超えて置いたときも unassigned は 0 未満にしない(violations に QUANTITY_MISMATCH を出す)
        const std::int64_t unassigned = std::max<std::int64_t>(0, plan.unassigned[i]);
        std::int64_t scheduled = 0;
        for (const auto& p : plan.placements) {
            for (const auto& it : p.lot.items) {
                if (static_cast<std::size_t>(it.order) == i) scheduled += it.quantity;
            }
        }
        s.set("scheduled_quantity", scheduled);
        s.set("unassigned_quantity", unassigned);
        if (done[i].empty()) {
            s.set("completion_date", nullptr);
            s.set("late_days", nullptr);
        } else {
            s.set("completion_date", done[i]);
            s.set("late_days", late_working_days(req.working_days, o.due_date, done[i]));
        }
        orders.push_back(std::move(s));
    }
    v.set("orders", std::move(orders));
    v.set("evaluation", evaluation_json(req, ev));
    json::Value base;
    base.set("evaluation", evaluation_json(req, be));
    v.set("baseline", std::move(base));

    json::Value diff;
    diff.set("objective_total", be.obj_total - ev.obj_total);
    diff.set("total_remainder_g", be.total_remainder_g - ev.total_remainder_g);
    diff.set("remelt_amount_yen",
             (be.has_remelt && ev.has_remelt) ? json::Value(be.remelt_yen - ev.remelt_yen) : json::Value(nullptr));
    diff.set("loss_amount_yen",
             (be.has_loss && ev.has_loss) ? json::Value(be.loss_yen - ev.loss_yen) : json::Value(nullptr));
    v.set("difference", std::move(diff));

    json::Value stats;
    stats.set("elapsed_ms", 0);
    stats.set("iterations", plan.iterations);
    stats.set("stopped_by", plan.stopped_by);
    v.set("stats", std::move(stats));
    v.set("violations", json::Value(violations));
    return v;
}

void add_fixed_and_number(const PlanRequest& req, std::vector<Placement>& placements, char prefix) {
    for (const auto& f : req.fixed_pours) {
        Placement p;
        p.date = f.date;
        p.pour_index = f.pour_index;
        for (const auto& [o, q] : f.items) p.lot.items.push_back(LotItem{o, q});
        normalize_lot(req, p.lot);
        // refill(確定した部品だけ固定)は、埋めた分を含めて動かさないが fixed にはしない(手直しで埋めた分は動かせる)
        p.fixed = !f.refill;
        for (const auto& [o, q] : f.pinned) p.fixed_orders.push_back(o);
        p.lot_id = f.lot_id;
        p.given_id = !f.lot_id.empty();
        placements.push_back(std::move(p));
    }
    std::sort(placements.begin(), placements.end(), [](const Placement& a, const Placement& b) {
        if (a.date != b.date) return a.date < b.date;
        return a.pour_index < b.pour_index;
    });
    // 固定の湯入れは渡された lot_id のまま。ほかは枠の順に連番(固定の lot_id と重ならない番号を使う)
    std::set<std::string> taken;
    for (const auto& p : placements)
        if (p.given_id) taken.insert(p.lot_id);
    std::size_t n = 0;
    for (auto& p : placements) {
        if (p.given_id) continue;
        do {
            p.lot_id = lot_id(prefix, ++n);
        } while (taken.count(p.lot_id) != 0);
    }
}

ScheduleResult schedule_in_order(const PlanRequest& req, const std::vector<Lot>& lots,
                                 const std::vector<std::int64_t>& unassigned) {
    ScheduleResult r;
    r.unassigned = unassigned;
    const auto slots = free_slots(req);
    for (std::size_t i = 0; i < lots.size(); ++i) {
        if (i < slots.size()) {
            Lot lot = lots[i];
            normalize_lot(req, lot);
            r.placements.push_back(Placement{slots[i].date, slots[i].pour_index, "", std::move(lot), false, false, {}});
        } else {
            for (const auto& it : lots[i].items) r.unassigned[static_cast<std::size_t>(it.order)] += it.quantity;
        }
    }
    add_fixed_and_number(req, r.placements, 'B');
    r.reason = lots.size() > slots.size() ? "NO_AVAILABLE_DAY" : "CANNOT_FILL";
    r.iterations = 0;
    r.stopped_by = "not_optimized";
    return r;
}

// ---- evaluate: カレンダー上で手直しした計画を検証して評価し直す(最適化しない) ----

json::Value run_evaluate(const json::Value& input) {
    check::object(input, "");
    check::only_keys(input, {"contract_version", "request", "schedule"}, "");
    check_contract_version(input, "");
    PlanRequest req = parse_plan_request(check::field(input, "request", ""), "/request");
    e1::fill_refill_pours(req);  // 比較基準を plan と同じにするため
    const auto& c = req.constraints;

    struct Entry {
        std::size_t index;
        std::string date;
        int pour_index;
        std::string lot_id;
        Lot lot;
        std::vector<std::string> unknown_orders;
    };
    std::vector<Entry> entries;
    const json::Array& sched = check::array(check::field(input, "schedule", ""), "/schedule");
    for (std::size_t i = 0; i < sched.size(); ++i) {
        const std::string sp = "/schedule/" + std::to_string(i);
        const json::Value& s = check::object(sched[i], sp);
        check::only_keys(s, {"date", "pour_index", "lot_id", "items"}, sp);
        Entry e;
        e.index = i;
        e.date = check::date(check::field(s, "date", sp), sp + "/date");
        e.pour_index = static_cast<int>(check::integer(check::field(s, "pour_index", sp), sp + "/pour_index", 1, 10));
        e.lot_id = check::id(check::field(s, "lot_id", sp), sp + "/lot_id");
        const json::Array& items = check::array(check::field(s, "items", sp), sp + "/items");
        if (items.empty()) throw EngineError("SCHEMA_VIOLATION", sp + "/items: must not be empty", sp + "/items");
        for (std::size_t j = 0; j < items.size(); ++j) {
            const std::string ip = sp + "/items/" + std::to_string(j);
            const json::Value& it = check::object(items[j], ip);
            check::only_keys(it, {"order_id", "quantity"}, ip);
            const std::string& oid = check::id(check::field(it, "order_id", ip), ip + "/order_id");
            const std::int64_t q = check::integer(check::field(it, "quantity", ip), ip + "/quantity", 1, 1000000000);
            const int o = req.order_index(oid);
            if (o < 0) {
                e.unknown_orders.push_back(oid);
                continue;
            }
            auto found = std::find_if(e.lot.items.begin(), e.lot.items.end(),
                                      [&](const LotItem& x) { return x.order == o; });
            if (found == e.lot.items.end()) e.lot.items.push_back(LotItem{o, q});
            else found->quantity += q;
        }
        normalize_lot(req, e.lot);
        entries.push_back(std::move(e));
    }
    std::stable_sort(entries.begin(), entries.end(), [](const Entry& a, const Entry& b) {
        if (a.date != b.date) return a.date < b.date;
        return a.pour_index < b.pour_index;
    });

    std::map<std::string, int> pours;  // 使える日 → 回数
    for (const auto& d : req.available_days) pours[d.date] = d.pour_count;

    json::Array violations;
    auto violation = [&](const char* code, const std::string& msg, const Entry* e, const std::string* order_id) {
        json::Value v;
        v.set("code", code);
        v.set("message", msg);
        if (e != nullptr) {
            v.set("date", e->date);
            v.set("pour_index", e->pour_index);
            v.set("lot_id", e->lot_id);
            v.set("total_g", e->lot.total_g);
        }
        if (order_id != nullptr) v.set("order_id", *order_id);
        violations.push_back(std::move(v));
    };

    ScheduleResult plan;
    plan.unassigned.resize(req.orders.size());
    for (std::size_t i = 0; i < req.orders.size(); ++i) plan.unassigned[i] = req.orders[i].quantity;
    std::set<std::pair<std::string, int>> used_slots;
    std::size_t valid_slots_used = 0;
    for (const auto& e : entries) {
        const std::string slot = e.date + " #" + std::to_string(e.pour_index);
        auto day = pours.find(e.date);
        const bool day_ok = day != pours.end();
        if (!day_ok) {
            violation("DAY_NOT_AVAILABLE", "lot " + e.lot_id + " is placed on " + e.date + ", which is not available",
                      &e, nullptr);
        } else if (e.pour_index > day->second) {
            violation("POUR_SLOT_FULL",
                      "lot " + e.lot_id + " uses pour " + std::to_string(e.pour_index) + " on " + e.date + ", but only " +
                          std::to_string(day->second) + " pour(s) are available",
                      &e, nullptr);
        }
        if (!used_slots.insert({e.date, e.pour_index}).second) {
            violation("DUPLICATE_SLOT", "more than one lot is placed in " + slot, &e, nullptr);
        } else if (day_ok && e.pour_index <= day->second) {
            ++valid_slots_used;
        }
        for (const auto& oid : e.unknown_orders) {
            violation("UNKNOWN_ORDER", "lot " + e.lot_id + " refers to unknown order " + oid, &e, &oid);
        }
        if (e.lot.items.empty()) continue;  // 部品がすべて不明なロットは計画に入れない
        if (!is_lot_total_in_range(e.lot.total_g, c)) {
            violation("LOT_OUT_OF_RANGE",
                      "lot " + e.lot_id + " total " + std::to_string(e.lot.total_g) + " g is outside [" +
                          std::to_string(c.min_fill_g) + ", " + std::to_string(c.pour_capacity_g) + "]",
                      &e, nullptr);
        }
        for (const auto& it : e.lot.items) plan.unassigned[static_cast<std::size_t>(it.order)] -= it.quantity;
        plan.placements.push_back(Placement{e.date, e.pour_index, e.lot_id, e.lot, false, false, {}});
    }
    // 固定の湯入れ(fixed_pours)が同じ枠に同じ中身で残っているか
    for (const auto& f : req.fixed_pours) {
        if (f.refill) {
            // v0.4.0: 確定した部品だけが、同じ枠に同じ個数で残っていればよい(埋めた分は手直しで動かせる)
            Placement* at = nullptr;
            for (auto& p : plan.placements) {
                if (p.date == f.date && p.pour_index == f.pour_index) {
                    at = &p;
                    break;
                }
            }
            for (const auto& [o, q] : f.pinned) {
                const LotItem* it = nullptr;
                if (at != nullptr) {
                    for (const auto& x : at->lot.items)
                        if (x.order == o) it = &x;
                }
                if (it != nullptr && it->quantity == q) {
                    at->fixed_orders.push_back(o);
                    continue;
                }
                const std::string& oid = req.orders[static_cast<std::size_t>(o)].order_id;
                json::Value v;
                v.set("code", "FIXED_ITEM_CHANGED");
                v.set("message", "confirmed item of order " + oid + " in " + f.date + " #" + std::to_string(f.pour_index) +
                                     " was moved or changed");
                v.set("date", f.date);
                v.set("pour_index", f.pour_index);
                if (!f.lot_id.empty()) v.set("lot_id", f.lot_id);
                v.set("order_id", oid);
                violations.push_back(std::move(v));
            }
            continue;
        }
        Lot want;
        for (const auto& [o, q] : f.items) want.items.push_back(LotItem{o, q});
        normalize_lot(req, want);
        Placement* match = nullptr;
        for (auto& p : plan.placements) {
            if (p.date != f.date || p.pour_index != f.pour_index || p.lot.items.size() != want.items.size()) continue;
            bool same = true;
            for (std::size_t k = 0; k < want.items.size(); ++k) {
                same = same && p.lot.items[k].order == want.items[k].order && p.lot.items[k].quantity == want.items[k].quantity;
            }
            if (same && !p.fixed) {
                match = &p;
                break;
            }
        }
        if (match != nullptr) {
            match->fixed = true;
            for (const auto& it : match->lot.items) match->fixed_orders.push_back(it.order);
            continue;
        }
        json::Value v;
        v.set("code", "FIXED_POUR_CHANGED");
        v.set("message", "fixed pour " + f.date + " #" + std::to_string(f.pour_index) + " was moved or changed");
        v.set("date", f.date);
        v.set("pour_index", f.pour_index);
        violations.push_back(std::move(v));
    }
    std::int64_t unassigned_g = 0;
    for (std::size_t i = 0; i < req.orders.size(); ++i) {
        if (plan.unassigned[i] < 0) {
            const std::string& oid = req.orders[i].order_id;
            violation("QUANTITY_MISMATCH",
                      "order " + oid + " is scheduled " + std::to_string(req.orders[i].quantity - plan.unassigned[i]) +
                          " pcs, more than its quantity " + std::to_string(req.orders[i].quantity),
                      nullptr, &oid);
        } else {
            unassigned_g += plan.unassigned[i] * req.orders[i].unit_g;
        }
    }
    const bool free_slot = valid_slots_used < expand_slots(req).size();
    plan.reason = (free_slot || unassigned_g < c.min_fill_g) ? "CANNOT_FILL" : "NO_AVAILABLE_DAY";
    plan.iterations = 0;
    plan.stopped_by = "not_optimized";

    // 未割り当てに負の数(数量を超えて置いた)は出さない
    ScheduleResult shown = plan;
    for (auto& q : shown.unassigned) q = std::max<std::int64_t>(0, q);

    const e1::LotSet set = e1::build_lot_set(req);
    const ScheduleResult baseline = schedule_in_order(req, set.baseline_lots, set.baseline_unassigned);
    return plan_result_json(req, shown, baseline, violations);
}

}  // namespace ppos::e2
