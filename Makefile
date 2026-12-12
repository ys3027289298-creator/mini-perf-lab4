CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

ZZ32_TEST := build/$(MODE)/test_zigzag32_c
ZZ32_BENCH := build/$(MODE)/zigzag32_bench_c

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 $(ZZ32_TEST) $(ZZ32_BENCH)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(ZZ32_TEST): tests/test_zigzag32_c.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(ZZ32_BENCH): bench/zigzag32_bench.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

test: all
	./build/$(MODE)/test_perf4
	./$(ZZ32_TEST)
	python3 -I tests/test_zigzag32_py.py

bench: all
	python3 bench/bench.py
	./$(ZZ32_BENCH)
	python3 -I bench/zigzag32_bench_py.py

# 只跑 32 位 ZigZag 任务的 C/Python 性能基准
bench-zz32: all
	./$(ZZ32_BENCH)
	python3 -I bench/zigzag32_bench_py.py

# 一键验收：全部正确性测试 + ZigZag 性能门槛，日志落 artifacts/zigzag32_verification.log
verify: all
	bash bench/verify_zigzag32.sh

clean:
	rm -rf build

.PHONY: all test bench bench-zz32 verify clean
