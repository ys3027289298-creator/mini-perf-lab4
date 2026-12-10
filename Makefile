CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

LIB := build/$(MODE)/libperf4.so
SMOKE := build/$(MODE)/test_perf4
BATCH_TEST := build/$(MODE)/test_popcount_batch

all: $(LIB) $(SMOKE) $(BATCH_TEST)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

$(SMOKE): tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(BATCH_TEST): tests/test_popcount_batch.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

test: all
	./$(SMOKE)
	./$(BATCH_TEST)

test-py: all
	python3 tests/test_batch.py
	python3 tests/test_server.py

bench: all
	python3 bench/bench.py

bench-batch: all
	python3 bench/bench_popcount.py

report:
	python3 bench/report.py

server: all
	python3 server/app.py

# 一键验收：C 正确性/性能证据 + Python 契约/接口测试 + 阈值基准（写基准表）
check: test test-py bench-batch
	@echo ""
	@echo "================ make check 全部通过 ================"

clean:
	rm -rf build

.PHONY: all test test-py bench bench-batch report server check clean
