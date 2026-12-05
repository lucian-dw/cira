"""Compatibility entrypoint; use build_desktop.py for all native platforms."""
import sys

from build_desktop import main

if __name__ == "__main__":
    if sys.platform != "darwin":
        raise SystemExit("build_macos_app.py requires macOS; use scripts/build_desktop.py on Windows or Linux")
    main()
