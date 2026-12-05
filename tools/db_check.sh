#!/usr/bin/env bash
# マイグレーションの確認(組織・指示系統 第5節): 空 → 最新、取り消し(最新 → 空)、1つ前 → 最新、seed の投入。
# 使い方: PGHOST=... PGUSER=... PGPASSWORD=... tools/db_check.sh [db名]
# マイグレーションツールは未定のため、当面は db/migrations/NNNN_*.{up,down}.sql を psql で順に当てる。
set -euo pipefail
DB="${1:-ppos_check}"
DIR="$(cd "$(dirname "$0")/../db" && pwd)"
PSQL=(psql -X -q -v ON_ERROR_STOP=1 -d "$DB")

mapfile -t UPS < <(ls "$DIR"/migrations/*.up.sql | sort)
mapfile -t DOWNS < <(ls "$DIR"/migrations/*.down.sql | sort -r)
[ "${#UPS[@]}" -eq "${#DOWNS[@]}" ] || { echo "up/down の数が合わない"; exit 1; }

dropdb --if-exists "$DB"; createdb "$DB"
table_count() { "${PSQL[@]}" -tA -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'"; }

echo "== 1. 空 → 最新"
for f in "${UPS[@]}"; do echo "  up   $(basename "$f")"; "${PSQL[@]}" -f "$f"; done
echo "  tables: $(table_count)"

echo "== 2. 追記のみのテーブルが UPDATE を拒むこと"
if "${PSQL[@]}" -c "UPDATE plant_settings SET note = 'x'" 2>/dev/null; then echo "  NG: plant_settings を更新できた"; exit 1; fi
echo "  ok"

echo "== 3. 取り消し(最新 → 空)"
for f in "${DOWNS[@]}"; do echo "  down $(basename "$f")"; "${PSQL[@]}" -f "$f"; done
[ "$(table_count)" -eq 0 ] || { echo "  NG: テーブルが残っている"; exit 1; }
echo "  ok"

echo "== 4. 1つ前の版 → 最新"
n=${#UPS[@]}
for ((i = 0; i < n - 1; i++)); do "${PSQL[@]}" -f "${UPS[$i]}"; done
"${PSQL[@]}" -f "${UPS[$((n - 1))]}"
echo "  ok"

echo "== 5. 開発用 seed"
"${PSQL[@]}" -f "$DIR/seed/dev_seed.sql"
"${PSQL[@]}" -tA -c "SELECT 'parts=' || (SELECT count(*) FROM parts) || ' orders=' || (SELECT count(*) FROM orders) || ' holidays=' || (SELECT count(*) FROM holidays) || ' overrides=' || (SELECT count(*) FROM calendar_overrides)"
echo "ALL OK"
