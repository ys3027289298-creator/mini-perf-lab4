CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
# hex 快内核整体按 O3 优化；AVX2 只在带 target 属性的函数里使用，
# 运行时再分发，所以不需要 -mavx2，标量回退在任何 x86_64 上都能跑。
HEX_CFLAGS := $(BASE) -O3

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 build/$(MODE)/test_hex

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/perf4_hex.o: src/perf4_hex.c | build/$(MODE)
	$(CC) $(HEX_CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o build/$(MODE)/perf4_hex.o
	$(CC) -shared $^ -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/test_hex: tests/test_hex.c build/$(MODE)/perf4.o build/$(MODE)/perf4_hex.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o build/$(MODE)/perf4_hex.o -o $@

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_hex

test-py: all
	python3 -m unittest discover -s tests -p 'test_*.py' -v

test-all: test test-py

bench: all
	python3 bench/bench.py

bench-hex: all
	python3 bench/bench_hex.py

accept-hex: all
	python3 bench/hex_acceptance.py

serve-hex: all
	python3 server/app.py

clean:
	rm -rf build

.PHONY: all test test-py test-all bench bench-hex accept-hex serve-hex clean
