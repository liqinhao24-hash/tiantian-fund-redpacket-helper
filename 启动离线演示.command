#!/bin/zsh
set -eu
cd "${0:A:h}"
if ! python3 -B -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo '请先安装 Python 3.10 或更高版本。'
    exit 1
fi
exec python3 -B server.py --open
