#!/usr/bin/env bash
# Download the benchmark inputs (not committed): open fonts for synthetic bills and
# 40 real receipts from the public ICDAR-2019 SROIE dataset (research use).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p fonts
for f in "ofl/caveat/Caveat%5Bwght%5D.ttf caveat.ttf" "ofl/kalam/Kalam-Regular.ttf kalam.ttf" \
         "ofl/courierprime/CourierPrime-Regular.ttf courier.ttf" "ofl/shadowsintolight/ShadowsIntoLight.ttf shadows.ttf"; do
  set -- $f; curl -sfL -o "fonts/$2" "https://raw.githubusercontent.com/google/fonts/main/$1"
done
if [ ! -d sroie ]; then
  git clone --depth 1 --filter=blob:none --no-checkout https://github.com/zzzDavid/ICDAR-2019-SROIE sroie
  files=$(for i in $(seq 0 15 599); do printf "data/img/%03d.jpg data/key/%03d.json data/box/%03d.csv " $i $i $i; done)
  git -C sroie checkout HEAD -- $files
fi
echo "Fonts and 40 SROIE receipts ready."
