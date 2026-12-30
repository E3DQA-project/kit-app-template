#!/usr/bin/env bash
# Launch the isolated onboarding and practice rehearsal on a built Linux MOS checkout.
set -eu
cd "$(dirname "$0")"
font=${PILOT_FONT:-/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc}
[[ -r "$font" ]] || { echo "Set PILOT_FONT to a CJK font file." >&2; exit 1; }
# On this workstation use only the mounted local SSD. An explicitly empty value opts out.
if [[ ! -v PILOT_SSD_DIR && -n ${USER:-} ]] && mountpoint -q /mnt/gen5_SSD && [[ -w "/mnt/gen5_SSD/$USER" ]]; then
    export PILOT_SSD_DIR="/mnt/gen5_SSD/$USER/.cache"
fi
regions=$(mktemp)
trap 'rm -f "$regions"' EXIT
# Traditional Chinese characters for instructions and participant input.
python3 - "$regions" <<'PY'
from pathlib import Path
import sys
chars = ''.join(chr(i) for i in range(0x4e00, 0xa000))
Path(sys.argv[1]).write_text('，。／、：「」？（）' + chars.encode('big5', 'ignore').decode('big5'), encoding='utf8')
PY
_build/linux-x86_64/release/nycu.mos_app.kit.sh --enable omni.volume --/app/window/width=960 --/app/window/height=640 "$@" \
    --/exts/nycu.mos_app_extension/pilot=true \
    "--/app/font/customFontPath=$font" "--/app/font/customRegionFiles=[$regions]" \
    --/app/font/overresolutionSize=48
