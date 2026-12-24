#!/usr/bin/env bash
set -euo pipefail

script_dir="$( cd "$( dirname "$(realpath "${BASH_SOURCE[0]}")" )" >/dev/null 2>&1 && pwd )"

mkdir -p ~/Applications
osacompile -o ~/Applications/GarminClip.app -e "do shell script \"$script_dir/upload_from_clipboard.sh\""
