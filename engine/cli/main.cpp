// ppos-engine: JSON を標準入力で受け取り、標準出力で返すコマンドラインプログラム。
// 標準出力には契約どおりの JSON だけを書く。ログは標準エラーへ。
#include <cstdio>
#include <iostream>
#include <iterator>
#include <string>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#include "ppos/contract.hpp"
#include "run.hpp"

int main(int argc, char** argv) {
#ifdef _WIN32
    // 改行を \n のままにする(Windows と Linux で出力のバイト列を同じにする)
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    if (argc != 2) {
        std::cerr << "usage: ppos-engine <version|lots|schedule|evaluate|plan> < input.json > output.json\n";
        return static_cast<int>(ppos::ExitCode::InputError);
    }
    const std::string command = argv[1];
    std::string input;
    if (command == "lots" || command == "schedule" || command == "evaluate" || command == "plan") {
        input.assign(std::istreambuf_iterator<char>(std::cin), std::istreambuf_iterator<char>());
    }
    const ppos::CommandResult r = ppos::run_command(command, input);
    std::cout << r.output;
    std::cout.flush();
    if (r.exit_code != 0) std::cerr << "ppos-engine: " << command << " failed (exit " << r.exit_code << ")\n";
    return r.exit_code;
}
