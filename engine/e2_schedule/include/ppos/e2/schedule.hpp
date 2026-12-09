// E2 工程スケジューリングと評価: ロットを湯入れの枠に割り付け、目的関数
// (未充足 ≫ 遅れ ≫ 余り)を反復回数で打ち切る局所探索で下げる。評価と金額(F4, F9)も持つ。
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "ppos/e1/lots.hpp"
#include "ppos/json.hpp"
#include "ppos/model.hpp"

namespace ppos::e2 {

// 枠に置いたロット
struct Placement {
    std::string date;
    int pour_index = 1;
    std::string lot_id;
    Lot lot;
    bool fixed = false;  // fixed_pours から来た湯入れ(動かしていない)
    bool given_id = false;              // lot_id を fixed_pours から受け取った(番号を振り直さない)
    std::vector<int> fixed_orders;      // 個数を固定した受注(fixed なら全部、refill なら確定した部品)。v0.4.0
};

// 固定の湯入れを足し、枠の昇順に並べ、lot_id を prefix + 連番(L0001 など)で振り直す
void add_fixed_and_number(const PlanRequest& req, std::vector<Placement>& placements, char prefix);

struct ScheduleResult {
    std::vector<Placement> placements;      // (date, pour_index) の昇順
    std::vector<std::int64_t> unassigned;   // 受注ごとの未割り当ての個数
    const char* reason = "CANNOT_FILL";     // 未割り当ての理由
    std::int64_t iterations = 0;
    const char* stopped_by = "converged";
};

// 目的関数の内訳と評価(common.schema.json#/$defs/evaluation)
struct Evaluation {
    std::int64_t pour_count = 0;
    std::int64_t total_metal_g = 0;
    std::int64_t total_remainder_g = 0;
    std::int64_t unassigned_g = 0;
    std::int64_t late_order_count = 0;
    std::int64_t total_late_days = 0;
    std::int64_t max_late_days = 0;
    std::int64_t obj_unfilled = 0;
    std::int64_t obj_lateness = 0;
    std::int64_t obj_remainder = 0;
    std::int64_t obj_total = 0;
    bool has_remelt = false;
    std::int64_t remelt_yen = 0;
    bool has_loss = false;
    std::int64_t loss_yen = 0;
};

Evaluation evaluate(const PlanRequest& req, const ScheduleResult& plan);

// 比較基準: ロットを並びのまま、使える枠に先頭から順に置く(改善しない)
ScheduleResult schedule_in_order(const PlanRequest& req, const std::vector<Lot>& lots,
                                 const std::vector<std::int64_t>& unassigned);

// 本番: E1 のロットを枠に置き、局所探索で改善する。比較基準より悪い計画は返さない。
ScheduleResult schedule_and_improve(const PlanRequest& req, const e1::LotSet& lots);

// PlanResult(plan_result.schema.json)。stats.elapsed_ms は 0 で作り、呼び出し側が入れ直す。
json::Value plan_result_json(const PlanRequest& req, const ScheduleResult& plan, const ScheduleResult& baseline,
                             const json::Array& violations);

// コマンドの本体。入力の誤りは EngineError。
json::Value run_plan(const json::Value& input);
json::Value run_schedule(const json::Value& input);
json::Value run_evaluate(const json::Value& input);

// 決まった方法で小数 6 桁に丸めた率の表記(例 "0.333333")。den が 0 なら呼ばない。
std::string rate_text(std::int64_t num, std::int64_t den);

}  // namespace ppos::e2
