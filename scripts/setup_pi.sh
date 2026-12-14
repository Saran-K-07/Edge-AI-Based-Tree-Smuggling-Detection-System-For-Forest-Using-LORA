#!/usr/bin/env bash
# Install edge node dependencies on Raspberry Pi OS (Bookworm).
set -euo pipefail

sudo apt-get update
sudo apt-get install -y python3-venv python3-pip libopenjp2-7 libatlas-base-dev \
  || sudo apt-get install -y python3-venv python3-pip libopenjp2-7 python3-numpy

python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -f config.yaml ]; then
  cp config.example.yaml config.yaml
  echo "created config.yaml - tune thresholds and set webhook if needed"
fi

echo
echo "Next steps:"
echo "  1. sudo raspi-config -> Interface -> Camera: enable (if using a CSI camera)"
echo "  2. Wire the Ra-02, SW-18010P and KY-037 (docs/HARDWARE.md)"
echo "  3. Flash firmware/pico_base to the Pico and set PHONE_NUMBERS"
echo "  4. Run:  source .venv/bin/activate && python -m src.node"
