#!/bin/sh
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)" || exit 1
sh scripts/desktop_launcher.sh "$@"
result=$?
if [ "$result" -ne 0 ] && [ -t 0 ]; then printf '\nPress Enter to close.'; read -r reply; fi
exit "$result"
