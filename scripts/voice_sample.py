#!/usr/bin/env python3
"""Before/after narration sample for Histold, run on the laptop.

Takes the narration of a real stage (the newest one by default) and voices it
with the old settings (Kokoro am_michael at 0.95) and with the current config
(Chatterbox, falling back the same way production does). Both files land in
output/voice_samples/<stage>/ so you can play them side by side.

    .\\.venv\\Scripts\\python.exe scripts\\voice_sample.py
    .\\.venv\\Scripts\\python.exe scripts\\voice_sample.py --stage 20261130_023010_481082_short
    .\\.venv\\Scripts\\python.exe scripts\\voice_sample.py --exaggeration 0.75

Only the voice changes here. The new script wording shows up on the next
generated video, since it comes from the script prompt.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.config import Config, load_config  # noqa: E402
from src.tts import synthesize  # noqa: E402


def newest_stage(out_root: Path) -> Path:
    stages = sorted((p.parent for p in out_root.glob("*/state.json")), key=lambda p: p.name)
    for stage in reversed(stages):
        state = json.loads((stage / "state.json").read_text(encoding="utf-8"))
        if (state.get("script") or {}).get("segments"):
            return stage
    raise SystemExit(f"No stage with a script under {out_root}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", help="stage folder name under output/ (default: newest)")
    parser.add_argument("--text-file", help="voice this narration instead of the stage's own script "
                        "(e.g. scripts/samples/carver_storyteller.txt, the same story rewritten as a storyteller)")
    parser.add_argument("--exaggeration", type=float, help="override tts.chatterbox_exaggeration")
    parser.add_argument("--cfg-weight", type=float, help="override tts.chatterbox_cfg_weight")
    args = parser.parse_args()

    cfg = load_config()
    out_root = ROOT / cfg.get("output.dir", "output")
    stage = out_root / args.stage if args.stage else newest_stage(out_root)
    state = json.loads((stage / "state.json").read_text(encoding="utf-8"))
    text = " ".join(s["narration"].strip() for s in state["script"]["segments"]).strip()
    dest = out_root / "voice_samples" / stage.name
    story = Path(args.text_file).read_text(encoding="utf-8").strip() if args.text_file else ""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "narration.txt").write_text(text, encoding="utf-8")

    before = copy.deepcopy(cfg.raw)
    before.setdefault("tts", {}).update(provider="kokoro", kokoro_voice="am_michael", kokoro_speed=0.95)
    after = copy.deepcopy(cfg.raw)
    if args.exaggeration is not None:
        after["tts"]["chatterbox_exaggeration"] = args.exaggeration
    if args.cfg_weight is not None:
        after["tts"]["chatterbox_cfg_weight"] = args.cfg_weight

    runs = [("before", before, text), ("after", after, text)]
    if story:
        (dest / "story.txt").write_text(story, encoding="utf-8")
        runs.append(("after_story", after, story))
    for label, data, words in runs:
        print(f"Voicing {label} ...", flush=True)
        vo = synthesize(Config(data), words, dest / f"{label}.mp3")
        n = len(words.split())
        print(f"  {label}: {vo.provider}, {vo.duration:.1f}s, {n} words, {n / vo.duration * 60:.0f} wpm")
    print(f"\nSamples in {dest}")


if __name__ == "__main__":
    main()
