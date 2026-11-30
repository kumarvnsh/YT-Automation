"""Chatterbox narration worker for Histold.

Runs inside the separate Chatterbox venv (torch + chatterbox-tts), the same one
Shotsnip commentary uses, so it is started by file path and imports nothing from
the rest of the package:

    python src/chatterbox_voice.py request.json

request: {"text", "output" (wav path), "exaggeration", "cfg_weight", "seed",
          "reference" (optional wav of a voice you have the rights to)}

A storyteller does not read every line the same way. The script is spoken one
sentence (or short sentence group) at a time so each line gets its own delivery:
setup lines stay calm, short reveal lines and questions get more intensity, and
the silence before a reveal or after a question is longer than between ordinary
sentences. A single long Chatterbox call cannot do that, and it also stops after
about 40 seconds of speech.
"""
from __future__ import annotations

import json
import re
import sys

MAX_CHARS = 220
SHORT_WORDS = 7          # a line this short is a beat: a reveal, a turn, a punch
PAUSE = 0.22             # between ordinary sentences
PAUSE_AFTER_QUESTION = 0.5
PAUSE_BEFORE_BEAT = 0.4  # the held breath before a short line that follows a long one
PAUSE_AFTER_BEAT = 0.3


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if s]


def chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Group whole sentences into pieces of at most `limit` characters."""
    out: list[str] = []
    for sentence in sentences(text):
        if out and len(out[-1]) + 1 + len(sentence) <= limit:
            out[-1] += " " + sentence
        else:
            out.append(sentence)
    return out


def _words(line: str) -> int:
    return len(line.split())


def plan(text: str, base: float) -> list[dict]:
    """One entry per spoken line: its text, intensity and the silence after it.

    Fragments of one or two words are joined to the previous line, because
    Chatterbox garbles very short inputs.
    """
    lines: list[str] = []
    for sentence in sentences(text):
        if lines and _words(sentence) <= 2 and len(lines[-1]) < MAX_CHARS:
            lines[-1] += " " + sentence
        else:
            lines.append(sentence)
    steps = []
    for i, line in enumerate(lines):
        beat = _words(line) <= SHORT_WORDS or line.endswith(("?", "!"))
        intensity = base + 0.15 if beat else base - 0.05
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if line.endswith("?"):
            pause = PAUSE_AFTER_QUESTION
        elif nxt and _words(nxt) <= SHORT_WORDS and not beat:
            pause = PAUSE_BEFORE_BEAT
        elif beat:
            pause = PAUSE_AFTER_BEAT
        else:
            pause = PAUSE
        steps.append({"text": line, "exaggeration": round(min(0.85, max(0.3, intensity)), 2),
                      "pause": pause if nxt else 0.0})
    return steps


def trim(wav, sr: int, threshold: float = 0.01, margin: float = 0.04):
    """Cut each line's own leading/trailing silence so the planned pauses are the pauses."""
    loud = (wav.abs() > threshold).nonzero()
    if not len(loud):
        return wav
    pad = int(sr * margin)
    return wav[:, max(0, int(loud[0, -1]) - pad): int(loud[-1, -1]) + pad]


def main(request_path: str) -> None:
    import torch
    import torchaudio
    from chatterbox.tts import ChatterboxTTS

    with open(request_path, encoding="utf-8") as fh:
        request = json.load(fh)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(int(request.get("seed", 7)))
    model = ChatterboxTTS.from_pretrained(device=device)
    reference = request.get("reference") or None
    if reference:
        model.prepare_conditionals(reference, exaggeration=float(request.get("exaggeration", 0.5)))
    pieces = []
    steps = plan(request["text"], float(request.get("exaggeration", 0.5)))
    for step in steps:
        wav = model.generate(step["text"], exaggeration=step["exaggeration"],
                             cfg_weight=float(request.get("cfg_weight", 0.5))).cpu()
        if wav.numel() == 0 or not torch.isfinite(wav).all():
            raise SystemExit("Chatterbox returned empty or invalid audio")
        pieces.append(trim(wav, model.sr))
        if step["pause"]:
            pieces.append(torch.zeros(1, int(model.sr * step["pause"])))
    if not pieces:
        raise SystemExit("Nothing to speak")
    torchaudio.save(request["output"], torch.cat(pieces, dim=1), model.sr)
    print(json.dumps({"device": device, "sample_rate": model.sr, "lines": len(steps)}))


if __name__ == "__main__":
    main(sys.argv[1])
