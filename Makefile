CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
LDLIBS ?= -lpthread

ZZ32ENC_TEST := build/$(MODE)/test_zigzag32_encode_c
ZZ32ENC_BENCH := build/$(MODE)/zigzag32_encode_bench_c

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 $(ZZ32ENC_TEST) $(ZZ32ENC_BENCH)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@ $(LDLIBS)

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@ $(LDLIBS)

$(ZZ32ENC_TEST): tests/test_zigzag32_encode_c.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@ $(LDLIBS)

$(ZZ32ENC_BENCH): bench/zigzag32_encode_bench.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@ $(LDLIBS)

test: all
	./build/$(MODE)/test_perf4
	./$(ZZ32ENC_TEST)
	python3 -I tests/test_zigzag32_encode_py.py

bench: all
	python3 bench/bench.py
	./$(ZZ32ENC_BENCH)
	python3 -I bench/zigzag32_encode_bench_py.py

# 只跑 32 位 ZigZag 编码任务的 C/Python 性能门槛
bench-zz32enc: all
	./$(ZZ32ENC_BENCH)
	python3 -I bench/zigzag32_encode_bench_py.py

# 一键验收：全部正确性测试 + ZigZag 编码性能门槛，日志落 artifacts/
verify: all
	bash bench/verify_zigzag32_encode.sh

clean:
	rm -rf build

.PHONY: all test bench bench-zz32enc verify clean
