// 割り付けと改善(局所探索)。plan と schedule コマンド。
//
// 方針
// - 状態: 枠ごとのロット(空でもよい)と、どこにも入っていない部品(プール)。
// - 近傍: 枠の入れ替え、2つのロット間の部品の移動と交換、プールとの交換、ロットの詰め直し、空き枠への新しいロット。
//   どの近傍も、空でないロットは必ず min_fill_g〜pour_capacity_g に収める(不変条件 1)。数量は動かすだけ(不変条件 2)。
// - 受け入れ: Late Acceptance Hill Climbing(整数の比較だけ。浮動小数点や exp を使わないので PC で結果が変わらない)。
// - 停止: settings.max_iterations 回、または最良が一定回数よくならなかったとき(時間では止めない。不変条件 4)。
// - 乱数: 自前の splitmix64(標準ライブラリの分布は実装で違うので使わない)。
#include <algorithm>
#include <chrono>

#include "ppos/e2/schedule.hpp"

namespace ppos::e2 {

namespace {

class Rng {
public:
    explicit Rng(std::uint64_t seed) : s_(seed ^ 0x9E3779B97F4A7C15ULL) {}
    std::uint64_t next() {
        std::uint64_t z = (s_ += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }
    // [0, n) の一様乱数(棄却法)
    std::uint64_t below(std::uint64_t n) {
        const std::uint64_t limit = ~std::uint64_t{0} - (~std::uint64_t{0} % n);
        std::uint64_t x;
        do {
            x = next();
        } while (x >= limit);
        return x % n;
    }
    std::int64_t range(std::int64_t lo, std::int64_t hi) {  // [lo, hi]
        return lo + static_cast<std::int64_t>(below(static_cast<std::uint64_t>(hi - lo + 1)));
    }

private:
    std::uint64_t s_;
};

constexpr int kPool = -1;  // 変更先がプール

struct Change {
    int slot;  // 枠の添字、または kPool
    int order;
    std::int64_t dq;  // 個数の増減
};

class Search {
public:
    Search(const PlanRequest& req, const std::vector<Slot>& slots)
        : req_(req), c_(req.constraints), slots_(slots), n_orders_(req.orders.size()), rng_(req.random_seed) {
        late_cost_.resize(n_orders_ * slots_.size());
        for (std::size_t o = 0; o < n_orders_; ++o) {
            const Order& ord = req.orders[o];
            for (std::size_t s = 0; s < slots_.size(); ++s) {
                late_cost_[o * slots_.size() + s] =
                    static_cast<std::int64_t>(late_working_days(req.working_days, ord.due_date, slots_[s].date)) *
                    ord.unit_g * req.weights.lateness;
            }
        }
        due_order_ = e1::orders_by_due(req);
    }

    // 初期の状態: ロットを並びのまま枠に置き、入らない分はプールへ
    void load(const std::vector<Lot>& lots, const std::vector<std::int64_t>& unassigned) {
        lot_.assign(slots_.size(), Lot{});
        pool_ = unassigned;
        for (std::size_t i = 0; i < lots.size(); ++i) {
            if (i < slots_.size()) {
                lot_[i] = lots[i];
            } else {
                for (const auto& it : lots[i].items) pool_[static_cast<std::size_t>(it.order)] += it.quantity;
            }
        }
        cost_ = full_cost();
        pool_g_blocked_ = false;
        refresh_indexes();
    }

    std::int64_t cost() const { return cost_; }

    std::int64_t full_cost() const {
        std::int64_t total = 0;
        for (std::size_t s = 0; s < lot_.size(); ++s) {
            total += remainder_cost(lot_[s].total_g);
            for (const auto& it : lot_[s].items) total += late(it.order, static_cast<int>(s)) * it.quantity;
        }
        for (std::size_t o = 0; o < n_orders_; ++o) {
            total += req_.weights.unfilled * pool_[o] * req_.orders[o].unit_g;
        }
        return total;
    }

