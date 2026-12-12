#!/usr/bin/env bash
# bench/verify_zigzag32_encode.sh —— 32 位 ZigZag 编码任务一键验收。
#
# 退出码 0 当且仅当：
#   1. make test 全部通过（基线冒烟 + C 五样验收 + Python unittest）；
#   2. make bench-zz32enc 退出码 0（C/Python 1e8<=36ms、2e8<=72ms 门槛）；
#   3. 日志中出现全部结果标记。
# 完整日志：artifacts/zigzag32_encode_verification.log
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts
LOG="artifacts/zigzag32_encode_verification.log"
: > "$LOG"

echo "== verify_zigzag32_encode @ $(date -u +%Y-%m-%dT%H:%M:%SZ) ==" | tee -a "$LOG"
echo "== host: $(uname -a)" | tee -a "$LOG"
echo "== load: $(cut -d' ' -f1-3 /proc/loadavg)" | tee -a "$LOG"

make test 2>&1 | tee -a "$LOG"
rc_test=${PIPESTATUS[0]}
echo ">> make test exit=$rc_test" | tee -a "$LOG"

make bench-zz32enc 2>&1 | tee -a "$LOG"
rc_bench=${PIPESTATUS[0]}
echo ">> make bench-zz32enc exit=$rc_bench" | tee -a "$LOG"

c_result=$(grep -c '^ZZ32ENC_C_RESULT=PASS' "$LOG" || true)
py_result=$(grep -c '^ZZ32ENC_PY_RESULT=PASS' "$LOG" || true)
c_test=$(grep -c '^TEST_ZZ32ENC_C checks=.* failures=0 -> PASS' "$LOG" || true)
py_test=$(grep -c '^TEST_ZZ32ENC_PY_RESULT=PASS' "$LOG" || true)
g2=$(grep -c '^ok   G2 零值' "$LOG" || true)
g3=$(grep -c '^ok   G3 一编码' "$LOG" || true)
echo ">> markers: C_RESULT=$c_result PY_RESULT=$py_result C_TEST=$c_test PY_TEST=$py_test G2=$g2 G3=$g3" | tee -a "$LOG"

if [ "$rc_test" -eq 0 ] && [ "$rc_bench" -eq 0 ] \
   && [ "$c_result" -ge 1 ] && [ "$py_result" -ge 1 ] \
   && [ "$c_test" -ge 1 ] && [ "$py_test" -ge 1 ] \
   && [ "$g2" -ge 1 ] && [ "$g3" -ge 1 ]; then
    echo "ZZ32ENC_VERIFY_ALL_PASS" | tee -a "$LOG"
    exit 0
fi

echo "ZZ32ENC_VERIFY_ALL_FAIL (test_rc=$rc_test bench_rc=$rc_bench)" | tee -a "$LOG"
exit 1
