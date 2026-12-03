#!/usr/bin/env bash
# uninstall.sh: remove what install.sh placed, restore what it moved aside, and take its hooks out
# of settings.json. A file you edited since is left where it is. --dry-run changes nothing.
set -euo pipefail
exec python3 -I "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/tools/installer.py" uninstall "$@"
