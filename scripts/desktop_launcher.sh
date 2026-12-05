#!/bin/sh
# Bootstrap only from official Astral binaries; never execute a downloaded shell script.
set -eu
desktop_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$desktop_root"
for desktop_python in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3.13 python3.12 python3.11 python; do
  if command -v "$desktop_python" >/dev/null 2>&1 && "$desktop_python" -c 'import sys, ensurepip; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
    exec "$desktop_python" scripts/desktop_launcher.py "$@"
  fi
done
desktop_uv=$(command -v uv || true)
if [ -z "$desktop_uv" ]; then
  desktop_uv="$desktop_root/.cira-tools/uv"
  if [ ! -x "$desktop_uv" ]; then
    case "$(uname -m)" in
      x86_64|amd64) desktop_arch=x86_64 ;;
      arm64|aarch64) desktop_arch=aarch64 ;;
      *) printf '%s\n' 'Automatic setup supports x86_64 and arm64. Install Python 3.11+ with pip, then reopen this launcher.' >&2; exit 1 ;;
    esac
    case "$(uname -s)" in
      Darwin) desktop_target="$desktop_arch-apple-darwin" ;;
      Linux) desktop_target="$desktop_arch-unknown-linux-gnu" ;;
      *) printf '%s\n' 'Use Windows.cmd on Windows.' >&2; exit 1 ;;
    esac
    mkdir -p "$desktop_root/.cira-tools"
    desktop_temp=$(mktemp -d "$desktop_root/.cira-tools/download.XXXXXX")
    trap 'rm -rf "$desktop_temp"' EXIT HUP INT TERM
    desktop_url="https://github.com/astral-sh/uv/releases/latest/download/uv-$desktop_target.tar.gz"
    printf '%s\n' 'Downloading the official uv launcher to prepare Python automatically...'
    if command -v curl >/dev/null 2>&1; then
      curl --fail --location --proto '=https' --tlsv1.2 "$desktop_url" -o "$desktop_temp/uv.tar.gz"
    elif command -v wget >/dev/null 2>&1; then
      wget --https-only "$desktop_url" -O "$desktop_temp/uv.tar.gz"
    else
      printf '%s\n' 'Automatic setup needs curl or wget. Install Python 3.11+ from python.org, then reopen this launcher.' >&2
      exit 1
    fi
    tar -xzf "$desktop_temp/uv.tar.gz" -C "$desktop_temp"
    cp "$desktop_temp/uv-$desktop_target/uv" "$desktop_uv"
    chmod +x "$desktop_uv"
    rm -rf "$desktop_temp"
    trap - EXIT HUP INT TERM
  fi
fi
export CIRA_UV="$desktop_uv"
export UV_PYTHON_INSTALL_DIR="$desktop_root/.cira-tools/python"
export UV_PYTHON_BIN_DIR="$desktop_root/.cira-tools/bin"
export UV_CACHE_DIR="$desktop_root/.cira-tools/cache"
"$desktop_uv" python install 3.12
desktop_python=$("$desktop_uv" python find --managed-python 3.12)
exec "$desktop_python" scripts/desktop_launcher.py "$@"
