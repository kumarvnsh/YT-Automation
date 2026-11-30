"""Text-to-speech voiceover generation.

Histold uses expressive local Chatterbox (forced-aligned), then CPU Kokoro with
native token timing, then Edge as the last fallback.
ElevenLabs / OpenAI are optional providers.
Estimated timings remain available for legacy jobs; strict production requires
measured boundaries, optionally obtained through configured transcription.

Returns a `Voiceover` with the audio file path, total duration, and a list of
WordTiming(word, start, end) in seconds.
"""
from __future__ import annotations
from .studio_events import call as studio_call, record_response as studio_response, stream_call as studio_stream

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Config, env


@dataclass
class WordTiming:
    word: str
    start: float  # seconds
    end: float    # seconds


@dataclass
class Voiceover:
    audio_path: Path
    duration: float
    words: list[WordTiming]
    timing_source: str = "estimated"
    provider: str = ""           # TTS engine actually used (Kokoro can fall back to Edge)


def _ffprobe_duration(path: Path) -> float:
    import subprocess

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


# --------------------------------------------------------------------------- #
# edge-tts (free, with word boundaries)
# --------------------------------------------------------------------------- #
async def _edge_synthesize(text: str, voice: str, rate: str, out_path: Path) -> list[WordTiming]:
    import edge_tts

    # edge-tts >= 7 defaults to SentenceBoundary; force word-level for captions.
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate, boundary="WordBoundary")
    words: list[WordTiming] = []
    with open(out_path, "wb") as fh:
        async for chunk in communicate.stream():
            ctype = chunk["type"]
            if ctype == "audio":
                fh.write(chunk["data"])
            elif ctype == "WordBoundary":
                start = chunk["offset"] / 1e7  # 100-ns ticks -> seconds
                dur = chunk["duration"] / 1e7
                words.append(WordTiming(chunk["text"], start, start + dur))
    return words


