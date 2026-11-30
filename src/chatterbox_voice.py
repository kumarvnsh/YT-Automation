"""Chatterbox narration worker for Histold.

Runs inside the separate Chatterbox venv (torch + chatterbox-tts), the same one
Shotsnip commentary uses, so it is started by file path and imports nothing from
the rest of the package:

    python src/chatterbox_voice.py request.json

request: {"text", "output" (wav path), "exaggeration", "cfg_weight", "seed"}
Uses Chatterbox's built-in voice only; never clones a real person's voice.

Chatterbox stops after roughly 40 seconds of speech per call and drifts on very
long inputs, so the script is spoken a few sentences at a time and stitched.
"""
from __future__ import annotations

import json
import re
import sys

MAX_CHARS = 220
GAP_SECONDS = 0.12


def chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Group whole sentences into pieces of at most `limit` characters."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if s]
    out: list[str] = []
    for sentence in sentences:
        if out and len(out[-1]) + 1 + len(sentence) <= limit:
            out[-1] += " " + sentence
        else:
            out.append(sentence)
    return out


def main(request_path: str) -> None:
    import torch
    import torchaudio
    from chatterbox.tts import ChatterboxTTS

    with open(request_path, encoding="utf-8") as fh:
        request = json.load(fh)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(int(request.get("seed", 7)))
    model = ChatterboxTTS.from_pretrained(device=device)
    gap = torch.zeros(1, int(model.sr * GAP_SECONDS))
    pieces = []
    for piece in chunks(request["text"]):
        wav = model.generate(piece, exaggeration=float(request.get("exaggeration", 0.5)),
                             cfg_weight=float(request.get("cfg_weight", 0.5))).cpu()
        if wav.numel() == 0 or not torch.isfinite(wav).all():
            raise SystemExit("Chatterbox returned empty or invalid audio")
        pieces += [wav, gap]
    if not pieces:
        raise SystemExit("Nothing to speak")
    torchaudio.save(request["output"], torch.cat(pieces[:-1], dim=1), model.sr)
    print(json.dumps({"device": device, "sample_rate": model.sr, "chunks": len(pieces) // 2}))


if __name__ == "__main__":
    main(sys.argv[1])
