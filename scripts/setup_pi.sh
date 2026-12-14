#!/usr/bin/env bash
# Install gateway dependencies on Raspberry Pi OS (Bookworm).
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
  echo "created config.yaml - add your phone numbers and tune thresholds"
fi

echo
echo "Next steps:"
echo "  1. sudo raspi-config  -> Interface -> Serial Port"
echo "       login shell over serial: NO"
echo "       serial hardware: YES"
echo "  2. Add your phone numbers to config.yaml"
echo "  3. Run:  source .venv/bin/activate && python -m src.gateway"