def _synthesize_edge(cfg: Config, text: str, out_path: Path) -> Voiceover:
    voice = cfg.get("tts.edge_voice", "en-US-GuyNeural")
    rate = cfg.get("tts.edge_rate", "+0%")
    words = asyncio.run(_edge_synthesize(text, voice, rate, out_path))
    duration = _ffprobe_duration(out_path)
    # If boundaries came back sentence-level (or empty), refine to word-level
    # by evenly distributing within the spoken span so captions stay readable.
    timing_source = "native"
    if len(words) < max(1, len(text.split()) // 6):
        timing_source = "estimated"
        words = _refine_to_words(text, words, duration)
    return Voiceover(out_path, duration, words, timing_source)


def _refine_to_words(text: str, coarse: list[WordTiming], duration: float) -> list[WordTiming]:
    """Turn sparse/sentence boundaries into per-word timings via even spacing."""
    all_words = text.split()
    if not all_words:
        return coarse
    if not coarse:
        return _estimate_word_timings(text, duration)
    # Spread each coarse chunk's window across the words it likely contains.
    # Simpler robust approach: even split across the full duration.
    return _estimate_word_timings(text, duration)


# --------------------------------------------------------------------------- #
# ElevenLabs (premium, optional)
# --------------------------------------------------------------------------- #
def _synthesize_elevenlabs(cfg: Config, text: str, out_path: Path) -> Voiceover:
    import requests

    api_key = env("ELEVENLABS_API_KEY")
    voice_id = cfg.get("tts.elevenlabs_voice_id")
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    resp = studio_call('elevenlabs', 'speech', 'eleven_multilingual_v2', requests.post,
        url,
        headers={"xi-api-key": api_key, "Content-Type": "application/json"},
        json={"text": text, "model_id": "eleven_multilingual_v2"},
        timeout=120,
    )
    resp.raise_for_status()
    out_path.write_bytes(resp.content)
    duration = _ffprobe_duration(out_path)
    return Voiceover(out_path, duration, _estimate_word_timings(text, duration))


# --------------------------------------------------------------------------- #
# OpenAI TTS (optional)
# --------------------------------------------------------------------------- #
def _synthesize_openai(cfg: Config, text: str, out_path: Path) -> Voiceover:
    from openai import OpenAI

    client = OpenAI(api_key=env("OPENAI_API_KEY"))
    voice = cfg.get("tts.openai_voice", "onyx")
    with studio_stream('openai', 'speech', 'tts-1', client.audio.speech.with_streaming_response.create,
        model="tts-1", voice=voice, input=text,
    ) as response:
        response.stream_to_file(str(out_path))
    studio_response('openai', 'speech', 'tts-1', response)
    duration = _ffprobe_duration(out_path)
    return Voiceover(out_path, duration, _estimate_word_timings(text, duration))


def _estimate_word_timings(text: str, duration: float) -> list[WordTiming]:
    """Even split fallback when the provider gives no word boundaries."""
    words = text.split()
    if not words:
        return []
    per = duration / len(words)
    return [WordTiming(w, i * per, (i + 1) * per) for i, w in enumerate(words)]


def _synthesize_kokoro(cfg: Config, text: str, out_path: Path) -> Voiceover:
    """Keep model dependencies and CPU work in a bounded, isolated worker."""
    with tempfile.TemporaryDirectory(prefix="histold-kokoro-") as scratch:
        request = Path(scratch) / "request.json"
        result = Path(scratch) / "result.json"
        request.write_text(json.dumps({
            "text": text, "output": str(out_path.resolve()),
            "voice": cfg.get("tts.kokoro_voice", "am_michael"),
            "speed": cfg.get("tts.kokoro_speed", 0.95),
        }), encoding="utf-8")
        subprocess.run([
            os.environ.get("KOKORO_PYTHON", sys.executable), "-m", "src.kokoro_voice",
            str(request), str(result),
        ], cwd=Path(__file__).resolve().parent.parent, check=True,
            timeout=float(cfg.get("tts.kokoro_timeout", 300)))
        data = json.loads(result.read_text(encoding="utf-8"))
    return Voiceover(out_path, _ffprobe_duration(out_path),
                     [WordTiming(**w) for w in data["words"]], "native")


def _reference(cfg: Config) -> str:
    """Optional storyteller reference clip; only a voice you own or licensed."""
    ref = cfg.get("tts.chatterbox_reference")
    return str(Path(ref).resolve()) if ref and Path(ref).is_file() else ""


def _synthesize_chatterbox(cfg: Config, text: str, out_path: Path) -> Voiceover:
    """Expressive local narration in the Chatterbox venv, timed by forced alignment.

    Chatterbox gives no word timing, so the script is force-aligned to the audio.
    The aligner rejects audio that skipped or garbled words, which is what sends a
    bad take down to Kokoro instead of onto the channel.
    """
    worker = Path(__file__).with_name("chatterbox_voice.py")
    with tempfile.TemporaryDirectory(prefix="histold-chatterbox-") as scratch:
        request = Path(scratch) / "request.json"
        wav = Path(scratch) / "voice.wav"
        request.write_text(json.dumps({
            "text": text, "output": str(wav),
            "exaggeration": cfg.get("tts.chatterbox_exaggeration", 0.55),
            "cfg_weight": cfg.get("tts.chatterbox_cfg_weight", 0.3),
            "seed": cfg.get("tts.chatterbox_seed", 7),
            "reference": _reference(cfg),
        }), encoding="utf-8")
        child_env = {**os.environ, "TEMP": scratch, "TMP": scratch}
        # The Chatterbox weights live in their own cache; the publisher's HF_HOME
        # points elsewhere and would trigger a fresh multi-GB download.
        hf_home = cfg.get("tts.chatterbox_hf_home")
        if hf_home and Path(hf_home).is_dir():
            child_env["HF_HOME"] = str(hf_home)
        subprocess.run([
            os.environ.get("CHATTERBOX_PYTHON") or cfg.get("tts.chatterbox_python") or sys.executable,
            str(worker), str(request),
        ], check=True, timeout=float(cfg.get("tts.chatterbox_timeout", 900)), env=child_env)
        # Trim dead air at both ends and match Kokoro's loudness.
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav), "-af",
                        "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                        "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                        "loudnorm=I=-16:TP=-1.5:LRA=11",
                        "-ar", "24000", str(out_path)], check=True, timeout=120)
    duration = _ffprobe_duration(out_path)
    duration = _cap_pace(cfg, text, out_path, duration)
    rough = Voiceover(out_path, duration, _estimate_word_timings(text, duration), "estimated")
    return _align_local(cfg, rough, text)


def _cap_pace(cfg: Config, text: str, path: Path, duration: float) -> float:
    """Slow a take that races past tts.max_words_per_minute (pitch is kept).

    Expressive Chatterbox settings speed speech up; Shorts are written for about
    150 words a minute, so a 220 wpm take sounds rushed and runs short.
    """
    limit = float(cfg.get("tts.max_words_per_minute", 0) or 0)
    words = len(text.split())
    if not limit or duration <= 0 or words / duration * 60 <= limit:
        return duration
    tempo = max(0.75, limit / (words / duration * 60))
    slowed = path.with_name(path.stem + ".paced" + path.suffix)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                    "-af", f"atempo={tempo:.3f}", "-ar", "24000", str(slowed)], check=True, timeout=120)
    os.replace(slowed, path)
    return _ffprobe_duration(path)


def _checked(cfg: Config, text: str, voiceover: Voiceover) -> Voiceover:
    from .alignment import build_storyboard
    build_storyboard([{"narration": text}], voiceover.words,
                     voiceover.duration, 30, voiceover.timing_source, strict=True)
    return voiceover


