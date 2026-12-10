CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
ifeq ($(MODE),asan)
SAN ?= -fsanitize=address,undefined -fno-omit-frame-pointer
else
SAN ?=
endif
CFLAGS := $(BASE) $(SAN)

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c include/perf4.h | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $(SAN) $< -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

test: all
	./build/$(MODE)/test_perf4

test-py:
	python3 -m unittest discover -s tests -p 'test_*.py' -v

bench: all
	python3 bench/bench.py

# 位图位数统计验收闸门：正确性 + 各档性能 + 20x + 封送预算 + 额外内存
verify: all
	python3 bench/bitmap_tiers.py

# 端到端：位图内存账目服务（SQLite 账目表 + HTTP 接口 + 前端页面）
serve: all
	python3 server/app.py --host 127.0.0.1 --port 8099 --seed

clean:
	rm -rf build data

.PHONY: all test test-py bench verify serve clean
