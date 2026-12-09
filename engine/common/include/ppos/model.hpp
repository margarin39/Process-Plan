// エンジンの入力(PlanRequest)を読んで検査した結果と、E1・E2 で共有する型。
// 重量・目的関数はすべて整数(g)。浮動小数点は金額の計算だけに使う。
#pragma once

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include "ppos/contract.hpp"
#include "ppos/json.hpp"

namespace ppos {

// 入力の誤り(終了コード 2)と内部エラー(3)。code は error.schema.json の enum。
struct EngineError : std::runtime_error {
    std::string code;
    std::string pointer;  // 問題の箇所(JSON Pointer)。分からなければ空
    EngineError(std::string c, const std::string& msg, std::string ptr = {})
        : std::runtime_error(msg), code(std::move(c)), pointer(std::move(ptr)) {}
};

struct Part {
    std::string part_id;
    std::int64_t weight_g = 0;
};

struct Order {
    std::string order_id;
    std::string part_id;
    int part = -1;               // parts の添字
    std::int64_t quantity = 0;
    std::string due_date;        // YYYY-MM-DD(文字列の比較で日付の前後になる)
    std::int64_t unit_g = 0;     // 部品1個の重量
};

struct AvailableDay {
    std::string date;
    int pour_count = 1;
};

struct Weights {
    std::int64_t unfilled = 1000000;
    std::int64_t lateness = 1000;
    std::int64_t remainder = 1;
};

struct Pricing {
    std::optional<double> unit_price_yen_per_kg;  // null は未設定
    std::optional<double> remelt_loss_rate;
};

// 再計算で動かさない湯入れ(契約 v0.3.0 の fixed_pours)。確定済み・準備中の湯入れをアプリ層が渡す。
struct FixedPour {
    std::string date;
    int pour_index = 1;
    std::string lot_id;  // 省略可。あれば結果でもこの lot_id を使う(再計算の前後で湯入れの番号を変えない)
    std::vector<std::pair<int, std::int64_t>> items;  // (order の添字, 個数)。入力の順。refill なら埋めた分も足す
    // v0.4.0: true なら items は確定した部品だけ。残りの重さはエンジンが他の受注で埋める(e1::fill_refill_pours)
    bool refill = false;
    std::vector<std::pair<int, std::int64_t>> pinned;  // 渡された items(確定した部品)。refill でなければ items と同じ
};

struct PlanRequest {
    std::string request_id;
    PourConstraints constraints{120000, 116400, 1};
    std::vector<Part> parts;
    std::vector<Order> orders;
    std::vector<AvailableDay> available_days;
    std::vector<std::string> working_days;
    Pricing pricing;
    Weights weights;
    std::uint64_t random_seed = 0;
    std::int64_t max_iterations = 0;
    std::vector<FixedPour> fixed_pours;

    int order_index(const std::string& order_id) const;  // 見つからなければ -1
};

// 湯入れ1回分。items は order の添字と個数。同じ受注は1つのロットに1行だけ。
struct LotItem {
    int order = -1;
    std::int64_t quantity = 0;
};

struct Lot {
    std::vector<LotItem> items;
    std::int64_t total_g = 0;
};

// 湯入れの枠(available_days を展開したもの)。(date, pour_index) の昇順。
struct Slot {
    std::string date;
    int pour_index = 1;
};

std::vector<Slot> expand_slots(const PlanRequest& req);
// 固定の湯入れが使っていない枠
std::vector<Slot> free_slots(const PlanRequest& req);
// 受注ごとの、固定の湯入れに入っていない個数(E1 が詰める数)
std::vector<std::int64_t> unfixed_quantities(const PlanRequest& req);

// PlanRequest を読む。pointer は request 全体の位置("" または "/request")。
// 誤りは EngineError(SCHEMA_VIOLATION, DUPLICATE_ID, UNKNOWN_PART, PART_TOO_HEAVY, CONTRACT_VERSION_MISMATCH,
// UNKNOWN_ORDER, INVALID_FIXED_POUR)。
PlanRequest parse_plan_request(const json::Value& v, const std::string& pointer);

// contract_version を確かめる
void check_contract_version(const json::Value& root, const std::string& pointer);

// 入力の型の検査の小道具(SCHEMA_VIOLATION を投げる)
namespace check {
const json::Value& object(const json::Value& v, const std::string& ptr);
const json::Value& field(const json::Value& obj, const std::string& key, const std::string& ptr);
void only_keys(const json::Value& obj, const std::vector<std::string>& allowed, const std::string& ptr);
std::int64_t integer(const json::Value& v, const std::string& ptr, std::int64_t min, std::int64_t max);
const std::string& string(const json::Value& v, const std::string& ptr);
const std::string& id(const json::Value& v, const std::string& ptr);
const std::string& date(const json::Value& v, const std::string& ptr);
const json::Array& array(const json::Value& v, const std::string& ptr);
}  // namespace check

// 遅れ日数: 納期の翌日から湯入れの日までに含まれる稼働日の数(contracts/engine/README.md)
int late_working_days(const std::vector<std::string>& working_days, const std::string& due_date,
                      const std::string& pour_date);

// 部品の並びの決まった順(納期の昇順、同じなら入力の順)
bool due_order_less(const PlanRequest& req, int a, int b);

// ロットの items を決まった順(納期、入力の順)に並べ、total_g を計算し直す
void normalize_lot(const PlanRequest& req, Lot& lot);

std::string lot_id(char prefix, std::size_t n);  // L0001 など

}  // namespace ppos
