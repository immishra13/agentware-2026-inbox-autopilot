#!/usr/bin/env bash
# One-command demo for Inbox Autopilot:
#   1. runs the agent on the sample data (real run, real output)
#   2. runs the trap-pack + guardrail tests
#   3. builds the demo video from that real output
set -e
cd "$(dirname "$0")/.."
echo "== 1. agent run =="
python3 run.py
echo
echo "== 2. tests =="
python3 -m unittest discover -s tests
echo
echo "== 3. video =="
python3 demo/make_video.py
echo
echo "Demo done. Video: video/inbox-autopilot-demo.mp4"
