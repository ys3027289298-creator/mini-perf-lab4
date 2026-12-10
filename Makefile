CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
CFLAGS := $(BASE)
MODE ?= plain

PYCONFIG ?= python3-config
PYINC := $(shell $(PYCONFIG) --includes 2>/dev/null)
PYEXT  := $(shell $(PYCONFIG) --extension-suffix 2>/dev/null || echo .so)
PYEXT_MOD := build/$(MODE)/pvarint$(PYEXT)

C_OBJ := build/$(MODE)/perf4.o build/$(MODE)/varint_batch.o
ALL_BIN := build/$(MODE)/libperf4.so build/$(MODE)/test_perf4 build/$(MODE)/test_varint $(PYEXT_MOD)

all: $(ALL_BIN)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/%.o: src/%.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: $(C_OBJ)
	$(CC) -shared $(CFLAGS) $^ -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

build/$(MODE)/test_varint: tests/test_varint_batch.c $(C_OBJ) | build/$(MODE)
	$(CC) $(CFLAGS) $< $(C_OBJ) -o $@

# CPython 扩展：list[int] 直吃的零转换热路径。
# 没有 python3-config / 开发头文件时跳过（python/varint.py 回退 ctypes）。
$(PYEXT_MOD): src/py_varint.c src/varint_batch.c include/perf4.h | build/$(MODE)
ifeq ($(PYINC),)
	@echo "WARN: 未找到 Python 开发头文件，跳过 pvarint 扩展（使用 ctypes 回退）"
else
	$(CC) -shared -fPIC $(CFLAGS) $(PYINC) src/py_varint.c src/varint_batch.c -o $@
endif

test: all
	./build/$(MODE)/test_perf4
	./build/$(MODE)/test_varint
	python3 tests/test_varint.py

bench: all
	python3 bench/bench.py
	python3 bench/varint_bench.py

varint-bench: all
	python3 bench/varint_bench.py

archive-demo: all
	python3 python/archive.py demo --n 10000000 --out artifacts/varint/flow-10m.pv4a

clean:
	rm -rf build

.PHONY: all test bench varint-bench archive-demo clean