    // 改善を回す。戻り値は実行した反復回数。
    std::int64_t run(std::int64_t max_iterations, std::int64_t stall_limit, bool& converged) {
        constexpr std::size_t kHistory = 200;
        std::vector<std::int64_t> history(kHistory, cost_);
        best_cost_ = cost_;
        save_best();
        std::int64_t last_improve = 0;
        std::int64_t it = 0;
        converged = false;
        for (; it < max_iterations; ++it) {
            if (best_cost_ == 0 || it - last_improve >= stall_limit || !any_move_possible()) {
                converged = true;
                break;
            }
            std::int64_t delta = 0;
            if (!propose(delta)) continue;
            const std::size_t v = static_cast<std::size_t>(it % static_cast<std::int64_t>(kHistory));
            const std::int64_t candidate = cost_ + delta;
            if (candidate <= cost_ || candidate <= history[v]) {
                commit();
                cost_ = candidate;
                if (cost_ < best_cost_) {
                    best_cost_ = cost_;
                    save_best();
                    last_improve = it + 1;
                }
            }
            history[v] = cost_;
        }
        return it;
    }

    // 最良の状態を結果にする
    void result(ScheduleResult& r) const {
        r.placements.clear();
        bool free_slot = false;
        for (std::size_t s = 0; s < best_lot_.size(); ++s) {
            if (best_lot_[s].items.empty()) {
                free_slot = true;
                continue;
            }
            Lot lot = best_lot_[s];
            normalize_lot(req_, lot);
            r.placements.push_back(Placement{slots_[s].date, slots_[s].pour_index, "", std::move(lot), false, false, {}});
        }
        add_fixed_and_number(req_, r.placements, 'L');
        r.unassigned = best_pool_;
        std::int64_t pool_g = 0;
        for (std::size_t o = 0; o < n_orders_; ++o) pool_g += best_pool_[o] * req_.orders[o].unit_g;
        r.reason = (free_slot || pool_g < c_.min_fill_g) ? "CANNOT_FILL" : "NO_AVAILABLE_DAY";
    }

private:
    const PlanRequest& req_;
    const PourConstraints& c_;
    const std::vector<Slot>& slots_;
    std::size_t n_orders_;
    Rng rng_;
    std::vector<std::int64_t> late_cost_;  // [order][slot] 1個あたりの遅れの費用
    std::vector<int> due_order_;

    std::vector<Lot> lot_;
    std::vector<std::int64_t> pool_;
    std::int64_t cost_ = 0;
    std::vector<int> nonempty_;     // 空でない枠
    std::vector<int> empty_;        // 空の枠
    std::vector<int> pool_orders_;  // プールに残りがある受注
    std::int64_t pool_g_ = 0;
    bool pool_g_blocked_ = false;  // プールから新しいロットが作れないと分かっている

    std::vector<Lot> best_lot_;
    std::vector<std::int64_t> best_pool_;
    std::int64_t best_cost_ = 0;

    // 提案中の手
    bool pending_swap_ = false;
    int swap_a_ = 0, swap_b_ = 0;
    std::vector<Change> pending_;

    std::int64_t late(int order, int slot) const {
        return late_cost_[static_cast<std::size_t>(order) * slots_.size() + static_cast<std::size_t>(slot)];
    }
    std::int64_t unit(int order) const { return req_.orders[static_cast<std::size_t>(order)].unit_g; }
    std::int64_t remainder_cost(std::int64_t total) const {
        return total == 0 ? 0 : req_.weights.remainder * (c_.pour_capacity_g - total);
    }
    static std::int64_t qty_in(const Lot& lot, int order) {
        for (const auto& it : lot.items) {
            if (it.order == order) return it.quantity;
        }
        return 0;
    }

    void save_best() {
        best_lot_ = lot_;
        best_pool_ = pool_;
    }

    void refresh_indexes() {
        nonempty_.clear();
        empty_.clear();
        for (std::size_t s = 0; s < lot_.size(); ++s) {
            (lot_[s].items.empty() ? empty_ : nonempty_).push_back(static_cast<int>(s));
        }
        pool_orders_.clear();
        pool_g_ = 0;
        for (std::size_t o = 0; o < n_orders_; ++o) {
            if (pool_[o] > 0) {
                pool_orders_.push_back(static_cast<int>(o));
                pool_g_ += pool_[o] * req_.orders[o].unit_g;
            }
        }
    }

