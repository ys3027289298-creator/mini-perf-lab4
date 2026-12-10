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

test: all
	./build/$(MODE)/test_perf4

test-py: all
	python3 -m unittest discover -s tests -p 'test_*.py' -v

test-all: test test-py

bench: all
	python3 bench/bench.py

accept: all
	python3 bench/checksum_acceptance.py

serve: all
	python3 server/app.py

clean:
	rm -rf build

.PHONY: all test test-py test-all bench accept serve clean
