// E1 ロット編成: 受注を湯入れ1回分(min_fill_g〜pour_capacity_g)のロットに詰める。
#pragma once

#include <cstdint>
#include <optional>
#include <vector>

#include "ppos/json.hpp"
#include "ppos/model.hpp"

namespace ppos::e1 {

struct LotSet {
    std::vector<Lot> lots;                      // 推奨する湯入れ順(最も早い納期の昇順)
    std::vector<std::int64_t> unassigned;       // 受注ごとの残り個数(CANNOT_FILL)
    std::vector<Lot> baseline_lots;             // 比較基準: 納期順に先頭から詰めただけ
    std::vector<std::int64_t> baseline_unassigned;
};

// 不変条件 1 を満たすロットだけを作る。受注の数量は lots + unassigned で必ず保存する(不変条件 2)。
LotSet build_lot_set(const PlanRequest& req);

// 余りを最小にする詰め合わせ(部分和の動的計画法)。
// candidates の受注(優先する順)から、avail[o] 個までを選び、合計を [lo, hi] に収めて最大にする。
// 合計が同じなら candidates の前の方の受注を使う。作れなければ nullopt。lo <= 0 なら空の組み合わせも答えになる。
std::optional<std::vector<LotItem>> best_fill(const PlanRequest& req, const std::vector<int>& candidates,
                                              const std::vector<std::int64_t>& avail, std::int64_t lo,
                                              std::int64_t hi);

// 受注の添字を納期の昇順(同じなら入力の順)に並べたもの
std::vector<int> orders_by_due(const PlanRequest& req);

// LotSet の JSON(lots.schema.json)
json::Value lot_set_json(const PlanRequest& req, const LotSet& set);

// ロットの JSON(common.schema.json#/$defs/lot)。lot は normalize 済みであること。
json::Value lot_json(const PlanRequest& req, const Lot& lot, const std::string& id);

// 未割り当ての JSON(order_id の昇順)
json::Value unassigned_json(const PlanRequest& req, const std::vector<std::int64_t>& qty, const char* reason);

}  // namespace ppos::e1
