CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -Werror
SO_CFLAGS = $(CFLAGS) -fPIC -shared -fvisibility=hidden

.PHONY: all clean test

all: pam_aither_hello.so test_pam_so

pam_aither_hello.so: pam_aither_hello.c
	$(CC) $(SO_CFLAGS) $< -o $@ -Wl,-soname,pam_aither_hello.so

test_pam_so: test_pam_so.c
	$(CC) $(CFLAGS) -rdynamic $< -o $@ -ldl

test: all
	@syms=$$(nm -D --defined-only pam_aither_hello.so | awk '$$2 == "T" {print $$3}' | sort | tr '\n' ' '); \
	if [ "$$syms" != "pam_sm_acct_mgmt pam_sm_authenticate pam_sm_setcred " ]; then \
		echo "Unexpected exported symbols: $$syms"; exit 1; \
	fi; \
	echo "Symbol export check passed: $$syms"

clean:
	rm -f pam_aither_hello.so test_pam_so
