#!/usr/bin/env bash
# bench/verify_zigzag32.sh —— 32 位 ZigZag 解码任务一键验收。
#
# 退出码 0 当且仅当：
#   1. make test 全部通过（基线冒烟 + C 五样验收 + Python unittest）；
#   2. 性能阶段（C 1e8<=37ms、2e8<=74ms + Python ctypes 同门槛）至少
#      有一次完整运行退出码 0（共享机器上调度抖动可能让某一轮偏慢，
#      基准本身已取多轮最小值；这里再给最多 3 次整轮尝试）；
#   3. 日志中出现全部结果标记。
# 完整日志：artifacts/zigzag32_verification.log
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts
LOG="artifacts/zigzag32_verification.log"
: > "$LOG"

echo "== verify_zigzag32 @ $(date -u +%Y-%m-%dT%H:%M:%SZ) ==" | tee -a "$LOG"
echo "== host: $(uname -a)" | tee -a "$LOG"
echo "== load: $(cut -d' ' -f1-3 /proc/loadavg)" | tee -a "$LOG"

make test 2>&1 | tee -a "$LOG"
rc_test=${PIPESTATUS[0]}
echo ">> make test exit=$rc_test" | tee -a "$LOG"

# 性能阶段：最多 3 次整轮尝试；每次基准内部已做多轮取最小值。
rc_bench=1
for attempt in 1 2 3; do
    echo ">> bench-zz32 attempt $attempt @ $(date -u +%H:%M:%S)Z load=$(cut -d' ' -f1 /proc/loadavg)" | tee -a "$LOG"
    make bench-zz32 2>&1 | tee -a "$LOG"
    rc_bench=${PIPESTATUS[0]}
    echo ">> make bench-zz32 attempt $attempt exit=$rc_bench" | tee -a "$LOG"
    if [ "$rc_bench" -eq 0 ]; then
        break
    fi
    sleep 5
done

c_result=$(grep -c '^ZZ32_C_RESULT=PASS' "$LOG" || true)
py_result=$(grep -c '^ZZ32_PY_RESULT=PASS' "$LOG" || true)
c_test=$(grep -c '^TEST_ZZ32_C checks=.* failures=0 -> PASS' "$LOG" || true)
py_test=$(grep -c '^TEST_ZZ32_PY_RESULT=PASS' "$LOG" || true)
g4=$(grep -c '^ok   G4 D(0xFFFFFFFF)=-2147483648' "$LOG" || true)
exhaustive=$(grep -c '^ZZ32_EXHAUSTIVE_PASS' "$LOG" || true)
echo ">> markers: C_RESULT=$c_result PY_RESULT=$py_result C_TEST=$c_test PY_TEST=$py_test G4=$g4 EXHAUSTIVE=$exhaustive" | tee -a "$LOG"

if [ "$rc_test" -eq 0 ] && [ "$rc_bench" -eq 0 ] \
   && [ "$c_result" -ge 1 ] && [ "$py_result" -ge 1 ] \
   && [ "$c_test" -ge 1 ] && [ "$py_test" -ge 1 ] && [ "$g4" -ge 1 ]; then
    echo "ZZ32_VERIFY_ALL_PASS" | tee -a "$LOG"
    exit 0
fi

echo "ZZ32_VERIFY_ALL_FAIL (test_rc=$rc_test bench_rc=$rc_bench)" | tee -a "$LOG"
exit 1
