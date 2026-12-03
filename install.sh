#!/usr/bin/env bash
# install.sh: copy these skills, commands and command-line tools into a Claude Code setup.
#
# Hooks are off unless you name them, and the cleanup hooks only report unless you add --reap.
# Anything of yours that is in the way is moved to a backup, and ./uninstall.sh puts it back.
# ./install.sh --help lists the options. ./install.sh --dry-run prints the plan and changes nothing.
set -euo pipefail
exec python3 -I "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/tools/installer.py" install "$@"
