#include "ppos/json.hpp"

#include <cstdlib>
#include <limits>
#include <set>

namespace ppos::json {

Value::Value(const Value& other)
    : type_(other.type_), b_(other.b_), i_(other.i_), d_(other.d_), s_(other.s_) {
    if (other.a_) a_ = std::make_shared<Array>(*other.a_);
    if (other.o_) o_ = std::make_shared<Object>(*other.o_);
}

Value& Value::operator=(const Value& other) {
    if (this != &other) {
        Value tmp(other);
        *this = std::move(tmp);
    }
    return *this;
}

Value Value::from_double(double d, std::string text) {
    Value v;
    v.type_ = Type::Double;
    v.d_ = d;
    v.s_ = std::move(text);
    return v;
}

Value Value::raw_number(std::string text) {
    Value v;
    v.type_ = Type::Raw;
    v.s_ = std::move(text);
    return v;
}

double Value::as_double() const {
    if (type_ == Type::Int) return static_cast<double>(i_);
    if (type_ == Type::Double) return d_;
    if (type_ == Type::Raw) return std::strtod(s_.c_str(), nullptr);
    return 0.0;
}

const Value* Value::find(const std::string& key) const {
    if (type_ != Type::Object) return nullptr;
    for (const auto& kv : *o_) {
        if (kv.first == key) return &kv.second;
    }
    return nullptr;
}

void Value::set(const std::string& key, Value v) {
    if (type_ != Type::Object) {
        type_ = Type::Object;
        o_ = std::make_shared<Object>();
    }
    o_->emplace_back(key, std::move(v));
}

bool Value::operator==(const Value& other) const {
    if (is_number() && other.is_number()) {
        if (type_ == Type::Int && other.type_ == Type::Int) return i_ == other.i_;
        return as_double() == other.as_double();
    }
    if (type_ != other.type_) return false;
    switch (type_) {
        case Type::Null: return true;
        case Type::Bool: return b_ == other.b_;
        case Type::String: return s_ == other.s_;
        case Type::Array: return *a_ == *other.a_;
        case Type::Object: {
            // キーの順番は問わない
            if (o_->size() != other.o_->size()) return false;
            for (const auto& kv : *o_) {
                const Value* ov = other.find(kv.first);
                if (ov == nullptr || !(*ov == kv.second)) return false;
            }
            return true;
        }
        default: return false;
    }
}

namespace {

class Parser {
public:
    explicit Parser(const std::string& t) : t_(t) {}

    Value parse_document() {
        if (t_.size() >= 3 && static_cast<unsigned char>(t_[0]) == 0xEF &&
            static_cast<unsigned char>(t_[1]) == 0xBB && static_cast<unsigned char>(t_[2]) == 0xBF) {
            p_ = 3;
        }
        skip_ws();
        Value v = parse_value(0);
        skip_ws();
        if (p_ != t_.size()) fail("unexpected trailing characters");
        return v;
    }

private:
    const std::string& t_;
    std::size_t p_ = 0;

    [[noreturn]] void fail(const std::string& msg) const { throw ParseError(msg, p_); }

    void skip_ws() {
        while (p_ < t_.size() && (t_[p_] == ' ' || t_[p_] == '\t' || t_[p_] == '\n' || t_[p_] == '\r')) ++p_;
    }

    char peek() const { return p_ < t_.size() ? t_[p_] : '\0'; }

    void expect(char c) {
        if (peek() != c) fail(std::string("expected '") + c + "'");
        ++p_;
    }

    bool consume_literal(const char* lit) {
        std::size_t n = std::char_traits<char>::length(lit);
        if (t_.compare(p_, n, lit) == 0) {
            p_ += n;
            return true;
        }
        return false;
    }

