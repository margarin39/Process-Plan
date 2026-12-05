// エンジン API 契約(contracts/engine/)の C++ 側の定数と、E1 と E2 で共有する小さな約束。
// 編集は E1・E2 の合意とマネージャーの承認を経てから(共有ファイル)。
#pragma once

#include <cstdint>

namespace ppos {

inline constexpr const char* kContractVersion = "0.1.0";

// 終了コード(contracts/engine/README.md)
enum class ExitCode : int {
    Ok = 0,
    InputError = 2,     // INVALID_JSON, SCHEMA_VIOLATION, LOT_OUT_OF_RANGE など
    InternalError = 3,  // INTERNAL, NOT_IMPLEMENTED
};

// 湯入れの条件(PlanRequest.constraints)。重量は整数の g。
struct PourConstraints {
    std::int64_t pour_capacity_g;      // 既定 120000
    std::int64_t min_fill_g;           // 既定 116400
    std::int32_t default_pours_per_day;  // 既定 1
};

// 不変条件 1: 1回の湯入れの合計は min_fill_g 以上 pour_capacity_g 以下。
// E1 が持ち主。E2 はロットの入れ替えでこの判定を使う(組織・指示系統 第11節)。
constexpr bool is_lot_total_in_range(std::int64_t total_g, const PourConstraints& c) noexcept {
    return c.min_fill_g <= total_g && total_g <= c.pour_capacity_g;
}

}  // namespace ppos
