#!/usr/bin/env bash
# Rebuilds the helper from tool/a7s_poke.c and compares it with the shipped binary. Needs an ARM cross compiler
# (Debian/Ubuntu: apt install gcc-arm-linux-gnueabi). The shipped binary was built with gcc 15.2.0 (Ubuntu 15.2.0-16ubuntu1)
# and the same command; other compiler versions may give other bytes with the same behaviour.
# Cortex-A5: no NEON, no d16-d31, no idiv; freestanding (raw syscalls, no libc).
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$(mktemp -d)/a7s_poke_rebuilt}"
arm-linux-gnueabi-gcc -mcpu=cortex-a5 -marm -mfloat-abi=soft -mno-unaligned-access \
  -Os -ffreestanding -fno-builtin -fno-tree-loop-distribute-patterns -fno-stack-protector \
  -fno-asynchronous-unwind-tables -fno-unwind-tables -fno-pic -static -nostdlib -Wall -Wextra -Wno-unused-parameter \
  -Wl,-e,_start -Wl,--build-id=none -Wl,-z,noexecstack "$here/a7s_poke.c" -lgcc -o "$out"
echo "rebuilt: $(sha256sum "$out" | cut -d' ' -f1)"
echo "shipped: $(sha256sum "$here/a7s_poke" | cut -d' ' -f1)"
if cmp -s "$out" "$here/a7s_poke"; then echo "IDENTICAL"; else echo "DIFFERENT (see the note at the top of this file)"; fi
