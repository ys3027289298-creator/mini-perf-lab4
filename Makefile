CC ?= gcc
BASE ?= -D_POSIX_C_SOURCE=200809L -std=c11 -Wall -Wextra -Iinclude -g -O2 -fPIC
MODE ?= plain
CFLAGS := $(BASE)

LIB := build/$(MODE)/libperf4.so
SMOKE := build/$(MODE)/test_perf4
BTEST := build/$(MODE)/test_bswap_c
BBENCH := build/$(MODE)/bswap_bench_c

all: $(LIB) $(SMOKE) $(BTEST) $(BBENCH)

build/$(MODE):
	mkdir -p build/$(MODE)

build/$(MODE)/perf4.o: src/perf4.c | build/$(MODE)
	$(CC) $(CFLAGS) -c $< -o $@

$(LIB): build/$(MODE)/perf4.o
	$(CC) -shared $< -o $@

$(SMOKE): tests/test_perf4.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(BTEST): tests/test_bswap_c.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

$(BBENCH): bench/bswap_bench.c build/$(MODE)/perf4.o | build/$(MODE)
	$(CC) $(CFLAGS) $< build/$(MODE)/perf4.o -o $@

# C 冒烟 + bswap C 断言 + Python 绑定/逐字节参考契约
test: all
	./$(SMOKE)
	./$(BTEST)
	python3 -I tests/test_bswap_py.py

# Python 侧全部测试：绑定契约 + 序列化库/表 + HTTP 接口与前端
test-py: all
	python3 -I tests/test_bswap_py.py
	python3 -I tests/test_serialization.py
	python3 -I tests/test_server.py

bench: all
	python3 bench/bench.py
	./$(BBENCH)

# bswap 权威验收：C 门槛基准 + 全条款 Python 验收（写 artifacts 报告与序列化表）
bench-bswap: all
	./$(BBENCH)
	python3 -I bench/bswap_acceptance.py

report:
	python3 -I bench/bswap_report.py

server: all
	python3 server/app.py

# 一键验收：全部正确性/接口测试 + 性能门槛，完整日志落 artifacts/bswap_verification.log
verify: all
	bash bench/verify_bswap.sh

clean:
	rm -rf build

.PHONY: all test test-py bench bench-bswap report server verify clean