    Value parse_value(int depth) {
        if (depth > 64) fail("nesting too deep");
        char c = peek();
        if (c == '{') return parse_object(depth);
        if (c == '[') return parse_array(depth);
        if (c == '"') return Value(parse_string());
        if (c == '-' || (c >= '0' && c <= '9')) return parse_number();
        if (consume_literal("true")) return Value(true);
        if (consume_literal("false")) return Value(false);
        if (consume_literal("null")) return Value(nullptr);
        fail("unexpected character");
    }

    Value parse_object(int depth) {
        expect('{');
        Object obj;
        std::set<std::string> seen;
        skip_ws();
        if (peek() == '}') {
            ++p_;
            return Value(std::move(obj));
        }
        for (;;) {
            skip_ws();
            if (peek() != '"') fail("expected object key");
            std::string key = parse_string();
            if (!seen.insert(key).second) fail("duplicate key \"" + key + "\"");
            skip_ws();
            expect(':');
            skip_ws();
            Value v = parse_value(depth + 1);
            obj.emplace_back(std::move(key), std::move(v));
            skip_ws();
            if (peek() == ',') {
                ++p_;
                continue;
            }
            expect('}');
            return Value(std::move(obj));
        }
    }

    Value parse_array(int depth) {
        expect('[');
        Array arr;
        skip_ws();
        if (peek() == ']') {
            ++p_;
            return Value(std::move(arr));
        }
        for (;;) {
            skip_ws();
            arr.push_back(parse_value(depth + 1));
            skip_ws();
            if (peek() == ',') {
                ++p_;
                continue;
            }
            expect(']');
            return Value(std::move(arr));
        }
    }

    static void append_utf8(std::string& out, std::uint32_t cp) {
        if (cp < 0x80) {
            out += static_cast<char>(cp);
        } else if (cp < 0x800) {
            out += static_cast<char>(0xC0 | (cp >> 6));
            out += static_cast<char>(0x80 | (cp & 0x3F));
        } else if (cp < 0x10000) {
            out += static_cast<char>(0xE0 | (cp >> 12));
            out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (cp & 0x3F));
        } else {
            out += static_cast<char>(0xF0 | (cp >> 18));
            out += static_cast<char>(0x80 | ((cp >> 12) & 0x3F));
            out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (cp & 0x3F));
        }
    }

