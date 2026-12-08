#include "run.hpp"

#include <chrono>
#include <exception>

#include "ppos/contract.hpp"
#include "ppos/e1/lots.hpp"
#include "ppos/e2/schedule.hpp"
#include "ppos/json.hpp"
#include "ppos/model.hpp"

namespace ppos {

namespace {

std::string error_json(const std::string& code, const std::string& message, const json::Value& request_id,
                       const std::string& pointer) {
    json::Value v;
    v.set("contract_version", kContractVersion);
    v.set("request_id", request_id);
    v.set("status", "error");
    json::Value e;
    e.set("code", code);
    e.set("message", message);
    if (!pointer.empty()) {
        json::Value d;
        d.set("pointer", pointer);
        e.set("details", std::move(d));
    }
    v.set("error", std::move(e));
    return json::dump(v) + "\n";
}

// エラーの出力に入れる request_id(読めて、形が正しいときだけ)
json::Value find_request_id(const json::Value& input) {
    const json::Value* rid = input.find("request_id");
    if (rid == nullptr) {
        if (const json::Value* req = input.find("request")) rid = req->find("request_id");
    }
    if (rid == nullptr || !rid->is_string()) return json::Value(nullptr);
    try {
        check::id(*rid, "");
    } catch (const EngineError&) {
        return json::Value(nullptr);
    }
    return *rid;
}

}  // namespace

CommandResult run_command(const std::string& command, const std::string& input) {
    const auto start = std::chrono::steady_clock::now();
    if (command == "version") {
        json::Value v;
        v.set("name", "ppos-engine");
        v.set("version", PPOS_ENGINE_VERSION);
        v.set("contract_version", kContractVersion);
        return {static_cast<int>(ExitCode::Ok), json::dump(v) + "\n"};
    }
    if (command != "lots" && command != "schedule" && command != "evaluate" && command != "plan") {
        return {static_cast<int>(ExitCode::InputError),
                error_json("UNKNOWN_COMMAND", "unknown command: " + command, json::Value(nullptr), "")};
    }

    json::Value doc;
    try {
        doc = json::parse(input);
    } catch (const json::ParseError& e) {
        return {static_cast<int>(ExitCode::InputError),
                error_json("INVALID_JSON", std::string(e.what()) + " at byte " + std::to_string(e.offset),
                           json::Value(nullptr), "")};
    }
    const json::Value request_id = find_request_id(doc);
    try {
        json::Value out;
        if (command == "lots") {
            PlanRequest req = parse_plan_request(doc, "");
            e1::fill_refill_pours(req);
            out = e1::lot_set_json(req, e1::build_lot_set(req));
        } else {
            if (command == "plan") out = e2::run_plan(doc);
            else if (command == "schedule") out = e2::run_schedule(doc);
            else out = e2::run_evaluate(doc);
            const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - start);
            for (auto& kv : out.as_object()) {
                if (kv.first != "stats") continue;
                for (auto& s : kv.second.as_object()) {
                    if (s.first == "elapsed_ms") s.second = json::Value(static_cast<std::int64_t>(ms.count()));
                }
            }
        }
        return {static_cast<int>(ExitCode::Ok), json::dump(out) + "\n"};
    } catch (const EngineError& e) {
        const bool internal = e.code == "INTERNAL" || e.code == "NOT_IMPLEMENTED";
        return {static_cast<int>(internal ? ExitCode::InternalError : ExitCode::InputError),
                error_json(e.code, e.what(), request_id, e.pointer)};
    } catch (const std::exception& e) {
        return {static_cast<int>(ExitCode::InternalError), error_json("INTERNAL", e.what(), request_id, "")};
    }
}

}  // namespace ppos
