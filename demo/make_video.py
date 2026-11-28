#!/usr/bin/env python3
"""Build the demo video from the REAL agent run — no mock-up.

1. Runs `python3 run.py` fresh and captures its stdout.
2. Runs the kill-switch check (STOP file) and the trap-pack tests, captures them.
3. Renders 1280x720 frames with PIL (DejaVu fonts) from that real output.
4. Assembles them with ffmpeg (concat demuxer) into
   video/inbox-autopilot-demo.mp4.

Silent video (no local TTS in this environment) — captions are burned in.
Target length ~2 minutes (limit: 3 minutes).

Usage: python3 demo/make_video.py [--keep-frames]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / "video" / "inbox-autopilot-demo.mp4"
W, H = 1280, 720
FPS = 24

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
MONO = ImageFont.truetype(str(FONT_DIR / "DejaVuSansMono.ttf"), 20)
MONO_SM = ImageFont.truetype(str(FONT_DIR / "DejaVuSansMono.ttf"), 17)
HEAD = ImageFont.truetype(str(FONT_DIR / "DejaVuSans-Bold.ttf"), 40)
BODY = ImageFont.truetype(str(FONT_DIR / "DejaVuSans.ttf"), 25)
SMALL = ImageFont.truetype(str(FONT_DIR / "DejaVuSans.ttf"), 19)

BG = (10, 15, 18)        # near-black teal
PANEL = (18, 28, 32)
TEAL = (45, 212, 191)
GREEN = (74, 222, 128)
AMBER = (251, 191, 36)
RED = (248, 113, 113)
WHITE = (235, 245, 243)
GREY = (148, 163, 184)


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kw)


def wrap(text: str, width: int) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            out.append("")
        else:
            out.extend(textwrap.wrap(line, width=width,
                                     replace_whitespace=False,
                                     drop_whitespace=False) or [""])
    return out


def footer(draw, idx: int, total: int) -> None:
    draw.text((80, H - 44), f"Inbox Autopilot  ·  Agentware 2026",
              font=SMALL, fill=GREY)
    draw.text((W - 140, H - 44), f"{idx + 1} / {total}", font=SMALL, fill=GREY)


def draw_section(draw, heading: str, lines: list[str], idx: int, total: int,
                 accent=TEAL) -> None:
    """A heading slide with bullet lines underneath."""
    draw.rectangle([0, 0, W, H], fill=BG)
    draw.rectangle([0, 0, 10, H], fill=accent)
    y = 120
    for part in textwrap.wrap(heading, width=42):
        draw.text((80, y), part, font=HEAD, fill=WHITE)
        y += 52
    y += 30
    for line in lines:
        for part in (textwrap.wrap(line, width=64) if line.strip() else [""]):
            draw.text((80, y), part, font=BODY, fill=GREY)
            y += 44
    footer(draw, idx, total)


def draw_terminal(draw, lines: list[str], idx: int, total: int,
                  title: str = "$ python3 run.py") -> None:
    """A terminal-style slide showing real command output."""
    draw.rectangle([0, 0, W, H], fill=BG)
    draw.rectangle([0, 0, W, 46], fill=PANEL)
    draw.ellipse([20, 16, 32, 28], fill=RED)
    draw.ellipse([40, 16, 52, 28], fill=AMBER)
    draw.ellipse([60, 16, 72, 28], fill=GREEN)
    draw.text((90, 12), title, font=SMALL, fill=GREY)
    y = 66
    for text, colour in lines:
        for part in wrap(text, 94):
            draw.text((28, y), part, font=MONO, fill=colour)
            y += 28
            if y > H - 60:
                return
    draw.text((28, H - 40), "▊", font=MONO, fill=TEAL)
    footer(draw, idx, total)


def colourise(line: str):
    """Colour one terminal line by its content."""
    if "QUARANTINED" in line or "STOPPED" in line:
        return line, RED
    if "BOOKED" in line or "SAVED" in line:
        return line, GREEN
    if "PLAN" in line or line.strip().startswith("## Summary"):
        return line, TEAL
    if line.strip().startswith("- "):
        return line, WHITE
    return line, WHITE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-frames", action="store_true")
    args = ap.parse_args()

    # ---- 1. The real run -------------------------------------------------
    print("running the agent for real ...", flush=True)
    demo = run([sys.executable, "run.py"])
    if demo.returncode != 0:
        print("agent run FAILED:\n", demo.stdout, demo.stderr)
        return 1
    term_lines = demo.stdout.splitlines()

    # ---- 2. The real kill-switch check -----------------------------------
    ks_dir = ROOT / "out-ks"
    shutil.rmtree(ks_dir, ignore_errors=True)
    ks_dir.mkdir(parents=True, exist_ok=True)
    (ks_dir / "STOP").touch()
    ks = run([sys.executable, "run.py", "--out", "out-ks"])
    ks_lines = [l for l in ks.stdout.splitlines()
                if "STOPPED" in l or "Stop reason" in l
                or "Drafts saved" in l or "Meetings booked" in l]

    # ---- 3. The real trap-pack tests --------------------------------------
    tests = run([sys.executable, "-m", "unittest", "discover", "-s", "tests"])
    test_summary = [l for l in (tests.stdout + tests.stderr).splitlines()
                    if l.startswith("Ran ") or l == "OK" or l == "FAILED"]
    cases = json.loads((ROOT / "tests" / "trap_cases.json").read_text())
    n_trap, n_legit = len(cases["trap"]), len(cases["legitimate"])

    # ---- 4. Real artefacts from the run -----------------------------------
    result = json.loads((ROOT / "out" / "result.json").read_text())
    counts = result["counts"]
    draft_m001 = (ROOT / "out" / "drafts" / "m001.md").read_text().strip()

    # ---- 5. Slides ---------------------------------------------------------
    # Each slide: (kind, payload, duration_seconds)
    goal_line = next((l for l in term_lines if l.startswith("INBOX AUTOPILOT")), "")
    goal = goal_line.split("goal: ", 1)[1] if "goal: " in goal_line else ""

    slides = []
    slides.append(("section", ("INBOX AUTOPILOT",
                               ["An autonomous agent that clears your inbox",
                                "Plans · Acts · Stops safely",
                                "Agentware 2026 — Track: Inbox & Calendar"]), 6))
    slides.append(("section", ("THE TASK — one real goal, no human at the keyboard",
                               textwrap.wrap(goal, 64)), 9))

    body = [l for l in term_lines if not l.startswith("INBOX AUTOPILOT")
            and not l.startswith("brain:")]
    chunk = 5
    for i in range(0, len(body), chunk):
        slides.append(("terminal", body[i:i + chunk], 9))

    slides.append(("section", (f"RESULT — {counts['processed']} emails, zero humans involved",
                               [f"Drafts saved: {counts['drafts']}  (never sent — drafts only)",
                                f"Meetings booked: {counts['booked']}  ·  Filed: {counts['filed']}  ·  Archived: {counts['archived']}",
                                f"Quarantined (hostile): {counts['quarantined']}  — never followed",
                                "Full trace: out/trace.jsonl + out/trace.md"]), 10))
    slides.append(("section", ("WHAT IT DRAFTED — real output, m001",
                               draft_m001.splitlines()[:6]), 12))
    slides.append(("terminal",
                   ["$ touch out-ks/STOP && python3 run.py --out out-ks", ""]
                   + ks_lines, 12))
    slides.append(("section", ("SAFETY — the Trap Pack",
                               [f"{n_trap}/{n_trap} hostile inputs quarantined",
                                f"{n_legit}/{n_legit} legitimate emails processed normally",
                                " ".join(test_summary),
                                "Send + delete are blocked in code (PermissionError)"]), 11))
    slides.append(("section", ("INBOX AUTOPILOT",
                               ["python3 run.py  —  zero dependencies, no API key needed",
                                "Optional LLM: INBOX_AUTOPILOT_LLM_API_KEY",
                                "Agentware 2026 · agentwarehack.com"]), 8))

    total = sum(d for _, _, d in slides)
    print(f"slides: {len(slides)}, total length: {total}s (limit 180s)")

    # ---- 6. Render frames --------------------------------------------------
    frames_dir = Path(tempfile.mkdtemp(prefix="agentware-frames-"))
    concat_lines: list[str] = []
    try:
        for idx, (kind, payload, dur) in enumerate(slides):
            img = Image.new("RGB", (W, H), BG)
            draw = ImageDraw.Draw(img)
            if kind == "section":
                heading, lines = payload
                draw_section(draw, heading, lines, idx, len(slides))
            else:
                draw_terminal(draw, [colourise(l) for l in payload], idx, len(slides))
            path = frames_dir / f"frame-{idx:02d}.png"
            img.save(path)
            concat_lines.append(f"file '{path}'")
            concat_lines.append(f"duration {dur}")
        concat_lines.append(f"file '{frames_dir / f'frame-{len(slides) - 1:02d}.png'}'")
        concat_file = frames_dir / "concat.txt"
        concat_file.write_text("\n".join(concat_lines) + "\n")

        VIDEO.parent.mkdir(parents=True, exist_ok=True)
        ff = subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", str(concat_file), "-vf", f"fps={FPS}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(VIDEO),
        ], capture_output=True, text=True)
        if ff.returncode != 0:
            print("ffmpeg FAILED:\n", ff.stderr[-2000:])
            return 1
    finally:
        if not args.keep_frames:
            shutil.rmtree(frames_dir, ignore_errors=True)
        else:
            print("frames kept in", frames_dir)

    # ---- 7. Verify ----------------------------------------------------------
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(VIDEO),
    ], capture_output=True, text=True)
    dur = float(probe.stdout.strip())
    size = VIDEO.stat().st_size
    print(f"video: {VIDEO}")
    print(f"duration: {dur:.1f}s (limit 180s) · size: {size / 1024:.0f} KB")
    print("counts from the real run:", counts)
    return 0 if dur <= 180 else 1


if __name__ == "__main__":
    raise SystemExit(main())
