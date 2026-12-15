#!/usr/bin/env bash
# Starts every service of the demo in one container. Data lives in /tmp and resets on restart.
set -euo pipefail
export PGDATA=/tmp/pgdata
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  initdb -D "$PGDATA" -U careguide -A trust >/dev/null
fi
pg_ctl -D "$PGDATA" -l /tmp/postgres.log -o "-c listen_addresses=127.0.0.1 -k /tmp" start >/dev/null
until pg_isready -h 127.0.0.1 -q; do sleep 0.5; done
psql -h 127.0.0.1 -U careguide -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='careguide'" | grep -q 1 \
  || createdb -h 127.0.0.1 -U careguide careguide
redis-server --daemonize yes --dir /tmp --bind 127.0.0.1 >/dev/null
mkdir -p "$STORAGE_DIR"

cd /app/backend
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
until curl -fs http://127.0.0.1:8000/api/health >/dev/null; do sleep 1; done
python -m app.worker &

# Seed a few sample invoices so reviewers see data immediately (set SEED_SAMPLES=0 to skip).
if [ "${SEED_SAMPLES:-1}" = "1" ] && [ "$(curl -fs http://127.0.0.1:8000/api/documents)" = "[]" ]; then
  args=()
  for f in 01_classic.pdf 12_modern_scanned.pdf 18_minimal_photo.jpg 21_xlsx.xlsx 24_csv-export.csv \
           05_minimal.pdf 27_classic_badtotal.pdf 30_dup_exact_copy.pdf 32_dup_export.csv; do
    args+=(-F "files=@/app/samples/files/$f")
  done
  curl -fs "${args[@]}" http://127.0.0.1:8000/api/documents >/dev/null || true
fi

cd /app/frontend
exec node node_modules/next/dist/bin/next start -H 0.0.0.0 -p "${PORT:-7860}"
