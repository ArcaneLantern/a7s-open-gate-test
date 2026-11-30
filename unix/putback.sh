#!/bin/sh
# A7S open gate kit 0.1 - putback. Puts the camera's original 2 bytes back (stage 1 off). ILCE-7S, firmware 3.20 only.
KITVER=0.1
ACTION=putback
here="$(cd "$(dirname "$0")/.." && pwd)"
printf '\033]0;A7S open gate kit %s - %s\007' "$KITVER" "$ACTION"
echo "======================================================================"
echo " A7S open gate kit $KITVER  -  $ACTION"
echo " Puts the camera's original 2 bytes back (stage 1 off). ILCE-7S, firmware 3.20 only."
echo "======================================================================"
PY=python3
command -v python3 >/dev/null 2>&1 || PY=python
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "Python 3 was not found. Install it and run this again."
  exit 1
fi
if [ -z "${A7S_HOST:-}" ]; then
  printf 'Camera IP address (shown on the Tweak Developer tab, e.g. 192.168.1.50): '
  read -r A7S_HOST
fi
"$PY" "$here/a7s_open_gate.py" "$ACTION" --host "$A7S_HOST"
rc=$?
echo
echo "($ACTION finished, kit $KITVER)"
exit $rc
