#!/usr/bin/env bash
# next_pow2 一键验收：plain(-O2 可移植) 与 fast(-O3 -march=native) 两档，
# C 五项契约断言、Python/ctypes 五项契约测试、C 一千万次性能闸门、
# Python 侧计时与验收报告汇总。
# 题目预算：单次 <= 1 ns，一千万次 <= 10 ms（同一条预算）。
# 用法: bash bench/verify_next_pow2.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "================ [1/5] 构建并运行 C 契约测试 (plain) ================"
make test

echo "================ [2/5] Python/ctypes 五项契约测试 ================"
python3 -I tests/test_next_pow2.py

echo "================ [3/5] C 性能基准 (plain, 硬闸门 <=10ms/1ns) ================"
make bench-next

echo "================ [4/5] C 性能基准 (fast: -O3 -march=native, 对照) ================"
make MODE=fast bench-next

echo "================ [5/5] Python 计时与验收汇总 ================"
python3 -I bench/bench_next_pow2.py

echo
echo "验收报告: artifacts/next_pow2_acceptance.md"
