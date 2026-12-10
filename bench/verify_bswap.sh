#!/usr/bin/env bash
# bswap32 字节序翻转任务一键验收。
#
# 依次执行：C 构建 + 原有冒烟 + C 断言测试 + C 门槛基准；
#          Python 绑定/逐字节契约测试 + 序列化库表测试 + HTTP 接口测试；
#          九组判据的权威验收（bench/bswap_acceptance.py，写 artifacts 报告与库表）。
# 完整输出落 artifacts/bswap_verification.log。
# 退出码 0 当且仅当所有步骤成功且日志出现 BSWAP_ACCEPT_ALL_PASS 等标记。
set -u
set -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p artifacts
LOG="artifacts/bswap_verification.log"
: > "$LOG"

echo "== verify_bswap @ $(date -u +%Y-%m-%dT%H:%M:%SZ) ==" | tee -a "$LOG"
echo "== host: $(uname -a)" | tee -a "$LOG"
echo "== python: $(python3 -I -c 'import sys;print(sys.version.split()[0])')" | tee -a "$LOG"
echo "== make: $(make --version | head -1)" | tee -a "$LOG"

RC=0
step() {
  local name="$1"; shift
  echo "" | tee -a "$LOG"
  echo "===== ${name} =====" | tee -a "$LOG"
  "$@" 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if [ "$rc" -ne 0 ]; then
    echo "!! step failed: ${name} (rc=${rc})" | tee -a "$LOG"
    RC=1
  fi
}

# 干净重建，保证评估方拿到的是当前源码的产物
make clean >>"$LOG" 2>&1
step "make all（libperf4.so + 全部测试/基准二进制）" make all
step "原有 C 冒烟 test_perf4" ./build/plain/test_perf4
step "bswap C 断言 test_bswap_c（40 万+ 检查 / 四档全量）" ./build/plain/test_bswap_c
step "Python 绑定与逐字节契约 test_bswap_py" python3 -I tests/test_bswap_py.py
step "序列化库/双表/账本 test_serialization" python3 -I tests/test_serialization.py
step "HTTP 接口与前端契约 test_server" env PYTHONUNBUFFERED=1 python3 -I tests/test_server.py
step "C 性能门槛 bswap_bench_c（3ns / 3ms）" ./build/plain/bswap_bench_c
step "九组判据权威验收 bswap_acceptance.py" python3 -I bench/bswap_acceptance.py

echo "" | tee -a "$LOG"
echo "===== 关键标记汇总（各步骤输出已在上方日志中） =====" | tee -a "$LOG"
grep -E 'TEST_BSWAP_C checks=|TEST_BSWAP_PY checks=|BSWAP_C_ABI_CALL_NS|BSWAP_C_BATCH_(SCALAR|SIMD|WORDS_COPY)_1M_MS|BSWAP_C_RESULT=|BSWAP_ACCEPT_|BSWAP_VERIFY' "$LOG" || true

c_test=$(grep -c 'TEST_BSWAP_C checks=.*failures=0 -> PASS' "$LOG" || true)
py_test=$(grep -c 'TEST_BSWAP_PY checks=.*failures=0 -> PASS' "$LOG" || true)
c_bench=$(grep -c '^BSWAP_C_RESULT=PASS' "$LOG" || true)
accept=$(grep -c '^BSWAP_ACCEPT_ALL_PASS' "$LOG" || true)
server_tests=$(grep -c '^OK$' "$LOG" || true)

echo "markers: C_TEST=${c_test} PY_TEST=${py_test} C_BENCH=${c_bench} ACCEPT=${accept} PY_UNIT_OK_LINES=${server_tests}" | tee -a "$LOG"

if [ "$RC" -eq 0 ] && [ "$c_test" -ge 1 ] && [ "$py_test" -ge 1 ] \
   && [ "$c_bench" -ge 1 ] && [ "$accept" -ge 1 ]; then
  echo "BSWAP_VERIFY_ALL_PASS" | tee -a "$LOG"
  exit 0
fi
echo "BSWAP_VERIFY_ALL_FAIL (step_rc=${RC})" | tee -a "$LOG"
exit 1