    bool any_move_possible() const {
        // 2つ以上の枠があってロットが1つでもあるか、ロットとプールの両方があるか、空き枠に新しいロットが作れるか
        if (!nonempty_.empty() && slots_.size() >= 2) return true;
        if (!nonempty_.empty() && !pool_orders_.empty()) return true;
        return !empty_.empty() && pool_g_ >= c_.min_fill_g && !pool_g_blocked_;
    }

    // ---- 手の評価 ----

    // pending_ の変更を評価する。ロットの範囲を外れる、または数量が負になるなら false。
    bool evaluate_changes(std::int64_t& delta) const {
        delta = 0;
        // 影響する枠ごとに合計を出し直す
        std::vector<std::pair<int, std::int64_t>> totals;  // slot → 新しい合計
        for (const auto& ch : pending_) {
            const std::int64_t g = ch.dq * unit(ch.order);
            if (ch.slot == kPool) {
                if (pool_[static_cast<std::size_t>(ch.order)] + ch.dq < 0) return false;
                delta += req_.weights.unfilled * g;
                continue;
            }
            const Lot& lot = lot_[static_cast<std::size_t>(ch.slot)];
            if (qty_in(lot, ch.order) + ch.dq < 0) return false;
            delta += late(ch.order, ch.slot) * ch.dq;
            auto t = std::find_if(totals.begin(), totals.end(), [&](const auto& x) { return x.first == ch.slot; });
            if (t == totals.end()) totals.emplace_back(ch.slot, lot.total_g + g);
            else t->second += g;
        }
        for (const auto& [slot, total] : totals) {
            if (total != 0 && !is_lot_total_in_range(total, c_)) return false;
            delta += remainder_cost(total) - remainder_cost(lot_[static_cast<std::size_t>(slot)].total_g);
        }
        return true;
    }

    void commit() {
        if (pending_swap_) {
            std::swap(lot_[static_cast<std::size_t>(swap_a_)], lot_[static_cast<std::size_t>(swap_b_)]);
            if (lot_[static_cast<std::size_t>(swap_a_)].items.empty() != lot_[static_cast<std::size_t>(swap_b_)].items.empty()) {
                refresh_indexes();
            }
            return;
        }
        bool reindex = false;
        for (const auto& ch : pending_) {
            if (ch.slot == kPool) {
                pool_g_blocked_ = false;  // プールが変わったら、新しいロットをまた試す
                auto& q = pool_[static_cast<std::size_t>(ch.order)];
                if ((q == 0) != (q + ch.dq == 0)) reindex = true;
                q += ch.dq;
                pool_g_ += ch.dq * unit(ch.order);
                continue;
            }
            Lot& lot = lot_[static_cast<std::size_t>(ch.slot)];
            const bool was_empty = lot.items.empty();
            auto it = std::find_if(lot.items.begin(), lot.items.end(), [&](const LotItem& x) { return x.order == ch.order; });
            if (it == lot.items.end()) {
                lot.items.push_back(LotItem{ch.order, ch.dq});
            } else {
                it->quantity += ch.dq;
                if (it->quantity == 0) lot.items.erase(it);
            }
            lot.total_g += ch.dq * unit(ch.order);
            if (was_empty != lot.items.empty()) reindex = true;
        }
        if (reindex) refresh_indexes();
    }

    int pick(const std::vector<int>& v) { return v[static_cast<std::size_t>(rng_.below(v.size()))]; }

    // 近い枠を優先して選ぶ(遅れの調整は近くの入れ替えで効く)
    int pick_other_slot(int a, bool nonempty_only) {
        if (rng_.below(2) == 0) {
            const int span = 6;
            const int lo = std::max(0, a - span);
            const int hi = std::min(static_cast<int>(slots_.size()) - 1, a + span);
            const int b = static_cast<int>(rng_.range(lo, hi));
            if (b != a && (!nonempty_only || !lot_[static_cast<std::size_t>(b)].items.empty())) return b;
        }
        const std::vector<int>& from = nonempty_only ? nonempty_ : all_slots();
        if (from.size() < 2 && nonempty_only) return -1;
        const int b = pick(from);
        return b == a ? -1 : b;
    }

