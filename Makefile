CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

LIB4 := build/$(MODE)/libperf4.so
LIB5 := build/$(MODE)/librlefast.so
SMOKE := build/$(MODE)/test_perf4
RLE_TEST := build/$(MODE)/test_rle

all: $(LIB4) $(LIB5) $(SMOKE) $(RLE_TEST)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/rlefast.o: src/rlefast.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB4): build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

$(LIB5): build/$(MODE)/rlefast.o
	$(CC) -shared $< -o $@

$(SMOKE): tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(RLE_TEST): tests/test_rle.c build/$(MODE)/rlefast.o build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/rlefast.o build/$(MODE)/perf4.o -o $@

test: all
	./$(SMOKE)
	./$(RLE_TEST)

test-py: all
	python3 tests/test_rle.py
	python3 tests/test_server.py

batch: all
	python3 python/rle_batch.py

batch-rebuild: all
	python3 python/rle_batch.py --rebuild

bench: all
	python3 bench/bench.py

bench-rle: all
	python3 bench/bench_rle.py

accept: all
	python3 bench/rle_acceptance.py

report:
	python3 bench/rle_report.py

server: all batch
	python3 server/app.py

# 一键验收：C 正确性/双向兼容 + Python 契约/阈值验收（写 artifacts 报告）
check: test test-py accept
	@echo ""
	@echo "================ make check 全部通过 ================"

clean:
	rm -rf build

.PHONY: all test test-py bench bench-rle accept report server check clean
