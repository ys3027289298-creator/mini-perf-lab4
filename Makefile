CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 \
     build/$(MODE)/test_bswap_c build/$(MODE)/bswap_bench_c

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/test_bswap_c: tests/test_bswap_c.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/bswap_bench_c: bench/bswap_bench.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_bswap_c
	python3 -I tests/test_bswap_py.py

bench: all
	python3 bench/bench.py
	./build/$(MODE)/bswap_bench_c
	python3 -I bench/bswap_bench_py.py

bench-bswap: all
	./build/$(MODE)/bswap_bench_c
	python3 -I bench/bswap_bench_py.py

# 一键验收：测试 + bswap 基准门槛，完整日志落 artifacts/bswap_verification.log
verify: all
	bash bench/verify_bswap.sh

clean:
	rm -rf build

.PHONY: all test bench bench-bswap verify clean
