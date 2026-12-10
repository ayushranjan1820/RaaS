#!/usr/bin/env bash
# Flue workbook-agent spike (ADR-0012): runs everything locally, no real LLM keys.
#
#   ./run-spike.sh               functional run as the current user
#   sudo ./run-spike.sh --hardened
#                                agent as uid/gid 65534, no capabilities, no_new_privs,
#                                read-only root filesystem, 64 MiB tmpfs as the only
#                                writable path (Linux only; uses unshare + setpriv)
#
#   MOCK_MODE=bad-first          first submit_structure call violates the schema
#   SPIKE_OTEL_CONTENT=on        control run with Flue's default content capture
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
OUT="$HERE/out"
PY=${PYTHON:-python3}
HARDENED=0
[[ "${1:-}" == "--hardened" ]] && HARDENED=1

[[ -d "$HERE/node_modules" ]] || { echo "first run: (cd $HERE && npm install --ignore-scripts)" >&2; exit 1; }
if (( HARDENED )) && [[ $(id -u) -ne 0 ]]; then echo "--hardened needs root (sudo)" >&2; exit 1; fi

rm -rf "$OUT" && mkdir -p "$OUT"
"$PY" "$HERE/harness/make_workbook.py" "$OUT/sample.xlsx"
"$PY" "$HERE/harness/mock_llm.py" 18080 "$OUT/llm.jsonl" "${MOCK_MODE:-good}" & LLM=$!
"$PY" "$HERE/harness/otlp_receiver.py" 14318 "$OUT/spans.jsonl" & OTLP=$!
RO="" WT=""
cleanup() {
  kill "$LLM" "$OTLP" ${AGENT:-} 2>/dev/null || true
  [[ -n "$RO" ]] && chmod -R u+w "$RO" && rm -rf "$RO"
  [[ -n "$WT" ]] && rmdir "$WT" 2>/dev/null || true
}
trap cleanup EXIT

ENV=(PORT=13000 LITELLM_BASE_URL=http://127.0.0.1:18080/v1 LITELLM_API_KEY=sk-litellm-virtual-tenant-test
     OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:14318/v1/traces NODE_NO_WARNINGS=1
     "SPIKE_OTEL_CONTENT=${SPIKE_OTEL_CONTENT:-off}")

if (( HARDENED )); then
  RO=$(mktemp -d /tmp/raas-flue-ro.XXXXXX) && WT=$(mktemp -d /tmp/raas-flue-tmp.XXXXXX)
  cp -a "$HERE/app/." "$HERE/node_modules" "$RO/"
  chown -R root:root "$RO" && chmod -R a-w,a+rX "$RO"
  # Private mount namespace: the root filesystem becomes read-only (readOnlyRootFilesystem)
  # and a tmpfs is the only writable path (emptyDir); then drop to nobody.
  unshare -m --propagation private bash -c '
    mount -o remount,bind,ro / && mount -t tmpfs -o size=64m,mode=1777 tmpfs "$0"
    setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs --inh-caps=-all \
      env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/nonexistent TMPDIR="$0" "${@:2}" \
      node "$1/server.mjs" & pid=$!
    trap "kill -TERM $pid" TERM
    sleep 1; echo "--- agent process credentials:"
    grep -E "^(Uid|Gid|Groups|NoNewPrivs|CapEff|CapPrm)" /proc/$pid/status
    wait $pid; wait $pid
    echo "--- rootfs: $(findmnt -rn -o OPTIONS / | cut -d, -f1)"
    echo "--- TMPDIR entries after shutdown: [$(ls -A "$0")]"
  ' "$WT" "$RO" "${ENV[@]}" > "$OUT/agent.log" 2>&1 & AGENT=$!
else
  env "${ENV[@]}" node "$HERE/app/server.mjs" > "$OUT/agent.log" 2>&1 & AGENT=$!
fi

for _ in $(seq 1 50); do curl -fsS http://127.0.0.1:13000/healthz >/dev/null 2>&1 && break; sleep 0.2; done
(cd "$REPO" && uv run --no-sync python "$HERE/harness/client.py" \
  http://127.0.0.1:13000/v1/analyze "$OUT/sample.xlsx") > "$OUT/client.json" || true
sleep 1.5  # let the batch span processor flush
kill -TERM "$AGENT"; wait "$AGENT" 2>/dev/null || true
unset AGENT

"$PY" "$HERE/harness/check.py" "$OUT" --hardened="$HARDENED" --mode="${MOCK_MODE:-good}" \
  --content="${SPIKE_OTEL_CONTENT:-off}"