    const std::vector<int>& all_slots() {
        if (all_.size() != slots_.size()) {
            all_.resize(slots_.size());
            for (std::size_t i = 0; i < slots_.size(); ++i) all_[i] = static_cast<int>(i);
        }
        return all_;
    }
    std::vector<int> all_;

    bool propose(std::int64_t& delta) {
        pending_swap_ = false;
        pending_.clear();
        if (nonempty_.empty()) return propose_new_lot(delta);
        const std::uint64_t r = rng_.below(100);
        if (r < 25) return propose_swap(delta);
        if (r < 55) return propose_exchange(delta, false);
        if (r < 70) return propose_transfer(delta, false);
        if (r < 90) {
            if (pool_orders_.empty()) return propose_exchange(delta, false);
            return rng_.below(2) == 0 ? propose_exchange(delta, true) : propose_transfer(delta, true);
        }
        if (r < 95) return propose_refill(delta);
        return propose_new_lot(delta);
    }

    // 2つの枠のロットを入れ替える(片方が空なら移動)
    bool propose_swap(std::int64_t& delta) {
        if (slots_.size() < 2) return false;
        const int a = pick(nonempty_);
        const int b = pick_other_slot(a, false);
        if (b < 0) return false;
        delta = 0;
        for (const auto& it : lot_[static_cast<std::size_t>(a)].items) delta += (late(it.order, b) - late(it.order, a)) * it.quantity;
        for (const auto& it : lot_[static_cast<std::size_t>(b)].items) delta += (late(it.order, a) - late(it.order, b)) * it.quantity;
        pending_swap_ = true;
        swap_a_ = a;
        swap_b_ = b;
        return true;
    }

    // ロット a の部品を、ロット b(with_pool ならプール)の別の部品と交換する
    bool propose_exchange(std::int64_t& delta, bool with_pool) {
        const int a = pick(nonempty_);
        const Lot& la = lot_[static_cast<std::size_t>(a)];
        const LotItem ia = la.items[static_cast<std::size_t>(rng_.below(la.items.size()))];
        int b = kPool;
        LotItem ib;
        if (with_pool) {
            const int o = pick(pool_orders_);
            ib = LotItem{o, pool_[static_cast<std::size_t>(o)]};
        } else {
            b = pick_other_slot(a, true);
            if (b < 0) return false;
            const Lot& lb = lot_[static_cast<std::size_t>(b)];
            ib = lb.items[static_cast<std::size_t>(rng_.below(lb.items.size()))];
        }
        if (ia.order == ib.order) return false;
        const std::int64_t wa = unit(ia.order), wb = unit(ib.order);
        const std::int64_t ka = rng_.range(1, ia.quantity);
        // a の新しい合計 = A − ka·wa + kb·wb を [min, cap] に
        const std::int64_t base_a = la.total_g - ka * wa;
        std::int64_t lo = ceil_div(c_.min_fill_g - base_a, wb);
        std::int64_t hi = floor_div(c_.pour_capacity_g - base_a, wb);
        if (b != kPool) {
            // b の新しい合計 = B + ka·wa − kb·wb を [min, cap] に
            const std::int64_t base_b = lot_[static_cast<std::size_t>(b)].total_g + ka * wa;
            lo = std::max(lo, ceil_div(base_b - c_.pour_capacity_g, wb));
            hi = std::min(hi, floor_div(base_b - c_.min_fill_g, wb));
        }
        lo = std::max<std::int64_t>(lo, 1);
        hi = std::min(hi, ib.quantity);
        if (lo > hi) return false;
        // プールとの交換は、ロットを一番重くする個数を選ぶ(未充足を減らす)
        const std::int64_t kb = with_pool ? hi : rng_.range(lo, hi);
        pending_ = {{a, ia.order, -ka}, {b, ia.order, ka}, {b, ib.order, -kb}, {a, ib.order, kb}};
        return evaluate_changes(delta);
    }

