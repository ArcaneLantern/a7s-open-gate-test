#!/usr/bin/env bash
# Runs the shipped ARM helper (tool/a7s_poke) under qemu-arm against a fake /dev/mem file. No camera needed.
# Needs: bash, python3, qemu-arm (Linux / WSL: apt install qemu-user).
#   bash tests/test_helper_qemu.sh                      synthetic memory: zeros with the two stock bytes at the patch site
#   AVCAM=/path/to/av-cam.bin bash tests/test_helper_qemu.sh   as above, but with your own copy of the 3.20 AV image in the
#                                                        memory (from the firmware update file), which also checks the five
#                                                        firmware-identity hashes the runner uses. The image is not in this kit.
set -u
here="$(cd "$(dirname "$0")/.." && pwd)"
poke="$here/tool/a7s_poke"
plan="$here/plan/a7s_aspect32.plan"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
BASE=$((0x82D90000)); SIZE=$((0x13B1000)); OFF=$((0x837b6fac - BASE))
pass=0; fail=0
ok()  { pass=$((pass + 1)); echo "  PASS  $1"; }
bad() { fail=$((fail + 1)); echo "  FAIL  $1"; }
mkmem() {  # $1 = file, $2 = the two bytes at the patch site (hex)
python3 - "$1" "$SIZE" "$OFF" "${AVCAM:-}" "$2" <<'PY'
import sys
path, size, off, av, site = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
mem = bytearray(size)
if av:
    d = open(av, "rb").read()
    a = 0x83541000 - 0x82D90000
    mem[a:a + len(d)] = d
    assert mem[off:off + 2] == bytes.fromhex("596a"), "the image has other bytes at 0x437b6fac: not firmware 3.20"
mem[off:off + 2] = bytes.fromhex(site)
open(path, "wb").write(mem)
PY
}
run() { qemu-arm "$poke" "$1" "$2" 0x82d90000 "$T/mem" > "$T/out" 2>&1; echo $?; }
differ() { cmp -l "$1" "$2" 2>/dev/null | wc -l; }

kind="synthetic memory"; [ -n "${AVCAM:-}" ] && kind="real 3.20 image"
echo "tool: $(sha256sum "$poke" | cut -c1-16)...  ($kind)"
mkmem "$T/mem" 596a; cp "$T/mem" "$T/orig"

rc=$(run check "$plan");   { [ "$rc" = 0 ] && grep -q '\[orig\]' "$T/out"; } && ok "check on stock: rc 0, [orig]" || bad "check on stock (rc $rc)"
[ "$(differ "$T/mem" "$T/orig")" = 0 ] && ok "check writes nothing" || bad "check wrote something"
rc=$(run apply "$plan");   { [ "$rc" = 0 ] && grep -q 'APPLIED 0x00000001 locations' "$T/out"; } && ok "apply: rc 0, APPLIED 1 location" || bad "apply (rc $rc)"
[ "$(differ "$T/mem" "$T/orig")" = 2 ] && ok "memory differs from stock in exactly 2 bytes" || bad "wrong number of changed bytes"
[ "$(python3 -c "d=open('$T/mem','rb').read();print(d[$OFF:$OFF+2].hex())")" = 0221 ] && ok "the site reads 0221" || bad "site does not read 0221"
rc=$(run apply "$plan");   [ "$rc" = 3 ] && ok "second apply refused (rc 3), nothing written" || bad "second apply (rc $rc)"
rc=$(run check "$plan");   { [ "$rc" = 0 ] && grep -q '\[new\]' "$T/out"; } && ok "check after apply: [new]" || bad "check after apply"
rc=$(run restore "$plan"); { [ "$rc" = 0 ] && grep -q 'RESTORED 0x00000001 locations' "$T/out"; } && ok "restore: rc 0, RESTORED" || bad "restore (rc $rc)"
[ "$(differ "$T/mem" "$T/orig")" = 0 ] && ok "memory byte-identical to stock after restore" || bad "restore left a difference"
rc=$(run restore "$plan"); [ "$rc" = 3 ] && ok "second restore refused (rc 3)" || bad "second restore (rc $rc)"

for spec in "0x437b6fae 596a 0221:two bytes later" "0x437b6faa 596a 0221:two bytes earlier" "0x437b6fac 596a0000 02210000:4 bytes at the site" \
            "0x43541000 0000 0101:start of the AV code image" "0x437b6fac 596a 0221 extra:bad line" "0x41000000 0000 0101:outside the AV region"; do
  printf 'w %s\n' "${spec%%:*}" > "$T/x.plan"
  rc=$(run apply "$T/x.plan")
  { [ "$rc" = 2 ] && [ "$(differ "$T/mem" "$T/orig")" = 0 ]; } && ok "refused (rc 2), nothing written: ${spec##*:}" || bad "not refused: ${spec##*:} (rc $rc)"
done

mkmem "$T/mem" 1234; cp "$T/mem" "$T/other"
rc=$(run apply "$plan");   { [ "$rc" = 3 ] && [ "$(differ "$T/mem" "$T/other")" = 0 ]; } && ok "unexpected bytes 1234: apply refused (rc 3), nothing written" || bad "apply over unexpected bytes (rc $rc)"
rc=$(run check "$plan");   { [ "$rc" = 0 ] && grep -q '\[OTHER\]' "$T/out"; } && ok "check reports [OTHER]" || bad "check [OTHER]"

if [ -n "${AVCAM:-}" ]; then
  mkmem "$T/mem" 596a
  python3 - "$T/mem" "$here/a7s_open_gate.py" <<'PY' && ok "the 5 firmware-identity hashes match the real 3.20 image" || bad "firmware-identity hashes differ"
import hashlib, re, sys
mem = open(sys.argv[1], "rb").read()
src = open(sys.argv[2], encoding="utf-8").read()
rows = re.findall(r"\(0x([0-9A-F]{8}), (\d+), \"([0-9a-f]{40})\"\)", src)
assert len(rows) == 5, rows
for va, skip, want in rows:
    phys = int(va, 16) + 0x40000000
    word = int(skip) * 4
    assert word == phys & ~3, (va, skip)
    got = hashlib.sha1(mem[word - 0x82D90000: word - 0x82D90000 + 64]).hexdigest()
    assert got == want, (va, got, want)
PY
else
  echo "  (skipped: the 5 firmware-identity hashes, set AVCAM to a 3.20 av-cam.bin to check them)"
fi
echo "$pass passed, $fail failed"
[ "$fail" = 0 ]
