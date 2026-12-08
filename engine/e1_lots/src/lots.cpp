#include "ppos/e1/lots.hpp"

#include <algorithm>
#include <numeric>

namespace ppos::e1 {

std::vector<int> orders_by_due(const PlanRequest& req) {
    std::vector<int> idx(req.orders.size());
    std::iota(idx.begin(), idx.end(), 0);
    std::sort(idx.begin(), idx.end(), [&](int a, int b) { return due_order_less(req, a, b); });
    return idx;
}

std::optional<std::vector<LotItem>> best_fill(const PlanRequest& req, const std::vector<int>& candidates,
                                              const std::vector<std::int64_t>& avail, std::int64_t lo,
                                              std::int64_t hi) {
    if (hi < 0 || lo > hi) return std::nullopt;
    if (lo < 0) lo = 0;

    // 個数を 1, 2, 4, ... のまとまりに分けて 0/1 ナップサックにする
    struct Group {
        int order;
        std::int64_t count;
        std::int64_t weight;
    };
    std::vector<Group> groups;
    for (int o : candidates) {
        std::int64_t q = avail[static_cast<std::size_t>(o)];
        const std::int64_t w = req.orders[static_cast<std::size_t>(o)].unit_g;
        if (q <= 0 || w > hi) continue;
        q = std::min<std::int64_t>(q, hi / w);  // hi を超える分は使えない
        for (std::int64_t c = 1; q > 0; c *= 2) {
            const std::int64_t take = std::min(c, q);
            groups.push_back(Group{o, take, take * w});
            q -= take;
        }
    }

    const std::size_t nbits = static_cast<std::size_t>(hi) + 1;
    const std::size_t nwords = (nbits + 63) / 64;
    std::vector<std::uint64_t> reach(nwords, 0);
    std::vector<std::int32_t> parent(nbits, -1);  // その合計に初めて届いたまとまり
    reach[0] = 1;
    const std::uint64_t last_mask =
        (nbits % 64 == 0) ? ~std::uint64_t{0} : ((std::uint64_t{1} << (nbits % 64)) - 1);

    for (std::size_t g = 0; g < groups.size(); ++g) {
        const std::size_t gw = static_cast<std::size_t>(groups[g].weight);
        const std::size_t ws = gw / 64;
        const unsigned bs = static_cast<unsigned>(gw % 64);
        if (ws >= nwords) continue;
        // 上の語から下へ。読む語(i - ws, i - ws - 1)はまだ書き換えていない
        for (std::size_t i = nwords; i-- > ws;) {
            std::uint64_t src = reach[i - ws] << bs;
            if (bs != 0 && i - ws >= 1) src |= reach[i - ws - 1] >> (64 - bs);
            if (i == nwords - 1) src &= last_mask;
            std::uint64_t fresh = src & ~reach[i];
            if (fresh == 0) continue;
            reach[i] |= fresh;
            while (fresh != 0) {
                unsigned b = 0;
                std::uint64_t t = fresh;
                while ((t & 1u) == 0) {
                    t >>= 1;
                    ++b;
                }
                parent[i * 64 + b] = static_cast<std::int32_t>(g);
                fresh &= fresh - 1;
            }
        }
    }

    // [lo, hi] で届く最大の合計
    std::int64_t best = -1;
    for (std::int64_t s = hi; s >= lo; --s) {
        const std::size_t us = static_cast<std::size_t>(s);
        const std::uint64_t word = reach[us / 64];
        if (word == 0) {
            // 語の先頭まで飛ばす
            s = static_cast<std::int64_t>((us / 64) * 64);
            continue;
        }
        if ((word >> (us % 64)) & 1u) {
            best = s;
            break;
        }
    }
    if (best < 0) return std::nullopt;

    std::vector<LotItem> items;
    std::int64_t s = best;
    while (s > 0) {
        const Group& g = groups[static_cast<std::size_t>(parent[static_cast<std::size_t>(s)])];
        auto it = std::find_if(items.begin(), items.end(), [&](const LotItem& x) { return x.order == g.order; });
        if (it == items.end()) items.push_back(LotItem{g.order, g.count});
        else it->quantity += g.count;
        s -= g.weight;
    }
    return items;
}

namespace {

std::int64_t pool_weight(const PlanRequest& req, const std::vector<std::int64_t>& pool) {
    std::int64_t g = 0;
    for (std::size_t o = 0; o < pool.size(); ++o) g += pool[o] * req.orders[o].unit_g;
    return g;
}

void add_item(Lot& lot, int order, std::int64_t qty, std::int64_t unit_g) {
    auto it = std::find_if(lot.items.begin(), lot.items.end(), [&](const LotItem& x) { return x.order == order; });
    if (it == lot.items.end()) lot.items.push_back(LotItem{order, qty});
    else it->quantity += qty;
    lot.total_g += qty * unit_g;
}

// 本番の組み合わせ: 納期順に先頭から入るだけ入れ、残りの隙間を部分和で埋めて余りを最小にする。
std::vector<Lot> build_lots(const PlanRequest& req, std::vector<std::int64_t>& pool) {
    const auto& c = req.constraints;
    const std::vector<int> due = orders_by_due(req);
    std::vector<Lot> lots;

    while (pool_weight(req, pool) >= c.min_fill_g) {
        Lot lot;
        std::vector<std::int64_t> avail = pool;
        for (int o : due) {
            auto uo = static_cast<std::size_t>(o);
            if (avail[uo] == 0) continue;
            const std::int64_t w = req.orders[uo].unit_g;
            const std::int64_t k = std::min(avail[uo], (c.pour_capacity_g - lot.total_g) / w);
            if (k > 0) {
                add_item(lot, o, k, w);
                avail[uo] -= k;
            }
            if (avail[uo] > 0) break;  // 先頭の受注が入りきらなくなったところで止める
        }
        std::vector<int> rest;
        for (int o : due) {
            if (avail[static_cast<std::size_t>(o)] > 0) rest.push_back(o);
        }
        auto fill = best_fill(req, rest, avail, c.min_fill_g - lot.total_g, c.pour_capacity_g - lot.total_g);
        if (fill) {
            for (const auto& it : *fill) add_item(lot, it.order, it.quantity, req.orders[static_cast<std::size_t>(it.order)].unit_g);
        } else {
            // 先頭から詰めた形では範囲に入らない(大きい部品など)。残り全部から組み合わせを探し直す
            std::vector<int> all;
            for (int o : due) {
                if (pool[static_cast<std::size_t>(o)] > 0) all.push_back(o);
            }
            auto full = best_fill(req, all, pool, c.min_fill_g, c.pour_capacity_g);
            if (!full) break;  // もう1回分の組み合わせは作れない(残りは未充足)
            lot = Lot{};
            for (const auto& it : *full) add_item(lot, it.order, it.quantity, req.orders[static_cast<std::size_t>(it.order)].unit_g);
        }
        for (const auto& it : lot.items) pool[static_cast<std::size_t>(it.order)] -= it.quantity;
        normalize_lot(req, lot);
        lots.push_back(std::move(lot));
    }

    // 推奨する湯入れ順: 最も早い納期の昇順(同じなら作った順)
    std::vector<std::size_t> idx(lots.size());
    std::iota(idx.begin(), idx.end(), std::size_t{0});
    std::stable_sort(idx.begin(), idx.end(), [&](std::size_t a, std::size_t b) {
        return due_order_less(req, lots[a].items.front().order, lots[b].items.front().order);
    });
    std::vector<Lot> sorted;
    sorted.reserve(lots.size());
    for (std::size_t i : idx) sorted.push_back(std::move(lots[i]));
    return sorted;
}

// 比較基準: 納期順に先頭から詰めるだけ(次の部品が入らなくなったら閉じる)。
// 閉じるときに下限に届いていなければ、後ろの受注から入るものを先頭から足す。
// それでも届かなければ、そのロットの部品は未充足にする(詰め直さない)。
std::vector<Lot> build_baseline_lots(const PlanRequest& req, std::vector<std::int64_t>& pool) {
    const auto& c = req.constraints;
    const std::vector<int> due = orders_by_due(req);
    std::vector<Lot> lots;
    std::vector<std::int64_t> left(pool.size(), 0);  // 未充足にした数
    Lot lot;

    auto close = [&](std::size_t pos) {
        if (lot.total_g < c.min_fill_g) {
            for (std::size_t j = pos + 1; j < due.size(); ++j) {
                auto uo = static_cast<std::size_t>(due[j]);
                const std::int64_t w = req.orders[uo].unit_g;
                const std::int64_t k = std::min(pool[uo], (c.pour_capacity_g - lot.total_g) / w);
                if (k > 0) {
                    add_item(lot, due[j], k, w);
                    pool[uo] -= k;
                }
            }
        }
        if (lot.total_g >= c.min_fill_g) {
            normalize_lot(req, lot);
            lots.push_back(std::move(lot));
        } else {
            for (const auto& it : lot.items) left[static_cast<std::size_t>(it.order)] += it.quantity;
        }
        lot = Lot{};
    };

    for (std::size_t pos = 0; pos < due.size(); ++pos) {
        const int o = due[pos];
        auto uo = static_cast<std::size_t>(o);
        const std::int64_t w = req.orders[uo].unit_g;
        while (pool[uo] > 0) {
            const std::int64_t k = std::min(pool[uo], (c.pour_capacity_g - lot.total_g) / w);
            if (k > 0) {
                add_item(lot, o, k, w);
                pool[uo] -= k;
            } else {
                close(pos);  // lot は空でない(1個の重量は上限以下なので空のロットには必ず入る)
            }
        }
    }
    if (!lot.items.empty()) close(due.size());
    for (std::size_t i = 0; i < pool.size(); ++i) pool[i] += left[i];
    return lots;
}

}  // namespace

void fill_refill_pours(PlanRequest& req) {
    std::vector<std::size_t> idx;
    for (std::size_t i = 0; i < req.fixed_pours.size(); ++i) {
        if (req.fixed_pours[i].refill) idx.push_back(i);
    }
    std::sort(idx.begin(), idx.end(), [&](std::size_t a, std::size_t b) {
        const FixedPour& x = req.fixed_pours[a];
        const FixedPour& y = req.fixed_pours[b];
        if (x.date != y.date) return x.date < y.date;
        return x.pour_index < y.pour_index;
    });
    const auto& c = req.constraints;
    const std::vector<int> by_due = orders_by_due(req);
    for (std::size_t i : idx) {
        std::vector<std::int64_t> avail = unfixed_quantities(req);
        FixedPour& f = req.fixed_pours[i];
        std::int64_t pinned_g = 0;
        std::vector<int> cand;
        for (const auto& [o, q] : f.pinned) pinned_g += q * req.orders[static_cast<std::size_t>(o)].unit_g;
        if (pinned_g >= c.min_fill_g) continue;  // もう範囲に入っている
        for (int o : by_due) {
            const bool pinned = std::any_of(f.pinned.begin(), f.pinned.end(), [&](const auto& x) { return x.first == o; });
            if (!pinned && avail[static_cast<std::size_t>(o)] > 0) cand.push_back(o);
        }
        auto fill = best_fill(req, cand, avail, c.min_fill_g - pinned_g, c.pour_capacity_g - pinned_g);
        if (!fill) continue;
        for (const auto& it : *fill) f.items.emplace_back(it.order, it.quantity);
    }
}

LotSet build_lot_set(const PlanRequest& req) {
    LotSet set;
    // 固定の湯入れ(fixed_pours)に入っている分は詰めない
    const std::vector<std::int64_t> qty = unfixed_quantities(req);

    set.unassigned = qty;
    set.lots = build_lots(req, set.unassigned);
    set.baseline_unassigned = qty;
    set.baseline_lots = build_baseline_lots(req, set.baseline_unassigned);
    return set;
}

json::Value lot_json(const PlanRequest& req, const Lot& lot, const std::string& id) {
    json::Array items;
    std::string earliest;
    for (const auto& it : lot.items) {
        const Order& o = req.orders[static_cast<std::size_t>(it.order)];
        json::Value item;
        item.set("order_id", o.order_id);
        item.set("part_id", o.part_id);
        item.set("quantity", it.quantity);
        item.set("weight_g", it.quantity * o.unit_g);
        items.push_back(std::move(item));
        if (earliest.empty() || o.due_date < earliest) earliest = o.due_date;
    }
    json::Value v;
    v.set("lot_id", id);
    v.set("items", std::move(items));
    v.set("total_g", lot.total_g);
    v.set("remainder_g", std::max<std::int64_t>(0, req.constraints.pour_capacity_g - lot.total_g));
    v.set("earliest_due_date", earliest);
    return v;
}

json::Value unassigned_json(const PlanRequest& req, const std::vector<std::int64_t>& qty, const char* reason) {
    std::vector<std::size_t> idx;
    for (std::size_t i = 0; i < qty.size(); ++i) {
        if (qty[i] > 0) idx.push_back(i);
    }
    std::sort(idx.begin(), idx.end(),
              [&](std::size_t a, std::size_t b) { return req.orders[a].order_id < req.orders[b].order_id; });
    json::Array arr;
    for (std::size_t i : idx) {
        const Order& o = req.orders[i];
        json::Value u;
        u.set("order_id", o.order_id);
        u.set("part_id", o.part_id);
        u.set("quantity", qty[i]);
        u.set("weight_g", qty[i] * o.unit_g);
        u.set("reason", reason);
        arr.push_back(std::move(u));
    }
    return json::Value(std::move(arr));
}

json::Value lot_set_json(const PlanRequest& req, const LotSet& set) {
    json::Value v;
    v.set("contract_version", kContractVersion);
    v.set("request_id", req.request_id);
    v.set("status", "ok");
    json::Array lots;
    for (std::size_t i = 0; i < set.lots.size(); ++i) lots.push_back(lot_json(req, set.lots[i], lot_id('L', i + 1)));
    v.set("lots", std::move(lots));
    v.set("unassigned", unassigned_json(req, set.unassigned, "CANNOT_FILL"));
    json::Value base;
    json::Array blots;
    for (std::size_t i = 0; i < set.baseline_lots.size(); ++i) {
        blots.push_back(lot_json(req, set.baseline_lots[i], lot_id('B', i + 1)));
    }
    base.set("lots", std::move(blots));
    base.set("unassigned", unassigned_json(req, set.baseline_unassigned, "CANNOT_FILL"));
    v.set("baseline", std::move(base));
    return v;
}

}  // namespace ppos::e1
