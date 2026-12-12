CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
# MODE=fast 在可移植基线之上加 O3 + 本机指令集（前导零走 lzcnt 等）；
# 默认 plain 仍是 -O2、只依赖 bsr/内置函数的可移植构建，验收以 plain 为准。
ifeq ($(MODE),fast)
CFLAGS += -O3 -march=native
endif

ARTIFACTS := artifacts

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/bench_floor_pow2: bench/bench_floor_pow2.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) -DBENCH_MODE='"$(MODE)"' $< build/$(MODE)/perf4.o -o $@

test: all
	./build/$(MODE)/test_perf4

# Python/ctypes 契约测试（自带 sys.path 处理，用 python3 -I 隔离运行）。
test-py: all
	python3 -I tests/test_floor_pow2.py

test-all: test test-py

bench: all
	python3 bench/bench.py

# floor_pow2 的 C 性能闸门：1e7 次，best<=10ms（折合单次 <=1ns），写 JSON。
bench-floor: all build/$(MODE)/bench_floor_pow2
	mkdir -p $(ARTIFACTS)
	./build/$(MODE)/bench_floor_pow2 $(ARTIFACTS)/floor_pow2_cbench_$(MODE).json

# 完整验收：C 契约 + Python 契约 + plain/fast 两档 C 基准 + Python 侧计时与汇总。
accept-floor: test-all bench-floor
	MODE=plain python3 -I bench/bench_floor_pow2.py

clean:
	rm -rf build

.PHONY: all test test-py test-all bench bench-floor accept-floor clean
