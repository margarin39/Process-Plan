// 小さな JSON の読み書き(外部ライブラリを使わない: _common.md 14)。
// 出力はキーの順番を保ち、数値は整数か「書き出す文字列を決めた数」だけにして、
// どの PC・コンパイラでもバイト列が同じになるようにする(不変条件 4)。
#pragma once

#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace ppos::json {

class Value;
using Array = std::vector<Value>;
using Object = std::vector<std::pair<std::string, Value>>;  // 順番を保つ

class Value {
public:
    enum class Type { Null, Bool, Int, Double, Raw, String, Array, Object };

    Value() = default;
    Value(std::nullptr_t) {}
    Value(bool b) : type_(Type::Bool), b_(b) {}
    Value(int v) : type_(Type::Int), i_(v) {}
    Value(std::int64_t v) : type_(Type::Int), i_(v) {}
    Value(const char* s) : type_(Type::String), s_(s) {}
    Value(std::string s) : type_(Type::String), s_(std::move(s)) {}
    Value(Array a) : type_(Type::Array), a_(std::make_shared<Array>(std::move(a))) {}
    Value(Object o) : type_(Type::Object), o_(std::make_shared<Object>(std::move(o))) {}

    // コピーは中身ごと複製する(コピーを書き換えても元が変わらない)
    Value(const Value& other);
    Value& operator=(const Value& other);
    Value(Value&&) noexcept = default;
    Value& operator=(Value&&) noexcept = default;
    ~Value() = default;

    // 読み取った浮動小数点数(書き出しには使わない)
    static Value from_double(double d, std::string text);
    // 書き出す文字列をそのまま持つ数(例: 小数 6 桁の率 "0.333333")
    static Value raw_number(std::string text);

    Type type() const { return type_; }
    bool is_null() const { return type_ == Type::Null; }
    bool is_bool() const { return type_ == Type::Bool; }
    bool is_int() const { return type_ == Type::Int; }
    bool is_number() const { return type_ == Type::Int || type_ == Type::Double || type_ == Type::Raw; }
    bool is_string() const { return type_ == Type::String; }
    bool is_array() const { return type_ == Type::Array; }
    bool is_object() const { return type_ == Type::Object; }

    bool as_bool() const { return b_; }
    std::int64_t as_int() const { return i_; }
    double as_double() const;
    const std::string& as_string() const { return s_; }
    const std::string& number_text() const { return s_; }  // Double/Raw の表記
    const Array& as_array() const { return *a_; }
    Array& as_array() { return *a_; }
    const Object& as_object() const { return *o_; }
    Object& as_object() { return *o_; }

    // オブジェクトのキーを探す。なければ nullptr。
    const Value* find(const std::string& key) const;
    // オブジェクトに追加する(順番どおり)
    void set(const std::string& key, Value v);

    bool operator==(const Value& other) const;
    bool operator!=(const Value& other) const { return !(*this == other); }

private:
    Type type_ = Type::Null;
    bool b_ = false;
    std::int64_t i_ = 0;
    double d_ = 0.0;
    std::string s_;  // String の中身、Double/Raw の表記
    std::shared_ptr<Array> a_;
    std::shared_ptr<Object> o_;
};

struct ParseError : std::runtime_error {
    std::size_t offset;
    ParseError(const std::string& msg, std::size_t off) : std::runtime_error(msg), offset(off) {}
};

// UTF-8 の JSON テキストを読む。先頭の BOM は読み飛ばす。重複したキーは ParseError。
Value parse(const std::string& text);

// 空白なしで書き出す(バイト列が決まる)。
std::string dump(const Value& v);

// JSON Pointer の1区間を書く(~ と / のエスケープ)
std::string pointer_escape(const std::string& token);

}  // namespace ppos::json
