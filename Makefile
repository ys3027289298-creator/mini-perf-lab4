CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

OBJS = build/$(MODE)/perf4.o build/$(MODE)/rotr_batch.o
LIB  = build/$(MODE)/libperf4.so

all: $(LIB) build/$(MODE)/test_perf4 build/$(MODE)/test_rotr_c build/$(MODE)/bench_rotr

build/$(MODE):
	mkdir -p $@

build/$(MODE)/%.o: src/%.c include/perf4.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): $(OBJS)
	$(CC) -shared $(OBJS) -o $@ -lpthread

build/$(MODE)/test_perf4: tests/test_perf4.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/test_rotr_c: tests/test_rotr_c.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

build/$(MODE)/bench_rotr: bench/bench_rotr.c $(OBJS) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(OBJS) -o $@ -lpthread

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_rotr_c
	P4_ROTR_FORCE=scalar ./build/$(MODE)/test_rotr_c > /dev/null
	P4_ROTR_FORCE=avx2 ./build/$(MODE)/test_rotr_c > /dev/null
	python3 -I tests/test_rotr_batch.py
	P4_ROTR_FORCE=scalar python3 -I tests/test_rotr_batch.py > /dev/null
	P4_ROTR_FORCE=avx2 python3 -I tests/test_rotr_batch.py > /dev/null

# 一键验收：三亿 <= 82 ms、六亿 <= 164 ms + 七条正确性判据（best-of 多轮）
accept: all
	python3 -I bench/accept_rotr.py

bench: all build/$(MODE)/bench_rotr
	python3 bench/bench.py
	python3 -I bench/bench_rotr.py

clean:
	rm -rf build

.PHONY: all test bench accept clean
