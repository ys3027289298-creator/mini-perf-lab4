CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)
# 并行 FNV 需要 AVX-512 + OpenMP；源码里有标量回退
FNV_CFLAGS := $(BASE) -O3 -mavx512f -fopenmp

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 build/$(MODE)/test_fnv

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/perf4_fnv.o: src/perf4_fnv.c | build/$(MODE)
	$(CC) $(FNV_CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o build/$(MODE)/perf4_fnv.o
	$(CC) -shared -fopenmp $^ -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/test_fnv: tests/test_fnv.c build/$(MODE)/perf4.o build/$(MODE)/perf4_fnv.o | build/$(MODE)
	$(CC) $(CFLAGS) -fopenmp $^ -o $@

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_fnv

bench: all
	python3 bench/bench.py

bench-fnv: all
	python3 bench/bench_fnv.py

clean:
	rm -rf build

.PHONY: all test bench bench-fnv clean
