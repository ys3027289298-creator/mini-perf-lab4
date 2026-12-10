#!/usr/bin/env bash
# bswap32 任务一键验收：正确性测试 + 性能门槛基准，日志写入 artifacts/。
# 退出码 0 当且仅当：make test 与 make bench-bswap 全部成功，
# 且日志里出现 C/Python 两侧的 BSWAP_*_RESULT=PASS。
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts
LOG="artifacts/bswap_verification.log"
: > "$LOG"

echo "== verify_bswap @ $(date -u +%Y-%m-%dT%H:%M:%SZ) ==" | tee -a "$LOG"
echo "== host: $(uname -a)" | tee -a "$LOG"

make test 2>&1 | tee -a "$LOG"
rc_test=${PIPESTATUS[0]}
echo ">> make test exit=$rc_test" | tee -a "$LOG"

make bench-bswap 2>&1 | tee -a "$LOG"
rc_bench=${PIPESTATUS[0]}
echo ">> make bench-bswap exit=$rc_bench" | tee -a "$LOG"

c_pass=$(grep -c '^BSWAP_C_RESULT=PASS' "$LOG" || true)
py_pass=$(grep -c '^BSWAP_PY_RESULT=PASS' "$LOG" || true)
echo ">> result markers: C_PASS=$c_pass PY_PASS=$py_pass" | tee -a "$LOG"

if [ "$rc_test" -eq 0 ] && [ "$rc_bench" -eq 0 ] && [ "$c_pass" -ge 1 ] && [ "$py_pass" -ge 1 ]; then
    echo "BSWAP_VERIFY_ALL_PASS" | tee -a "$LOG"
    exit 0
fi

echo "BSWAP_VERIFY_ALL_FAIL (test_rc=$rc_test bench_rc=$rc_bench)" | tee -a "$LOG"
exit 1
