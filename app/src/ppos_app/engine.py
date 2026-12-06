"""エンジン(ppos-engine)の呼び出し。JSON を標準入力で渡し、標準出力の JSON を1つ受け取る
(contracts/engine/README.md)。エンジンは DB と UI を知らない。"""
from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass

from .errors import ApiError

EXIT_OK, EXIT_INPUT, EXIT_INTERNAL = 0, 2, 3


@dataclass
class EngineRun:
    exit_code: int
    output: dict | None      # PlanResult または EngineError(読めなければ None)
    elapsed_ms: int
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK and isinstance(self.output, dict) and self.output.get("status") == "ok"

    def failure_response(self) -> dict:
        """plan_runs.engine_response に残す形。EngineError が読めなければ、それに似た形で残す。"""
        if isinstance(self.output, dict):
            return self.output
        return {"status": "error", "error": {"code": "INTERNAL", "message": f"exit={self.exit_code}; no JSON output",
                                             "details": {"stderr": self.stderr[-2000:]}}}

    def to_api_error(self) -> ApiError:
        engine_error = self.output.get("error") if isinstance(self.output, dict) else None
        if self.exit_code == EXIT_INPUT:
            return ApiError(422, "ENGINE_REJECTED", "計画の条件をエンジンが受け付けませんでした。部品・受注・設定を確かめてください",
                            engine_error=engine_error)
        return ApiError(500, "ENGINE_FAILED", "計画の計算に失敗しました。もう一度試しても直らなければ担当者に知らせてください",
                        engine_error=engine_error)


class Engine:
    def __init__(self, cmd: list[str], timeout_s: float = 120.0):
        self.cmd = cmd
        self.timeout_s = timeout_s
        self._version: str | None = None

    def run(self, command: str, payload: dict | None) -> EngineRun:
        data = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        started = time.monotonic()
        try:
            proc = subprocess.run([*self.cmd, command], input=data, capture_output=True, timeout=self.timeout_s)
        except FileNotFoundError:
            raise ApiError(500, "ENGINE_FAILED", "計算エンジンが見つかりません。インストールを確かめてください") from None
        except subprocess.TimeoutExpired:
            raise ApiError(500, "ENGINE_FAILED", "計算エンジンが時間内に終わりませんでした") from None
        elapsed = int((time.monotonic() - started) * 1000)
        try:
            out = json.loads(proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            out = None
        return EngineRun(proc.returncode, out, elapsed, proc.stderr.decode("utf-8", "replace"))

    def version(self) -> str:
        if self._version is None:
            try:
                r = self.run("version", None)
                self._version = str(r.output.get("version")) if r.ok or (r.exit_code == 0 and r.output) else "unknown"
            except ApiError:
                return "unknown"
        return self._version
