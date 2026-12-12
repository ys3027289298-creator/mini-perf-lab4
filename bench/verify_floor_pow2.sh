#!/usr/bin/env bash
# floor_pow2 一键验收：plain(-O2 可移植) 与 fast(-O3 -march=native) 两档，
# C 契约测试、Python 五项契约测试、C 性能闸门、Python 侧计时与验收汇总。
# 用法: bash bench/verify_floor_pow2.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "================ [1/5] 构建并运行 C 契约测试 (plain) ================"
make test

echo "================ [2/5] Python/ctypes 五项契约测试 ================"
python3 -I tests/test_floor_pow2.py

echo "================ [3/5] C 性能基准 (plain, 闸门 <=10ms/1ns) ================"
make bench-floor

echo "================ [4/5] C 性能基准 (fast: -O3 -march=native) ================"
make MODE=fast bench-floor

echo "================ [5/5] Python 计时与验收汇总 ================"
python3 -I bench/bench_floor_pow2.py

echo
echo "验收报告: artifacts/floor_pow2_acceptance.md"
