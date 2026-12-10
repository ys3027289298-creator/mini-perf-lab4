CC ?= gcc
BASE := -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -fPIC
MODE ?= plain

# plain：可移植基线（-O2，bsr 序列）；fast：硬件 lzcnt + 自动向量化
ifeq ($(MODE),fast)
CFLAGS := $(BASE) -O3 -march=native -mlzcnt
else
CFLAGS := $(BASE) -O2
endif

OBJS = build/$(MODE)/perf4.o build/$(MODE)/clz_batch.o

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4

build/$(MODE):
	mkdir -p $@

build/$(MODE)/%.o: src/%.c include/perf4.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: $(OBJS)
	$(CC) -shared $(OBJS) -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@

test: all
	./build/$(MODE)/test_perf4
	python3 -I tests/test_clz_batch.py

# 同时产出 fast 库再跑基准
bench: all
	$(MAKE) MODE=fast all
	python3 -I bench/bench.py
	python3 -I bench/bench_clz.py

fast:
	$(MAKE) MODE=fast all

clean:
	rm -rf build

.PHONY: all test bench fast clean