    // ロット a の部品をロット b へ(with_pool ならプールからロット a へ)動かす
    bool propose_transfer(std::int64_t& delta, bool with_pool) {
        if (with_pool) {
            const int a = pick(nonempty_);
            const int o = pick(pool_orders_);
            const std::int64_t room = (c_.pour_capacity_g - lot_[static_cast<std::size_t>(a)].total_g) / unit(o);
            const std::int64_t k = std::min(room, pool_[static_cast<std::size_t>(o)]);
            if (k <= 0) return false;
            pending_ = {{kPool, o, -k}, {a, o, k}};
            return evaluate_changes(delta);
        }
        const int a = pick(nonempty_);
        const int b = pick_other_slot(a, true);
        if (b < 0) return false;
        const Lot& la = lot_[static_cast<std::size_t>(a)];
        const LotItem ia = la.items[static_cast<std::size_t>(rng_.below(la.items.size()))];
        const std::int64_t w = unit(ia.order);
        std::int64_t hi = std::min(ia.quantity, (c_.pour_capacity_g - lot_[static_cast<std::size_t>(b)].total_g) / w);
        if (hi <= 0) return false;
        const std::int64_t k = rng_.range(1, hi);
        pending_ = {{a, ia.order, -k}, {b, ia.order, k}};
        return evaluate_changes(delta);
    }

    // ロット a をプールの部品と合わせて詰め直す(余りが最小になる組み合わせ)
    bool propose_refill(std::int64_t& delta) {
        if (pool_orders_.empty()) return false;
        const int a = pick(nonempty_);
        const Lot& la = lot_[static_cast<std::size_t>(a)];
        std::vector<std::int64_t> avail(n_orders_, 0);
        for (int o : pool_orders_) avail[static_cast<std::size_t>(o)] = pool_[static_cast<std::size_t>(o)];
        for (const auto& it : la.items) avail[static_cast<std::size_t>(it.order)] += it.quantity;
        std::vector<int> cand;
        for (int o : due_order_) {
            if (avail[static_cast<std::size_t>(o)] > 0) cand.push_back(o);
        }
        auto fill = e1::best_fill(req_, cand, avail, la.total_g + 1, c_.pour_capacity_g);
        if (!fill) return false;
        for (int o : cand) {
            std::int64_t now = qty_in(la, o), next = 0;
            for (const auto& it : *fill) {
                if (it.order == o) next = it.quantity;
            }
            if (next != now) {
                pending_.push_back({a, o, next - now});
                pending_.push_back({kPool, o, now - next});
            }
        }
        if (pending_.empty()) return false;
        return evaluate_changes(delta);
    }

