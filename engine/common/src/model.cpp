#include "ppos/model.hpp"

#include <algorithm>
#include <cstdio>
#include <limits>
#include <map>
#include <set>

namespace ppos {

int PlanRequest::order_index(const std::string& order_id) const {
    for (std::size_t i = 0; i < orders.size(); ++i) {
        if (orders[i].order_id == order_id) return static_cast<int>(i);
    }
    return -1;
}

namespace check {

[[noreturn]] static void violation(const std::string& ptr, const std::string& msg) {
    throw EngineError("SCHEMA_VIOLATION", (ptr.empty() ? std::string("/") : ptr) + ": " + msg, ptr);
}

const json::Value& object(const json::Value& v, const std::string& ptr) {
    if (!v.is_object()) violation(ptr, "must be an object");
    return v;
}

const json::Value& field(const json::Value& obj, const std::string& key, const std::string& ptr) {
    object(obj, ptr);
    const json::Value* f = obj.find(key);
    if (f == nullptr) violation(ptr, "missing required property \"" + key + "\"");
    return *f;
}

void only_keys(const json::Value& obj, const std::vector<std::string>& allowed, const std::string& ptr) {
    for (const auto& kv : obj.as_object()) {
        if (std::find(allowed.begin(), allowed.end(), kv.first) == allowed.end()) {
            violation(ptr, "unknown property \"" + kv.first + "\"");
        }
    }
}

std::int64_t integer(const json::Value& v, const std::string& ptr, std::int64_t min, std::int64_t max) {
    if (!v.is_int()) violation(ptr, "must be an integer");
    if (v.as_int() < min || v.as_int() > max) {
        violation(ptr, "must be between " + std::to_string(min) + " and " + std::to_string(max));
    }
    return v.as_int();
}

const std::string& string(const json::Value& v, const std::string& ptr) {
    if (!v.is_string()) violation(ptr, "must be a string");
    return v.as_string();
}

const std::string& id(const json::Value& v, const std::string& ptr) {
    const std::string& s = string(v, ptr);
    if (s.empty() || s.size() > 64) violation(ptr, "id must be 1 to 64 characters");
    for (char c : s) {
        bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' ||
                  c == '_' || c == '-';
        if (!ok) violation(ptr, "id may contain only A-Z a-z 0-9 . _ -");
    }
    return s;
}

const std::string& date(const json::Value& v, const std::string& ptr) {
    const std::string& s = string(v, ptr);
    bool ok = s.size() == 10 && s[4] == '-' && s[7] == '-';
    for (std::size_t i = 0; ok && i < s.size(); ++i) {
        if (i == 4 || i == 7) continue;
        ok = s[i] >= '0' && s[i] <= '9';
    }
    if (ok) {
        int y = std::stoi(s.substr(0, 4));
        int m = std::stoi(s.substr(5, 2));
        int d = std::stoi(s.substr(8, 2));
        static const int mdays[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
        bool leap = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0;
        ok = m >= 1 && m <= 12 && d >= 1 && d <= mdays[m - 1] + ((m == 2 && leap) ? 1 : 0);
    }
    if (!ok) violation(ptr, "must be a date YYYY-MM-DD");
    return s;
}

const json::Array& array(const json::Value& v, const std::string& ptr) {
    if (!v.is_array()) violation(ptr, "must be an array");
    return v.as_array();
}

}  // namespace check

namespace {

constexpr std::int64_t kInt64Max = std::numeric_limits<std::int64_t>::max();

std::optional<double> number_or_null(const json::Value& v, const std::string& ptr, double min, double max) {
    if (v.is_null()) return std::nullopt;
    if (!v.is_number()) {
        throw EngineError("SCHEMA_VIOLATION", ptr + ": must be a number or null", ptr);
    }
    double d = v.as_double();
    if (!(d >= min && d <= max)) {
        throw EngineError("SCHEMA_VIOLATION", ptr + ": out of range", ptr);
    }
    return d;
}

}  // namespace

void check_contract_version(const json::Value& root, const std::string& pointer) {
    const json::Value& cv = check::field(root, "contract_version", pointer);
    const std::string& s = check::string(cv, pointer + "/contract_version");
    if (s != kContractVersion) {
        throw EngineError("CONTRACT_VERSION_MISMATCH",
                          "contract_version " + s + " is not supported (engine speaks " + kContractVersion + ")",
                          pointer + "/contract_version");
    }
}

PlanRequest parse_plan_request(const json::Value& v, const std::string& P) {
    check::object(v, P);
    check::only_keys(v,
                     {"contract_version", "request_id", "constraints", "parts", "orders", "available_days",
                      "working_days", "pricing", "settings", "fixed_pours"},
                     P);
    check_contract_version(v, P);
    PlanRequest req;
    req.request_id = check::id(check::field(v, "request_id", P), P + "/request_id");

    // constraints
    {
        const std::string cp = P + "/constraints";
        const json::Value& c = check::object(check::field(v, "constraints", P), cp);
        check::only_keys(c, {"pour_capacity_g", "min_fill_g", "default_pours_per_day"}, cp);
        req.constraints.pour_capacity_g =
            check::integer(check::field(c, "pour_capacity_g", cp), cp + "/pour_capacity_g", 1000, 10000000);
        req.constraints.min_fill_g =
            check::integer(check::field(c, "min_fill_g", cp), cp + "/min_fill_g", 1, kInt64Max);
        req.constraints.default_pours_per_day = static_cast<std::int32_t>(
            check::integer(check::field(c, "default_pours_per_day", cp), cp + "/default_pours_per_day", 1, 10));
        if (req.constraints.min_fill_g > req.constraints.pour_capacity_g) {
            throw EngineError("SCHEMA_VIOLATION", cp + "/min_fill_g: must not exceed pour_capacity_g",
                              cp + "/min_fill_g");
        }
    }

    // parts
    std::map<std::string, int> part_index;
    {
        const json::Array& parts = check::array(check::field(v, "parts", P), P + "/parts");
        for (std::size_t i = 0; i < parts.size(); ++i) {
            const std::string pp = P + "/parts/" + std::to_string(i);
            const json::Value& p = check::object(parts[i], pp);
            check::only_keys(p, {"part_id", "name", "weight_g"}, pp);
            Part part;
            part.part_id = check::id(check::field(p, "part_id", pp), pp + "/part_id");
            if (const json::Value* name = p.find("name")) check::string(*name, pp + "/name");
            part.weight_g = check::integer(check::field(p, "weight_g", pp), pp + "/weight_g", 1, kInt64Max);
            if (!part_index.emplace(part.part_id, static_cast<int>(req.parts.size())).second) {
                throw EngineError("DUPLICATE_ID", "duplicate part_id " + part.part_id, pp + "/part_id");
            }
            if (part.weight_g > req.constraints.pour_capacity_g) {
                throw EngineError("PART_TOO_HEAVY",
                                  "part " + part.part_id + " weighs " + std::to_string(part.weight_g) +
                                      " g, more than pour_capacity_g " +
                                      std::to_string(req.constraints.pour_capacity_g),
                                  pp + "/weight_g");
            }
            req.parts.push_back(part);
        }
    }

    // orders
    {
        const json::Array& orders = check::array(check::field(v, "orders", P), P + "/orders");
        if (orders.size() > 500) {
            throw EngineError("SCHEMA_VIOLATION", P + "/orders: at most 500 orders", P + "/orders");
        }
        std::set<std::string> seen;
        for (std::size_t i = 0; i < orders.size(); ++i) {
            const std::string op = P + "/orders/" + std::to_string(i);
            const json::Value& o = check::object(orders[i], op);
            check::only_keys(o, {"order_id", "part_id", "quantity", "due_date"}, op);
            Order order;
            order.order_id = check::id(check::field(o, "order_id", op), op + "/order_id");
            order.part_id = check::id(check::field(o, "part_id", op), op + "/part_id");
            // 1個の重量 × 数量が int64 を超えないように上限を置く(実用上は届かない)
            order.quantity = check::integer(check::field(o, "quantity", op), op + "/quantity", 1, 1000000000);
            order.due_date = check::date(check::field(o, "due_date", op), op + "/due_date");
            if (!seen.insert(order.order_id).second) {
                throw EngineError("DUPLICATE_ID", "duplicate order_id " + order.order_id, op + "/order_id");
            }
            auto it = part_index.find(order.part_id);
            if (it == part_index.end()) {
                throw EngineError("UNKNOWN_PART", "order " + order.order_id + " refers to unknown part " + order.part_id,
                                  op + "/part_id");
            }
            order.part = it->second;
            order.unit_g = req.parts[static_cast<std::size_t>(it->second)].weight_g;
            req.orders.push_back(order);
        }
    }

    // available_days
    {
        const std::string ap = P + "/available_days";
        const json::Array& days = check::array(check::field(v, "available_days", P), ap);
        for (std::size_t i = 0; i < days.size(); ++i) {
            const std::string dp = ap + "/" + std::to_string(i);
            const json::Value& d = check::object(days[i], dp);
            check::only_keys(d, {"date", "pour_count"}, dp);
            AvailableDay day;
            day.date = check::date(check::field(d, "date", dp), dp + "/date");
            day.pour_count = static_cast<int>(check::integer(check::field(d, "pour_count", dp), dp + "/pour_count", 1, 10));
            if (!req.available_days.empty() && !(req.available_days.back().date < day.date)) {
                throw EngineError("SCHEMA_VIOLATION", dp + "/date: available_days must be strictly ascending",
                                  dp + "/date");
            }
            req.available_days.push_back(day);
        }
    }

    // working_days
    {
        const std::string wp = P + "/working_days";
        const json::Array& days = check::array(check::field(v, "working_days", P), wp);
        for (std::size_t i = 0; i < days.size(); ++i) {
            const std::string& d = check::date(days[i], wp + "/" + std::to_string(i));
            if (!req.working_days.empty() && !(req.working_days.back() < d)) {
                throw EngineError("SCHEMA_VIOLATION",
                                  wp + "/" + std::to_string(i) + ": working_days must be strictly ascending",
                                  wp + "/" + std::to_string(i));
            }
            req.working_days.push_back(d);
        }
        for (std::size_t i = 0; i < req.available_days.size(); ++i) {
            if (!std::binary_search(req.working_days.begin(), req.working_days.end(), req.available_days[i].date)) {
                const std::string dp = P + "/available_days/" + std::to_string(i) + "/date";
                throw EngineError("SCHEMA_VIOLATION", dp + ": every available day must be in working_days", dp);
            }
        }
    }

    // pricing
    {
        const std::string pp = P + "/pricing";
        const json::Value& pr = check::object(check::field(v, "pricing", P), pp);
        check::only_keys(pr, {"unit_price_yen_per_kg", "remelt_loss_rate"}, pp);
        req.pricing.unit_price_yen_per_kg = number_or_null(check::field(pr, "unit_price_yen_per_kg", pp),
                                                           pp + "/unit_price_yen_per_kg", 0.0, 1e12);
        req.pricing.remelt_loss_rate =
            number_or_null(check::field(pr, "remelt_loss_rate", pp), pp + "/remelt_loss_rate", 0.0, 1.0);
    }

    // settings
    {
        const std::string sp = P + "/settings";
        const json::Value& s = check::object(check::field(v, "settings", P), sp);
        check::only_keys(s, {"weights", "random_seed", "max_iterations"}, sp);
        const std::string wp = sp + "/weights";
        const json::Value& w = check::object(check::field(s, "weights", sp), wp);
        check::only_keys(w, {"unfilled", "lateness", "remainder"}, wp);
        // 目的関数が int64 を超えないように重みの上限を置く(既定は 1000000 / 1000 / 1)
        constexpr std::int64_t kMaxWeight = 1000000000;
        req.weights.unfilled = check::integer(check::field(w, "unfilled", wp), wp + "/unfilled", 0, kMaxWeight);
        req.weights.lateness = check::integer(check::field(w, "lateness", wp), wp + "/lateness", 0, kMaxWeight);
        req.weights.remainder = check::integer(check::field(w, "remainder", wp), wp + "/remainder", 0, kMaxWeight);
        req.random_seed = static_cast<std::uint64_t>(
            check::integer(check::field(s, "random_seed", sp), sp + "/random_seed", 0, 4294967295LL));
        req.max_iterations =
            check::integer(check::field(s, "max_iterations", sp), sp + "/max_iterations", 0, kInt64Max);
    }

    // fixed_pours(省略可。v0.3.0)
    if (const json::Value* fp = v.find("fixed_pours")) {
        const std::string fpp = P + "/fixed_pours";
        const json::Array& arr = check::array(*fp, fpp);
        std::vector<std::int64_t> used(req.orders.size(), 0);
        std::set<std::pair<std::string, int>> slots;
        std::set<std::string> lot_ids;
        for (std::size_t i = 0; i < arr.size(); ++i) {
            const std::string pp = fpp + "/" + std::to_string(i);
            const json::Value& f = check::object(arr[i], pp);
            check::only_keys(f, {"date", "pour_index", "lot_id", "items", "refill"}, pp);
            FixedPour pour;
            pour.date = check::date(check::field(f, "date", pp), pp + "/date");
            pour.pour_index = static_cast<int>(check::integer(check::field(f, "pour_index", pp), pp + "/pour_index", 1, 10));
            if (const json::Value* lid = f.find("lot_id")) {
                pour.lot_id = check::id(*lid, pp + "/lot_id");
                if (!lot_ids.insert(pour.lot_id).second) {
                    throw EngineError("INVALID_FIXED_POUR", "two fixed pours use lot_id " + pour.lot_id, pp + "/lot_id");
                }
            }
            auto day = std::find_if(req.available_days.begin(), req.available_days.end(),
                                    [&](const AvailableDay& d) { return d.date == pour.date; });
            if (day == req.available_days.end() || pour.pour_index > day->pour_count) {
                throw EngineError("INVALID_FIXED_POUR",
                                  "fixed pour " + pour.date + " #" + std::to_string(pour.pour_index) +
                                      " is not an available pour slot",
                                  pp);
            }
            if (!slots.insert({pour.date, pour.pour_index}).second) {
                throw EngineError("INVALID_FIXED_POUR",
                                  "two fixed pours use " + pour.date + " #" + std::to_string(pour.pour_index), pp);
            }
            if (const json::Value* rf = f.find("refill")) {
                if (!rf->is_bool()) throw EngineError("SCHEMA_VIOLATION", pp + "/refill: must be a boolean", pp + "/refill");
                pour.refill = rf->as_bool();
            }
            const json::Array& items = check::array(check::field(f, "items", pp), pp + "/items");
            if (items.empty()) throw EngineError("SCHEMA_VIOLATION", pp + "/items: must not be empty", pp + "/items");
            std::int64_t total = 0;
            for (std::size_t j = 0; j < items.size(); ++j) {
                const std::string ip = pp + "/items/" + std::to_string(j);
                const json::Value& it = check::object(items[j], ip);
                check::only_keys(it, {"order_id", "quantity"}, ip);
                const std::string& oid = check::id(check::field(it, "order_id", ip), ip + "/order_id");
                const std::int64_t q = check::integer(check::field(it, "quantity", ip), ip + "/quantity", 1, 1000000000);
                const int o = req.order_index(oid);
                if (o < 0) throw EngineError("UNKNOWN_ORDER", "fixed pour refers to unknown order " + oid, ip + "/order_id");
                auto uo = static_cast<std::size_t>(o);
                used[uo] += q;
                if (used[uo] > req.orders[uo].quantity) {
                    throw EngineError("INVALID_FIXED_POUR",
                                      "fixed pours hold more of order " + oid + " than its quantity " +
                                          std::to_string(req.orders[uo].quantity),
                                      ip + "/quantity");
                }
                auto found = std::find_if(pour.items.begin(), pour.items.end(), [&](const auto& x) { return x.first == o; });
                if (found == pour.items.end()) pour.items.emplace_back(o, q);
                else found->second += q;
                total += q * req.orders[uo].unit_g;
            }
            // refill(確定した部品だけ)は下限に届かなくてよい(残りはエンジンが埋める)。上限は守る
            const bool ok = pour.refill ? total <= req.constraints.pour_capacity_g
                                        : is_lot_total_in_range(total, req.constraints);
            if (!ok) {
                throw EngineError("INVALID_FIXED_POUR",
                                  "fixed pour " + pour.date + " #" + std::to_string(pour.pour_index) + " total " +
                                      std::to_string(total) + " g is outside [" + std::to_string(req.constraints.min_fill_g) +
                                      ", " + std::to_string(req.constraints.pour_capacity_g) + "]",
                                  pp);
            }
            pour.pinned = pour.items;
            req.fixed_pours.push_back(std::move(pour));
        }
    }
    return req;
}

std::vector<Slot> free_slots(const PlanRequest& req) {
    std::vector<Slot> out;
    for (const auto& s : expand_slots(req)) {
        bool fixed = false;
        for (const auto& f : req.fixed_pours) fixed = fixed || (f.date == s.date && f.pour_index == s.pour_index);
        if (!fixed) out.push_back(s);
    }
    return out;
}

std::vector<std::int64_t> unfixed_quantities(const PlanRequest& req) {
    std::vector<std::int64_t> q(req.orders.size());
    for (std::size_t i = 0; i < req.orders.size(); ++i) q[i] = req.orders[i].quantity;
    for (const auto& f : req.fixed_pours)
        for (const auto& [o, n] : f.items) q[static_cast<std::size_t>(o)] -= n;
    return q;
}

std::vector<Slot> expand_slots(const PlanRequest& req) {
    std::vector<Slot> slots;
    for (const auto& d : req.available_days) {
        for (int k = 1; k <= d.pour_count; ++k) slots.push_back(Slot{d.date, k});
    }
    return slots;
}

int late_working_days(const std::vector<std::string>& working_days, const std::string& due_date,
                      const std::string& pour_date) {
    if (!(due_date < pour_date)) return 0;
    auto lo = std::upper_bound(working_days.begin(), working_days.end(), due_date);
    auto hi = std::upper_bound(working_days.begin(), working_days.end(), pour_date);
    return hi > lo ? static_cast<int>(hi - lo) : 0;
}

bool due_order_less(const PlanRequest& req, int a, int b) {
    const auto& oa = req.orders[static_cast<std::size_t>(a)];
    const auto& ob = req.orders[static_cast<std::size_t>(b)];
    if (oa.due_date != ob.due_date) return oa.due_date < ob.due_date;
    return a < b;
}

void normalize_lot(const PlanRequest& req, Lot& lot) {
    std::sort(lot.items.begin(), lot.items.end(),
              [&](const LotItem& x, const LotItem& y) { return due_order_less(req, x.order, y.order); });
    lot.total_g = 0;
    for (const auto& it : lot.items) lot.total_g += it.quantity * req.orders[static_cast<std::size_t>(it.order)].unit_g;
}

std::string lot_id(char prefix, std::size_t n) {
    char buf[32];
    std::snprintf(buf, sizeof buf, "%c%04zu", prefix, n);
    return buf;
}

}  // namespace ppos
