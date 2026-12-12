CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

OBJS = build/$(MODE)/perf4.o build/$(MODE)/hash_batch.o
LIB  = build/$(MODE)/libperf4.so

all: $(LIB) build/$(MODE)/test_perf4 build/$(MODE)/test_hash_batch

build/$(MODE):
	mkdir -p $@

build/$(MODE)/%.o: src/%.c include/perf4.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(OBJS)
	$(CC) -shared $(OBJS) -o $@ -lpthread

build/$(MODE)/test_perf4: tests/test_perf4.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/test_hash_batch: tests/test_hash_batch.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/bench_hash_c: bench/bench_hash_c.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_hash_batch
	P4_HASH_WORKERS=1 ./build/$(MODE)/test_hash_batch > /dev/null
	python3 -I tests/test_hash_batch_py.py

# 一键验收一亿短串哈希五条判据（产出 artifacts/hash_acceptance.{json,md}）
hash-accept: all
	python3 -I bench/accept_hash.py

# C 裸内核基准（标量/多线程 + 全量唯一性），不经过 ctypes
hash-bench: all build/$(MODE)/bench_hash_c
	./build/$(MODE)/bench_hash_c

bench: all build/$(MODE)/bench_hash_c
	python3 bench/bench.py
	./build/$(MODE)/bench_hash_c
	python3 -I bench/accept_hash.py

clean:
	rm -rf build

.PHONY: all test bench clean hash-accept hash-bench