    // 空き枠にプールから新しいロットを作る
    bool propose_new_lot(std::int64_t& delta) {
        if (empty_.empty() || pool_g_ < c_.min_fill_g || pool_g_blocked_) return false;
        // 遅れが最も小さいのは最も早い空き枠
        const int e = empty_.front();
        std::vector<std::int64_t> avail(n_orders_, 0);
        std::vector<int> cand;
        for (int o : due_order_) {
            if (pool_[static_cast<std::size_t>(o)] > 0) {
                avail[static_cast<std::size_t>(o)] = pool_[static_cast<std::size_t>(o)];
                cand.push_back(o);
            }
        }
        auto fill = e1::best_fill(req_, cand, avail, c_.min_fill_g, c_.pour_capacity_g);
        if (!fill) {
            // もう作れない: 同じ状態で何度も試さないように、プールの重さを下限未満とみなす
            pool_g_blocked_ = true;
            return false;
        }
        for (const auto& it : *fill) {
            pending_.push_back({e, it.order, it.quantity});
            pending_.push_back({kPool, it.order, -it.quantity});
        }
        return evaluate_changes(delta);
    }
    static std::int64_t floor_div(std::int64_t a, std::int64_t b) {  // b > 0
        return a >= 0 ? a / b : -((-a + b - 1) / b);
    }
    static std::int64_t ceil_div(std::int64_t a, std::int64_t b) { return -floor_div(-a, b); }
};

}  // namespace

ScheduleResult schedule_and_improve(const PlanRequest& req, const e1::LotSet& set) {
    // 固定の湯入れ(fixed_pours)の枠は使わない。固定分は結果に足す
    const std::vector<Slot> slots = free_slots(req);
    Search search(req, slots);

    // 出発点: E1 のロットを並びのまま置いたものと、比較基準のうちよい方(比較基準より悪い計画を返さないため)
    search.load(set.baseline_lots, set.baseline_unassigned);
    const std::int64_t baseline_cost = search.cost();
    search.load(set.lots, set.unassigned);
    if (baseline_cost < search.cost()) search.load(set.baseline_lots, set.baseline_unassigned);

    // 改善が止まったとみなす回数(最良が更新されない反復の数)。入力だけで決まる(PC の速さによらない)
    const std::int64_t stall = std::max<std::int64_t>(200000, req.max_iterations / 4);
    bool converged = false;
    ScheduleResult r;
    r.iterations = search.run(req.max_iterations, stall, converged);
    r.stopped_by = converged ? "converged" : "max_iterations";
    search.result(r);
    return r;
}

namespace {

// LotSet(lots.schema.json)を読む。ロットは範囲内で、数量は保存されていること。
e1::LotSet parse_lot_set(const PlanRequest& req, const json::Value& v, const std::string& P) {
    check::object(v, P);
    check::only_keys(v, {"contract_version", "request_id", "status", "lots", "unassigned", "baseline"}, P);
    check_contract_version(v, P);
    check::id(check::field(v, "request_id", P), P + "/request_id");
    if (check::string(check::field(v, "status", P), P + "/status") != "ok") {
        throw EngineError("SCHEMA_VIOLATION", P + "/status: must be \"ok\"", P + "/status");
    }

    auto read_lots = [&](const json::Value& arr, const std::string& ap, std::vector<std::int64_t>& placed) {
        std::vector<Lot> lots;
        const json::Array& a = check::array(arr, ap);
        for (std::size_t i = 0; i < a.size(); ++i) {
            const std::string lp = ap + "/" + std::to_string(i);
            const json::Value& l = check::object(a[i], lp);
            check::only_keys(l, {"lot_id", "items", "total_g", "remainder_g", "earliest_due_date"}, lp);
            check::id(check::field(l, "lot_id", lp), lp + "/lot_id");
            Lot lot;
            const json::Array& items = check::array(check::field(l, "items", lp), lp + "/items");
            for (std::size_t j = 0; j < items.size(); ++j) {
                const std::string ip = lp + "/items/" + std::to_string(j);
                const json::Value& it = check::object(items[j], ip);
                check::only_keys(it, {"order_id", "part_id", "quantity", "weight_g"}, ip);
                const std::string& oid = check::id(check::field(it, "order_id", ip), ip + "/order_id");
                const int o = req.order_index(oid);
                if (o < 0) throw EngineError("UNKNOWN_ORDER", "lot refers to unknown order " + oid, ip + "/order_id");
                const std::int64_t q = check::integer(check::field(it, "quantity", ip), ip + "/quantity", 1, 1000000000);
                auto found = std::find_if(lot.items.begin(), lot.items.end(), [&](const LotItem& x) { return x.order == o; });
                if (found == lot.items.end()) lot.items.push_back(LotItem{o, q});
                else found->quantity += q;
                placed[static_cast<std::size_t>(o)] += q;
            }
            normalize_lot(req, lot);
            if (lot.items.empty() || !is_lot_total_in_range(lot.total_g, req.constraints)) {
                throw EngineError("SCHEMA_VIOLATION", lp + ": lot total is outside [min_fill_g, pour_capacity_g]", lp);
            }
            lots.push_back(std::move(lot));
        }
        return lots;
    };
    auto read_unassigned = [&](const json::Value& arr, const std::string& ap, std::vector<std::int64_t>& placed) {
        std::vector<std::int64_t> qty(req.orders.size(), 0);
        const json::Array& a = check::array(arr, ap);
        for (std::size_t i = 0; i < a.size(); ++i) {
            const std::string up = ap + "/" + std::to_string(i);
            const json::Value& u = check::object(a[i], up);
            check::only_keys(u, {"order_id", "part_id", "quantity", "weight_g", "reason"}, up);
            const std::string& oid = check::id(check::field(u, "order_id", up), up + "/order_id");
            const int o = req.order_index(oid);
            if (o < 0) throw EngineError("UNKNOWN_ORDER", "unassigned refers to unknown order " + oid, up + "/order_id");
            const std::int64_t q = check::integer(check::field(u, "quantity", up), up + "/quantity", 1, 1000000000);
            qty[static_cast<std::size_t>(o)] += q;
            placed[static_cast<std::size_t>(o)] += q;
        }
        return qty;
    };
    auto check_conservation = [&](const std::vector<std::int64_t>& placed, const std::string& where) {
        for (std::size_t i = 0; i < req.orders.size(); ++i) {
            if (placed[i] != req.orders[i].quantity) {
                throw EngineError("SCHEMA_VIOLATION",
                                  where + ": order " + req.orders[i].order_id + " quantity " +
                                      std::to_string(req.orders[i].quantity) + " != lots + unassigned " +
                                      std::to_string(placed[i]),
                                  where);
            }
        }
    };

    e1::LotSet set;
    // 固定の湯入れの分も数える(lots + unassigned + fixed_pours = quantity)
    std::vector<std::int64_t> fixed(req.orders.size(), 0);
    for (const auto& f : req.fixed_pours)
        for (const auto& [o, q] : f.items) fixed[static_cast<std::size_t>(o)] += q;
    std::vector<std::int64_t> placed = fixed;
    set.lots = read_lots(check::field(v, "lots", P), P + "/lots", placed);
    set.unassigned = read_unassigned(check::field(v, "unassigned", P), P + "/unassigned", placed);
    check_conservation(placed, P);
    const std::string bp = P + "/baseline";
    const json::Value& b = check::object(check::field(v, "baseline", P), bp);
    check::only_keys(b, {"lots", "unassigned"}, bp);
    std::vector<std::int64_t> bplaced = fixed;
    set.baseline_lots = read_lots(check::field(b, "lots", bp), bp + "/lots", bplaced);
    set.baseline_unassigned = read_unassigned(check::field(b, "unassigned", bp), bp + "/unassigned", bplaced);
    check_conservation(bplaced, bp);
    return set;
}

json::Value plan_from_lots(const PlanRequest& req, const e1::LotSet& set) {
    const ScheduleResult baseline = schedule_in_order(req, set.baseline_lots, set.baseline_unassigned);
    const ScheduleResult plan = schedule_and_improve(req, set);
    // v0.4.0: 確定した部品だけ固定した湯入れ(refill)を埋めきれなかったときだけ、範囲外の湯入れが残る。隠さずに出す
    json::Array violations;
    for (const auto& p : plan.placements) {
        if (is_lot_total_in_range(p.lot.total_g, req.constraints)) continue;
        json::Value v;
        v.set("code", "LOT_OUT_OF_RANGE");
        v.set("message", "lot " + p.lot_id + " total " + std::to_string(p.lot.total_g) + " g is outside [" +
                             std::to_string(req.constraints.min_fill_g) + ", " +
                             std::to_string(req.constraints.pour_capacity_g) + "] (confirmed items could not be filled up)");
        v.set("date", p.date);
        v.set("pour_index", p.pour_index);
        v.set("lot_id", p.lot_id);
        v.set("total_g", p.lot.total_g);
        violations.push_back(std::move(v));
    }
    return plan_result_json(req, plan, baseline, violations);
}

}  // namespace

json::Value run_plan(const json::Value& input) {
    PlanRequest req = parse_plan_request(input, "");
    e1::fill_refill_pours(req);
    return plan_from_lots(req, e1::build_lot_set(req));
}

json::Value run_schedule(const json::Value& input) {
    check::object(input, "");
    check::only_keys(input, {"contract_version", "request", "lots"}, "");
    check_contract_version(input, "");
    PlanRequest req = parse_plan_request(check::field(input, "request", ""), "/request");
    e1::fill_refill_pours(req);
    const e1::LotSet set = parse_lot_set(req, check::field(input, "lots", ""), "/lots");
    return plan_from_lots(req, set);
}

}  // namespace ppos::e2
