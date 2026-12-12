CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

OBJS = build/$(MODE)/perf4.o build/$(MODE)/rotl_batch.o
LIB  = build/$(MODE)/libperf4.so

all: $(LIB) build/$(MODE)/test_perf4 build/$(MODE)/test_rotl_c

build/$(MODE):
	mkdir -p $@

build/$(MODE)/%.o: src/%.c include/perf4.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(OBJS)
	$(CC) -shared $(OBJS) -o $@ -lpthread

build/$(MODE)/test_perf4: tests/test_perf4.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/test_rotl_c: tests/test_rotl_c.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/bench_rotl: bench/bench_rotl.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_rotl_c
	P4_ROTL_FORCE=scalar ./build/$(MODE)/test_rotl_c > /dev/null
	P4_ROTL_FORCE=avx2 ./build/$(MODE)/test_rotl_c > /dev/null
	python3 -I tests/test_rotl_batch.py
	P4_ROTL_FORCE=scalar python3 -I tests/test_rotl_batch.py > /dev/null
	P4_ROTL_FORCE=avx2 python3 -I tests/test_rotl_batch.py > /dev/null

# 一键验收三亿档五条判据（约 1 分钟，含 1.2 GB 缓冲）
accept: all
	python3 -I bench/accept_rotl.py

# 基准：原有基线 + 三亿判据验收（写 artifacts/rotl_results.json）
bench: all build/$(MODE)/bench_rotl
	python3 -I bench/bench.py
	python3 -I bench/bench_rotl.py

clean:
	rm -rf build

.PHONY: all test bench accept clean
