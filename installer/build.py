#!/usr/bin/env python3
"""Windows 用インストーラーを組み立てる(Windows で、ネットにつながる PC か CI で動かす)。

前提: Python 3.12(x64)、Inno Setup 6(ISCC.exe)、ビルド済みのエンジンと UI。
  cmake -S engine -B engine/build && cmake --build engine/build --config Release
  cd ui && npm ci && npm run build
  python installer/build.py
出力: installer/build/out/ProcessPlanningOS-Setup-<版>.exe

1. versions.json の Python 埋め込み版、PostgreSQL のバイナリ、VC++ ランタイムを取ってきて照合する(installer/build/cache)
2. installer/build/stage に配布物の並び(layout.py の説明)を作る
3. ISCC で ppos.iss をコンパイルする
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BUILD = HERE / "build"


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name: str, spec: dict, *, strict: bool) -> Path:
    cache = BUILD / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / spec["url"].rsplit("/", 1)[-1]
    if not dest.exists():
        log(f"download {spec['url']}")
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(spec["url"], timeout=600) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(dest)
    actual = sha256(dest)
    want = spec.get("sha256", "")
    if want:
        if actual != want:
            raise SystemExit(f"{name}: sha256 が一致しません。{dest}\n  versions.json: {want}\n  実際: {actual}")
        log(f"{name}: sha256 ok")
    elif strict:
        raise SystemExit(f"{name}: versions.json に sha256 がありません(実際: {actual})")
    else:
        log(f"WARNING {name}: sha256 が未登録です。versions.json に書く: {actual}")
    return dest


def check_signature(path: Path) -> None:
    """Microsoft の Authenticode 署名を確かめる(vc_redist はハッシュで固定できないため)。"""
    ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
          "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') "
          "{ Write-Output ($s.Status.ToString() + ' ' + $s.SignerCertificate.Subject); exit 1 }; "
          "Write-Output $s.SignerCertificate.Subject")
    # pwsh(PowerShell 7)から Windows PowerShell 5 を呼ぶと PSModulePath が 7 のままでモジュールを読めないので外す
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    p = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise SystemExit(f"{path.name}: Microsoft の署名を確かめられません: {p.stdout}{p.stderr}")
    log(f"{path.name}: 署名 ok ({p.stdout.strip()})")


def stage_python(zip_path: Path, stage: Path, py_version: str) -> None:
    py = stage / "python"
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(py)
    tag = "python" + "".join(py_version.split(".")[:2])
    pth = py / f"{tag}._pth"
    if not pth.exists():
        raise SystemExit(f"{pth.name} がありません(埋め込み版の zip か確かめる)")
    # site-packages を探す場所に足し、import site を有効にする
    pth.write_text(f"{tag}.zip\n.\nLib\\site-packages\nimport site\n", encoding="utf-8")
    site = py / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    major_minor = ".".join(py_version.split(".")[:2])
    if f"{sys.version_info.major}.{sys.version_info.minor}" != major_minor:
        raise SystemExit(f"build.py は Python {major_minor} で動かす(同梱する版と wheel をそろえるため)。今は {sys.version}")
    # アプリ層と依存(psycopg[binary] は libpq 入りの wheel)を同梱の site-packages に入れる
    wheels = BUILD / "wheels"
    if wheels.exists():
        shutil.rmtree(wheels)
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-input"]
    subprocess.run([*pip, "wheel", "--no-deps", "-w", str(wheels), str(REPO / "app")], check=True)
    app_whl = next(wheels.glob("ppos_app-*.whl"))
    subprocess.run([*pip, "install", "--only-binary=:all:", "--target", str(site), str(app_whl)], check=True)
    shutil.copytree(HERE / "ppos_setup", site / "ppos_setup", ignore=shutil.ignore_patterns("__pycache__"))
    for p in site.glob("bin"):
        shutil.rmtree(p)


def stage_postgres(zip_path: Path, stage: Path) -> None:
    keep = ("bin", "lib", "share")
    dest = stage / "pgsql"
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            parts = Path(info.filename).parts
            # pgsql/<bin|lib|share>/... だけ(pgAdmin 4、StackBuilder、doc、include、symbols は入れない)
            if len(parts) < 3 or parts[0] != "pgsql" or parts[1] not in keep or info.is_dir():
                continue
            out = dest.joinpath(*parts[1:])
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, out.open("wb") as f:
                shutil.copyfileobj(src, f)
    for tool in ("initdb.exe", "pg_ctl.exe", "postgres.exe", "psql.exe", "pg_isready.exe", "pg_dump.exe"):
        if not (dest / "bin" / tool).exists():
            raise SystemExit(f"PostgreSQL の zip に {tool} がありません")


def find_engine(arg: str | None) -> Path:
    cands = [Path(arg)] if arg else [REPO / "engine/build/Release/ppos-engine.exe", REPO / "engine/build/ppos-engine.exe"]
    for c in cands:
        if c.exists():
            return c
    raise SystemExit("ppos-engine.exe がありません。先にエンジンをビルドする: " + ", ".join(map(str, cands)))


def stage_app_files(stage: Path, engine: Path) -> None:
    (stage / "engine").mkdir(parents=True)
    shutil.copy2(engine, stage / "engine" / "ppos-engine.exe")
    ui = REPO / "ui"
    if not (ui / "dist" / "main.js").exists():
        raise SystemExit("ui/dist/main.js がありません。先に UI をビルドする: cd ui && npm ci && npm run build")
    (stage / "ui").mkdir()
    shutil.copy2(ui / "index.html", stage / "ui" / "index.html")
    shutil.copy2(ui / "styles.css", stage / "ui" / "styles.css")
    shutil.copytree(ui / "dist", stage / "ui" / "dist", ignore=shutil.ignore_patterns("*.map", "mock"))
    # dev_seed.sql は配布物に入れない(受け渡し票)。down は取り消し用なので入れない
    (stage / "db" / "migrations").mkdir(parents=True)
    for p in sorted((REPO / "db" / "migrations").glob("*.up.sql")):
        shutil.copy2(p, stage / "db" / "migrations" / p.name)
    shutil.copy2(REPO / "db" / "roles.sql", stage / "db" / "roles.sql")


def find_iscc(arg: str | None) -> str:
    cands = [arg, os.environ.get("ISCC"), shutil.which("iscc"),
             r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe"]
    for c in cands:
        if c and Path(c).exists():
            return c
    raise SystemExit("Inno Setup 6 の ISCC.exe が見つかりません(--iscc で指定する)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", help="ppos-engine.exe の場所")
    ap.add_argument("--iscc", help="ISCC.exe の場所")
    ap.add_argument("--strict", action="store_true", help="sha256 が未登録なら止める")
    ap.add_argument("--stage-only", action="store_true", help="ISCC を呼ばない")
    args = ap.parse_args()
    if os.name != "nt":
        raise SystemExit("build.py は Windows で動かす(Windows 用の wheel とバイナリを集めるため)")

    versions = json.loads((HERE / "versions.json").read_text(encoding="utf-8"))
    sys.path.insert(0, str(HERE))
    from ppos_setup import VERSION

    py_zip = fetch("python", versions["python"], strict=args.strict)
    pg_zip = fetch("postgresql", versions["postgresql"], strict=args.strict)
    vc = fetch("vc_redist", versions["vc_redist"], strict=False)
    check_signature(vc)

    stage = BUILD / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    stage_python(py_zip, stage, versions["python"]["version"])
    stage_postgres(pg_zip, stage)
    stage_app_files(stage, find_engine(args.engine))
    redist = BUILD / "redist"
    redist.mkdir(exist_ok=True)
    shutil.copy2(vc, redist / "vc_redist.x64.exe")
    log(f"stage: {stage}")
    if args.stage_only:
        return 0

    out = BUILD / "out"
    subprocess.run([find_iscc(args.iscc), f"/DAppVersion={VERSION}", f"/DStageDir={stage}",
                    f"/DRedistDir={redist}", f"/DPgVersion={versions['postgresql']['version']}",
                    f"/O{out}", str(HERE / "ppos.iss")], check=True)
    exe = out / f"ProcessPlanningOS-Setup-{VERSION}.exe"
    log(f"done: {exe} ({exe.stat().st_size / 1e6:.1f} MB, sha256 {sha256(exe)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