def synthesize(cfg: Config, text: str, out_path: Path) -> Voiceover:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    provider = cfg.get("tts.provider", "edge")
    voiceover = None
    if provider == "chatterbox":
        try:
            voiceover = _checked(cfg, text, _synthesize_chatterbox(cfg, text, out_path))
        except Exception as exc:
            print(f"  ! Chatterbox unavailable or invalid ({type(exc).__name__}); using Kokoro voiceover.")
            provider = "kokoro"
    if voiceover is None and provider == "kokoro":
        try:
            voiceover = _checked(cfg, text, _synthesize_kokoro(cfg, text, out_path))
        except Exception as exc:
            print(f"  ! Kokoro unavailable or invalid ({type(exc).__name__}); using Edge voiceover.")
            voiceover = _synthesize_edge(cfg, text, out_path)
            provider = "edge"
    elif voiceover is None and provider == "edge":
        voiceover = _synthesize_edge(cfg, text, out_path)
    elif voiceover is None and provider == "elevenlabs":
        voiceover = _synthesize_elevenlabs(cfg, text, out_path)
    elif voiceover is None and provider == "openai":
        voiceover = _synthesize_openai(cfg, text, out_path)
    elif voiceover is None:
        raise ValueError(f"Unknown tts.provider: {provider}")
    strict = cfg.get("production.strict_timing", False)
    aligner = cfg.get("tts.alignment_provider", "")
    if voiceover.timing_source == "estimated" and aligner in ALIGNERS:
        voiceover = align_voiceover(voiceover, cfg, text)
    if strict:
        from .alignment import build_storyboard
        try:
            build_storyboard([{"narration": text}], voiceover.words, voiceover.duration,
                             30, voiceover.timing_source, strict=True)
        except ValueError:
            if aligner not in ALIGNERS or voiceover.timing_source == "forced_aligned":
                raise
            voiceover = align_voiceover(voiceover, cfg, text)
            build_storyboard([{"narration": text}], voiceover.words, voiceover.duration,
                             30, voiceover.timing_source, strict=True)
    voiceover.provider = provider
    return voiceover


ALIGNERS = ("local", "openai")


def align_voiceover(voiceover: Voiceover, cfg: Config | None = None, text: str = "") -> Voiceover:
    """Measured word timing for existing narration audio.

    `local` force-aligns the known script on CPU (no API cost); if that worker
    fails and an OpenAI key exists, Whisper transcription is tried instead.
    """
    if cfg is not None and cfg.get("tts.alignment_provider", "") == "local":
        try:
            return _align_local(cfg, voiceover, text)
        except Exception as exc:
            if not env("OPENAI_API_KEY"):
                raise
            print(f"  ! local alignment failed ({type(exc).__name__}: {exc}); trying OpenAI Whisper")
    return _align_openai(voiceover)


def _align_local(cfg: Config, voiceover: Voiceover, text: str) -> Voiceover:
    if not text.strip():
        raise ValueError("Local alignment needs the narration text")
    with tempfile.TemporaryDirectory(prefix="histold-align-") as scratch:
        request = Path(scratch) / "request.json"
        result = Path(scratch) / "result.json"
        request.write_text(json.dumps({"text": text, "audio": str(voiceover.audio_path.resolve())}),
                           encoding="utf-8")
        child_env = dict(os.environ)
        # Use the cache that already holds the wav2vec2 model, not the publisher's
        # empty TORCH_HOME, so alignment never depends on a live download.
        torch_home = cfg.get("tts.alignment_torch_home")
        if torch_home and Path(torch_home).is_dir():
            child_env["TORCH_HOME"] = str(torch_home)
        subprocess.run([
            os.environ.get("KOKORO_PYTHON", sys.executable), "-m", "src.forced_align",
            str(request), str(result),
        ], cwd=Path(__file__).resolve().parent.parent, check=True, env=child_env,
            timeout=float(cfg.get("tts.alignment_timeout", 300)))
        data = json.loads(result.read_text(encoding="utf-8"))
    words = [WordTiming(w["word"], w["start"], w["end"]) for w in data["words"]]
    return Voiceover(voiceover.audio_path, voiceover.duration, words, "forced_aligned", voiceover.provider)


def _align_openai(voiceover: Voiceover) -> Voiceover:
    """Obtain measured ASR word timestamps; text agreement is validated downstream.

    OpenAI documents word timestamps for whisper-1 + verbose_json:
    https://developers.openai.com/api/docs/guides/speech-to-text
    This is transcription alignment, not proof that every scripted word was spoken.
    """
    from openai import OpenAI
    client = OpenAI(api_key=env("OPENAI_API_KEY"))
    with voiceover.audio_path.open("rb") as audio:
        transcript = studio_call('openai', 'alignment', 'whisper-1', client.audio.transcriptions.create,
            model="whisper-1", file=audio, response_format="verbose_json",
            timestamp_granularities=["word"],
        )
    words = [WordTiming(w.word, w.start, w.end) for w in (transcript.words or [])]
    if not words:
        raise ValueError("OpenAI alignment returned no measured word timestamps")
    return Voiceover(voiceover.audio_path, voiceover.duration, words, "forced_aligned")
