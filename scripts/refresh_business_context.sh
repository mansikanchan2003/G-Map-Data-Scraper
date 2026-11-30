#!/bin/sh
# Refresh the growth agent's business data from Tara and hand it to the
# backend. Read-only on Tara (the export reads a private copy of its
# database); the export writes totals only.
#
# Runs daily from root's crontab at 04:30 IST, after Sumit's sheets update at
# 04:00. It ran from kapil's crontab until the repo became root-only, after
# which it failed silently from 17 Oct 2026; the Plan tab now warns when
# Tara's figures fall behind.
set -e
cd "$(dirname "$0")/.."
# Where Tara's database and the pipeline sheets are on this server: TARA_DB and
# TARA_PIPELINE_DIR in .env (no server path is kept in the code).
envval() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "\"'"; }
TARA_DB="$(envval TARA_DB)"; TARA_PIPELINE_DIR="$(envval TARA_PIPELINE_DIR)"
if [ -z "$TARA_DB" ] || [ -z "$TARA_PIPELINE_DIR" ]; then
  echo "$(date '+%F %T') not refreshed: set TARA_DB and TARA_PIPELINE_DIR in .env" >&2
  exit 1
fi
out=/tmp/autogmap_business_context.json
python3 scripts/export_business_context.py --tara-db "$TARA_DB" --pipeline-dir "$TARA_PIPELINE_DIR" --out "$out"
docker cp "$out" autogmap-backend-1:/app/data/business_context.json
echo "$(date '+%F %T') business context refreshed"