    std::uint32_t parse_hex4() {
        if (p_ + 4 > t_.size()) fail("truncated \\u escape");
        std::uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            char c = t_[p_++];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= static_cast<std::uint32_t>(c - '0');
            else if (c >= 'a' && c <= 'f') v |= static_cast<std::uint32_t>(c - 'a' + 10);
            else if (c >= 'A' && c <= 'F') v |= static_cast<std::uint32_t>(c - 'A' + 10);
            else fail("invalid \\u escape");
        }
        return v;
    }

    std::string parse_string() {
        expect('"');
        std::string out;
        for (;;) {
            if (p_ >= t_.size()) fail("unterminated string");
            char c = t_[p_++];
            if (c == '"') return out;
            if (static_cast<unsigned char>(c) < 0x20) fail("control character in string");
            if (c != '\\') {
                out += c;
                continue;
            }
            if (p_ >= t_.size()) fail("unterminated escape");
            char e = t_[p_++];
            switch (e) {
                case '"': out += '"'; break;
                case '\\': out += '\\'; break;
                case '/': out += '/'; break;
                case 'b': out += '\b'; break;
                case 'f': out += '\f'; break;
                case 'n': out += '\n'; break;
                case 'r': out += '\r'; break;
                case 't': out += '\t'; break;
                case 'u': {
                    std::uint32_t cp = parse_hex4();
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        if (!(consume_literal("\\u"))) fail("unpaired surrogate");
                        std::uint32_t lo = parse_hex4();
                        if (lo < 0xDC00 || lo > 0xDFFF) fail("invalid surrogate pair");
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                        fail("unpaired surrogate");
                    }
                    append_utf8(out, cp);
                    break;
                }
                default: fail("invalid escape");
            }
        }
    }

    Value parse_number() {
        std::size_t start = p_;
        if (peek() == '-') ++p_;
        if (peek() == '0') {
            ++p_;
        } else if (peek() >= '1' && peek() <= '9') {
            while (peek() >= '0' && peek() <= '9') ++p_;
        } else {
            fail("invalid number");
        }
        bool is_integer = true;
        if (peek() == '.') {
            is_integer = false;
            ++p_;
            if (!(peek() >= '0' && peek() <= '9')) fail("invalid number");
            while (peek() >= '0' && peek() <= '9') ++p_;
        }
        if (peek() == 'e' || peek() == 'E') {
            is_integer = false;
            ++p_;
            if (peek() == '+' || peek() == '-') ++p_;
            if (!(peek() >= '0' && peek() <= '9')) fail("invalid number");
            while (peek() >= '0' && peek() <= '9') ++p_;
        }
        std::string text = t_.substr(start, p_ - start);
        if (is_integer) {
            // int64 に収まる整数だけを整数として扱う
            bool neg = text[0] == '-';
            std::uint64_t acc = 0;
            bool overflow = false;
            for (std::size_t i = neg ? 1 : 0; i < text.size(); ++i) {
                std::uint64_t d = static_cast<std::uint64_t>(text[i] - '0');
                if (acc > (std::numeric_limits<std::uint64_t>::max() - d) / 10) {
                    overflow = true;
                    break;
                }
                acc = acc * 10 + d;
            }
            const std::uint64_t limit = neg ? static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()) + 1
                                             : static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max());
            if (!overflow && acc <= limit) {
                std::int64_t v = neg ? static_cast<std::int64_t>(0 - acc) : static_cast<std::int64_t>(acc);
                return Value(v);
            }
        }
        // strtod はロケールの小数点に従うが、エンジンはロケールを変えない("C" のまま)
        double d = std::strtod(text.c_str(), nullptr);
        return Value::from_double(d, text);
    }
};

void dump_string(std::string& out, const std::string& s) {
    static const char* hex = "0123456789abcdef";
    out += '"';
    for (char ch : s) {
        unsigned char c = static_cast<unsigned char>(ch);
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out += hex[c >> 4];
                    out += hex[c & 0xF];
                } else {
                    out += ch;  // UTF-8 はそのまま
                }
        }
    }
    out += '"';
}

void dump_value(std::string& out, const Value& v) {
    switch (v.type()) {
        case Value::Type::Null: out += "null"; break;
        case Value::Type::Bool: out += v.as_bool() ? "true" : "false"; break;
        case Value::Type::Int: out += std::to_string(v.as_int()); break;
        case Value::Type::Double:
        case Value::Type::Raw:
            // Double は読み取ったときの表記をそのまま返す(計算した浮動小数点数は書き出さない)
            out += v.number_text();
            break;
        case Value::Type::String: dump_string(out, v.as_string()); break;
        case Value::Type::Array: {
            out += '[';
            bool first = true;
            for (const auto& e : v.as_array()) {
                if (!first) out += ',';
                first = false;
                dump_value(out, e);
            }
            out += ']';
            break;
        }
        case Value::Type::Object: {
            out += '{';
            bool first = true;
            for (const auto& kv : v.as_object()) {
                if (!first) out += ',';
                first = false;
                dump_string(out, kv.first);
                out += ':';
                dump_value(out, kv.second);
            }
            out += '}';
            break;
        }
    }
}

}  // namespace

Value parse(const std::string& text) { return Parser(text).parse_document(); }

std::string dump(const Value& v) {
    std::string out;
    dump_value(out, v);
    return out;
}

std::string pointer_escape(const std::string& token) {
    std::string out;
    for (char c : token) {
        if (c == '~') out += "~0";
        else if (c == '/') out += "~1";
        else out += c;
    }
    return out;
}

}  // namespace ppos::json
