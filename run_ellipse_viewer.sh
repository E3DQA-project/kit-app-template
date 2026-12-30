#!/usr/bin/env bash
# Run this checkout against an existing Kit package without relinking its extensions.
set -euo pipefail
cd "$(dirname "$0")"
release=${KIT_RELEASE:-"$PWD/_build/linux-x86_64/release"}
if [[ ! -x "$release/kit/kit" || ! -d "$release/extscache" ]]; then
    echo "Set KIT_RELEASE to an existing linux-x86_64/release directory." >&2
    exit 1
fi
exec "$release/kit/kit" "$PWD/source/apps/nycu.e3dqa_scene_viewer.kit" \
    --ext-folder "$PWD/source/extensions" --ext-folder "$release/extscache" \
    --/app/extensions/registryEnabled=0 --/app/extensions/generateVersionLock=0 \
    --/app/window/width=1600 --/app/window/height=900 "$@"
