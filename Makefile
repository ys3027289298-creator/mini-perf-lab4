CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

all: build/$(MODE)/libperf4.so build/$(MODE)/test_perf4

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

build/$(MODE)/libperf4.so: build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

build/$(MODE)/test_perf4: tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

# CPython 扩展：绕开 ctypes 封送开销；没有 python3-config 时跳过，回退 ctypes
PYCFG := $(shell command -v python3-config)
ifeq ($(PYCFG),)
ext: all
	@echo "没有 python3-config，跳过扩展（bench 走 ctypes 回退）"
else
PYINC := $(shell python3-config --includes)
PYEXT := $(shell python3-config --extension-suffix)
ext: build/$(MODE)/perf4ext$(PYEXT)
build/$(MODE)/perf4ext$(PYEXT): python/perf4ext.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $(PYINC) -shared $< build/$(MODE)/perf4.o -o $@
endif

test: all
	./build/$(MODE)/test_perf4

bench: all ext
	python3 bench/bench.py

clean:
	rm -rf build

.PHONY: all test bench clean ext
