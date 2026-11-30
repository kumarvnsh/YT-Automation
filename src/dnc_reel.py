"""Debug and Chill reels in a coding style: an editor that types itself while Histold's narrator talks.

Each slide becomes one scene: the label is typed as a comment, the headline is typed with a moving caret,
the body fades in word by word and the snippet is typed with syntax colours. Word captions follow the
voice, like Histold's Shorts. Audio is Histold's voice chain (Chatterbox, then Kokoro, then Edge) with the
same background music bed and volume, plus soft keyboard clicks while text is typed.

Frames are rendered the way Histold renders its motion scenes: every CSS animation is paused and
seeked to each frame's time, so the video never depends on how fast the laptop is.
"""
from __future__ import annotations

import math
import random
import shutil
import struct
import subprocess
import wave
from html import escape
from pathlib import Path

from . import dnc_code
from .config import Config, base_dir

W, H = 1080, 1920
FPS = 30
LEAD = 0.25            # the scene settles before the narrator starts
TAIL = 0.45            # and holds a moment after
OUTRO_SECONDS = 3.2
SAFE_TOP, WINDOW_BOTTOM = 230, 1240   # Instagram's top bar above, captions and Reel buttons below
CAPTION_TOP = 1275
LANG = {'tip': 'C#', 'repo': 'Markdown', 'news': 'Log', 'dyk': 'Plain Text'}


class Timeline:
    """Builds typed and faded spans and remembers when each key was struck (for the click track)."""

    def __init__(self, accent: str):
        self.accent = accent
        self.keys: list[float] = []

    def typed(self, parts: list[tuple[str, str]], start: float, cps: float) -> tuple[str, float]:
        """Per-character spans. parts are (colour kind, text); returns (html, time the last key lands)."""
        step = 1.0 / max(cps, 1.0)
        t, out = start, []
        for kind, text in parts:
            colour = dnc_code.COLOURS.get(kind, kind if kind.startswith('#') else dnc_code.COLOURS['plain'])
            for ch in text:
                if ch == '\n':
                    out.append('\n')
                    continue
                out.append(f'<span class="k" style="color:{colour};animation-delay:{t:.3f}s,{t:.3f}s;'
                           f'animation-duration:1ms,{step:.3f}s">{escape(ch)}</span>')
                if not ch.isspace():
                    self.keys.append(t)
                t += step
        return ''.join(out), t

    def code(self, code: str, start: float, cps: float) -> tuple[str, float]:
        rows, t = [], start
        for i, line in enumerate(dnc_code.tokens(code), 1):
            body, t = self.typed(line, t, cps)
            rows.append(f'<div class="cl"><span class="ln">{i}</span><span class="cc">{body or " "}</span></div>')
            t += 2 / cps  # the return key
        return ''.join(rows), t

    @staticmethod
    def words(text: str, start: float, gap: float) -> tuple[str, float]:
        t, out = start, []
        for word in text.split():
            out.append(f'<span class="w" style="animation-delay:{t:.3f}s">{escape(word)}</span> ')
            t += gap
        return ''.join(out), t


def _cps(chars: int, window: float, low: float, high: float) -> float:
    return min(high, max(low, chars / max(window, 0.3)))


def captions(words: list, offset: float, length: float, accent: str) -> str:
    """Three words at a time, each lighting up as it is spoken (like Histold's burned captions)."""
    if not words:
        return ''
    chunks = [words[i:i + 3] for i in range(0, len(words), 3)]
    out = []
    for i, chunk in enumerate(chunks):
        on = offset + chunk[0].start
        off = offset + (chunks[i + 1][0].start if i + 1 < len(chunks) else min(chunk[-1].end + 0.35, length - offset))
        spans = ''.join(f'<span class="cw" style="animation-delay:{offset + w.start:.3f}s">{escape(w.word)}</span> '
                        for w in chunk)
        out.append(f'<div class="cap" style="animation-delay:{on:.3f}s,{max(off, on + 0.1):.3f}s">{spans.strip()}</div>')
    return ''.join(out)


def scene_html(post: dict, pillar: str, slide: dict, index: int, total: int, length: float, words: list,
               scale: float = 1.0) -> tuple[str, list[float]]:
    from .debugandchill import HANDLE, STYLE
    accent, tab, label = STYLE.get(pillar, STYLE['tip'])
    tl = Timeline(accent)
    outro = slide.get('kind') == 'outro'
    speak = LEAD + max(0.0, length - LEAD - TAIL)  # when the narration ends
    title = str(slide.get('title') or post.get('headline') or '')
    text = str(slide.get('text') or '')
    code = str(slide.get('code') or '')
    repo = post.get('repo') or {}
    terminal = ''

    t = 0.15
    label_html, t = tl.typed([('com', f'// {label}' if not outro else '// git commit -m "thanks for watching"')], t, 55)
    title_html, t = tl.typed([('#f0f6fc', title)], t + 0.1, _cps(len(title), 0.3 * length, 18, 45))
    body_html = ''
    if text:
        gap = min(0.16, max(0.05, (0.62 * speak - t) / max(len(text.split()), 1)))
        body_html, t = tl.words(text, t + 0.05, gap)
    code_html = ''
    if code:
        window = max(0.8, 0.9 * length - t)
        code_html, t = tl.code(code, t + 0.1, _cps(len(code), window, 22, 90))
    if pillar == 'repo' and index == 0 and repo.get('url'):
        line, t = tl.typed([('prompt', '$ '), ('plain', f"git clone {repo['url']}.git")], t + 0.15,
                           _cps(len(repo['url']) + 14, max(0.6, 0.95 * length - t), 25, 70))
        terminal = f'<div class="term"><div class="tt">TERMINAL</div><div class="tl">{line}</div></div>'
    if outro:
        line, t2 = tl.typed([('prompt', '$ '), ('plain', f'follow {HANDLE} && save')], t + 0.1, 30)
        terminal = (f'<div class="term"><div class="tt">TERMINAL</div><div class="tl">{line}</div>'
                    f'<div class="ok" style="animation-delay:{t2 + 0.25:.3f}s">✔ Build succeeded. New post every few hours.</div></div>')
        t = t2
    stats = ''
    if pillar == 'repo' and index == 0 and repo:
        bits = [f"★ {repo.get('stars'):,}" if repo.get('stars') else '', repo.get('language') or '', repo.get('license') or '']
        stats = '<div class="stats">' + ''.join(
            f'<span class="w" style="animation-delay:{0.5 + i * 0.15:.2f}s">{escape(str(b))}</span>'
            for i, b in enumerate(b for b in bits if b)) + '</div>'
    caret = f'<span class="end" style="animation-delay:{t:.3f}s">&nbsp;</span>'
    caps = captions(words, LEAD, length, accent)
    lines = 6 + len(code.splitlines()) + (2 if text else 0)
    big = int((88 if index == 0 or outro else 76) * scale)
    page = f'''<!doctype html><html><head><meta charset="utf-8"><style>
{_fonts()}
* {{ box-sizing: border-box; margin: 0; }}
body {{ width: {W}px; height: {H}px; overflow: hidden; background: #0d1117; color: #e6edf3; font-family: Sans, sans-serif;
  background-image: linear-gradient(#ffffff07 1px, transparent 1px), linear-gradient(90deg, #ffffff07 1px, transparent 1px);
  background-size: 54px 54px; }}
.glow {{ position: absolute; width: 1000px; height: 1000px; right: -380px; top: -260px; border-radius: 50%;
  background: radial-gradient(circle, {accent}30, transparent 65%); animation: drift {length:.2f}s linear both; }}
@keyframes drift {{ from {{ transform: translate(0, 0); }} to {{ transform: translate(-60px, 90px); }} }}
.win {{ position: absolute; left: 44px; right: 44px; top: {SAFE_TOP}px; height: {WINDOW_BOTTOM - SAFE_TOP}px; border: 2px solid #30363d;
  border-radius: 26px; background: #161b22; display: flex; flex-direction: column; overflow: hidden;
  animation: enter .35s cubic-bezier(.2,.8,.2,1) both; box-shadow: 0 30px 80px #0008; }}
@keyframes enter {{ from {{ transform: translateY(40px) scale(.98); opacity: 0; }} to {{ transform: none; opacity: 1; }} }}
.bar {{ height: 70px; flex: none; display: flex; align-items: center; gap: 12px; padding: 0 24px; background: #0d1117; border-bottom: 2px solid #30363d; }}
.dot {{ width: 17px; height: 17px; border-radius: 50%; }}
.tab {{ margin-left: 10px; height: 70px; display: flex; align-items: center; padding: 0 22px; font: 23px 'Cascadia Code', Consolas, monospace; color: #8b949e; }}
.tab.on {{ color: #f0f6fc; background: #161b22; border-top: 3px solid {accent}; }}
.main {{ flex: 1; display: flex; min-height: 0; }}
.act {{ width: 66px; flex: none; background: #0d1117; border-right: 2px solid #30363d; display: flex; flex-direction: column; align-items: center; gap: 30px; padding-top: 26px; }}
.act i {{ width: 28px; height: 28px; border: 3px solid #484f58; border-radius: 7px; display: block; }}
.act i:first-child {{ border-color: {accent}; }}
.ed {{ flex: 1; padding: 40px 44px 30px; display: flex; flex-direction: column; gap: {int(34 * scale)}px; overflow: hidden; min-width: 0; }}
.lab {{ font: 700 {int(32 * scale)}px 'Cascadia Code', Consolas, monospace; letter-spacing: .06em; white-space: pre-wrap; }}
h1 {{ font: 700 {big}px/1.14 'Cascadia Code', Consolas, monospace; color: #f0f6fc; white-space: pre-wrap; word-break: break-word; letter-spacing: -.01em; }}
p {{ font-size: {int(48 * scale)}px; line-height: 1.38; color: #c9d1d9; }}
.code {{ font: {int(36 * scale)}px/1.5 'Cascadia Code', Consolas, monospace; background: #0d1117; border: 2px solid #30363d;
  border-left: 6px solid {accent}; border-radius: 14px; padding: 20px 22px 20px 10px; }}
.cl {{ display: flex; gap: 20px; white-space: pre-wrap; word-break: break-word; }}
.ln {{ color: #484f58; min-width: 1.6em; text-align: right; flex: none; }}
.k {{ opacity: 0; animation-name: show, caret; animation-fill-mode: forwards, none; animation-timing-function: steps(1), linear; }}
@keyframes show {{ to {{ opacity: 1; }} }}
@keyframes caret {{ 0%, 100% {{ box-shadow: 4px 0 0 0 {accent}; }} }}
.w {{ opacity: 0; display: inline-block; animation: rise .25s ease-out forwards; }}
@keyframes rise {{ from {{ opacity: 0; transform: translateY(10px); }} to {{ opacity: 1; transform: none; }} }}
.end {{ display: inline-block; width: .55em; background: {accent}; opacity: 0; animation: blink 1s steps(1) infinite; }}
@keyframes blink {{ 0% {{ opacity: 1; }} 50% {{ opacity: 0; }} }}
.stats {{ display: flex; gap: 16px; flex-wrap: wrap; }}
.stats span {{ font: {int(32 * scale)}px 'Cascadia Code', Consolas, monospace; padding: 10px 20px; border-radius: 99px; border: 2px solid {accent}88; color: {accent}; }}
.term {{ flex: none; border-top: 2px solid #30363d; background: #0d1117; padding: 16px 30px 22px; font: 32px/1.5 'Cascadia Code', Consolas, monospace; }}
.tt {{ font-size: 19px; color: #8b949e; letter-spacing: .12em; margin-bottom: 8px; }}
.tl {{ white-space: pre-wrap; word-break: break-all; }}
.ok {{ color: #3fb950; opacity: 0; animation: show 1ms steps(1) forwards; margin-top: 6px; }}
.status {{ height: 44px; flex: none; display: flex; align-items: center; justify-content: space-between; padding: 0 22px;
  font: 20px 'Cascadia Code', Consolas, monospace; color: #0d1117; background: {accent}; }}
.caps {{ position: absolute; left: 60px; right: 60px; top: {CAPTION_TOP}px; height: 200px; }}
.cap {{ position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; text-align: center; opacity: 0;
  font-weight: 700; font-size: 74px; line-height: 1.1; color: #8b949e; animation-name: on, off; animation-duration: 1ms, 1ms;
  animation-fill-mode: forwards, forwards; animation-timing-function: steps(1), steps(1); }}
@keyframes on {{ to {{ opacity: 1; }} }}
@keyframes off {{ to {{ opacity: 0; }} }}
.cw {{ animation: lit 1ms steps(1) forwards; margin: 0 .12em; }}
@keyframes lit {{ to {{ color: #ffffff; text-shadow: 0 0 24px {accent}66; }} }}
.brand {{ position: absolute; left: 0; right: 0; top: 150px; text-align: center; font: 700 30px 'Cascadia Code', Consolas, monospace; color: #f0f6fc; }}
.brand b {{ color: {accent}; }}
</style></head><body><div class="glow"></div>
<div class="brand"><b>{{</b> Debug and Chill <b>}}</b></div>
<div class="win"><div class="bar"><span class="dot" style="background:#ff5f56"></span><span class="dot" style="background:#ffbd2e"></span>
<span class="dot" style="background:#27c93f"></span><span class="tab on">{escape(tab)}</span><span class="tab">README.md</span></div>
<div class="main"><div class="act"><i></i><i></i><i></i><i></i></div>
<div class="ed" id="content"><div class="lab">{label_html}</div>{stats}<h1>{title_html}{caret if not (text or code or terminal) else ''}</h1>
{f"<p>{body_html}</p>" if body_html else ""}{f'<div class="code">{code_html}</div>' if code_html else ""}</div></div>
{terminal}<div class="status"><span>⎇ main</span><span>Ln {lines}, Col 1 · UTF-8 · {LANG.get(pillar, "C#")} · {index + 1}/{total}</span></div></div>
<div class="caps">{caps}</div>
</body></html>'''
    return page, tl.keys


def _fonts() -> str:
    from .debugandchill import _fonts as fonts
    return fonts()


def _seek(page, seconds: float) -> None:
    page.evaluate('t => document.getAnimations().forEach(a => { a.pause(); a.currentTime = t; })', seconds * 1000)


def render_scene(page, html: str, length: float, dest: Path) -> None:
    page.set_content(html, wait_until='load')
    page.evaluate('async () => { await document.fonts.ready; }')
    frames = max(1, round(length * FPS))
    ff = subprocess.Popen([_ffmpeg(), '-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', str(FPS), '-c:v', 'mjpeg',
                           '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '19', '-pix_fmt', 'yuv420p',
                           '-r', str(FPS), str(dest)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(frames):
            _seek(page, f / FPS)
            ff.stdin.write(page.screenshot(type='jpeg', quality=90))
        ff.stdin.close()
    except BrokenPipeError:
        pass
    if ff.wait() != 0:
        raise RuntimeError('Scene encode failed: ' + ff.stderr.read().decode(errors='ignore')[-600:])


def fit(page, build, length: float) -> tuple[str, list[float]]:
    """Shrink the type until the finished scene fits its editor window."""
    for scale in (1.0, 0.9, 0.8, 0.72, 0.64, 0.56):
        html, keys = build(scale)
        page.set_content(html, wait_until='load')
        page.evaluate('async () => { await document.fonts.ready; }')
        _seek(page, length)
        if page.evaluate("(() => { const c = document.getElementById('content'); return c.scrollHeight <= c.clientHeight + 2; })()"):
            return html, keys
    raise RuntimeError('A reel scene does not fit')


def click_track(path: Path, keys: list[float], length: float, rate: int = 48000) -> None:
    """Soft mechanical-keyboard ticks under the typing. Quiet and deterministic."""
    samples = [0.0] * max(1, math.ceil(length * rate))
    rnd = random.Random(11)
    last = -1.0
    for at in keys:
        if at - last < 0.045:  # a burst of fast typing becomes a patter, not a buzz
            continue
        last = at
        start, gain, pitch = round(at * rate), rnd.uniform(.035, .06), rnd.uniform(1800, 2600)
        for i in range(min(round(.018 * rate), len(samples) - start)):
            s = i / rate
            samples[start + i] += gain * math.exp(-s * 340) * (rnd.uniform(-1, 1) * .7 + .3 * math.sin(2 * math.pi * pitch * s))
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        out.writeframes(b''.join(struct.pack('<h', round(max(-1, min(1, v)) * 32767)) for v in samples))


def _ffmpeg() -> str:
    return shutil.which('ffmpeg') or 'ffmpeg'


def _music(cfg: Config) -> Path | None:
    from .video_builder import _pick_music
    try:
        return _pick_music(cfg, base_dir())
    except Exception:  # noqa: BLE001 - music is a bed, never a reason to fail
        return None


def build(cfg: Config, post: dict, pillar: str, folder: Path, voice=None) -> tuple[Path, Path]:
    """Render the reel and a cover still. Returns (reel.mp4, cover.jpg)."""
    from playwright.sync_api import sync_playwright
    if voice is None:
        from .tts import synthesize as voice
    slides = [dict(s) for s in post.get('slides') or [{}]]
    lines = [str(n).strip() for n in post.get('narration') or []]
    lines = (lines + [''] * len(slides))[:len(slides)]
    slides.append({'kind': 'outro', 'title': 'Thanks for debugging with us.', 'text': '', 'code': None})
    lines.append('')
    scenes, audio, keys, at = [], [], [], 0.0
    for i, line in enumerate(lines):
        if line:
            spoken = voice(cfg, line, folder / f'voice{i + 1:02d}.wav')
            length = LEAD + spoken.duration + TAIL
            audio.append((spoken.audio_path, at, length))
            words = list(spoken.words or [])
        else:
            length = OUTRO_SECONDS if slides[i].get('kind') == 'outro' else 2.4
            audio.append((None, at, length))
            words = []
        scenes.append((slides[i], length, words))
        at += length
    total = len(slides)
    files, cover = [], folder / 'frame01.jpg'
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={'width': W, 'height': H})
            for i, (slide, length, words) in enumerate(scenes):
                html, scene_keys = fit(page, lambda scale: scene_html(post, pillar, slide, i, total, length, words, scale), length)
                start = sum(s[1] for s in scenes[:i])
                keys += [start + k for k in scene_keys]
                if i == 0:  # the cover: the first scene once everything is typed, captions hidden
                    page.set_content(html.replace('<div class="caps">', '<div class="caps" style="display:none">'), wait_until='load')
                    page.evaluate('async () => { await document.fonts.ready; }')
                    _seek(page, length)
                    page.screenshot(path=str(cover), type='jpeg', quality=92)
                dest = folder / f'scene{i + 1:02d}.mp4'
                render_scene(page, html, length, dest)
                files.append(dest)
        finally:
            browser.close()
    duration = sum(s[1] for s in scenes)
    listing = folder / 'scenes.txt'
    listing.write_text(''.join(f"file '{f.name}'\n" for f in files), encoding='utf-8')
    silent = folder / 'silent.mp4'
    subprocess.run([_ffmpeg(), '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', listing.name, '-c', 'copy', silent.name],
                   check=True, cwd=folder)
    # One voice track, each line at its scene's start.
    inputs, filters = [], []
    for n, (path, start, _) in enumerate([a for a in audio if a[0]]):
        inputs += ['-i', str(path)]
        delay = int((start + LEAD) * 1000)
        filters.append(f'[{n}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={delay}|{delay}[v{n}]')
    voice_track = folder / 'voice.wav'
    if inputs:
        count = len(filters)
        graph = ';'.join(filters) + ';' + ''.join(f'[v{n}]' for n in range(count)) + \
            f'amix=inputs={count}:duration=longest:normalize=0,apad,atrim=0:{duration:.3f}[a]'
        subprocess.run([_ffmpeg(), '-y', '-loglevel', 'error', *inputs, '-filter_complex', graph, '-map', '[a]',
                        '-ar', '48000', '-ac', '2', str(voice_track)], check=True)
    else:
        subprocess.run([_ffmpeg(), '-y', '-loglevel', 'error', '-f', 'lavfi', '-t', f'{duration:.3f}', '-i',
                        'anullsrc=r=48000:cl=stereo', str(voice_track)], check=True)
    clicks = folder / 'clicks.wav'
    click_track(clicks, keys, duration)
    music = _music(cfg)
    cmd = [_ffmpeg(), '-y', '-loglevel', 'error', '-i', silent.name, '-i', voice_track.name, '-i', clicks.name]
    mix = '[1:a]volume=1.0[vo];[2:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.55[kb]'
    parts = '[vo][kb]'
    if music:
        cmd += ['-stream_loop', '-1', '-i', str(music)]
        volume = float(cfg.get('video.background_music.volume', 0.12) or 0.12)
        mix += f';[3:a]aresample=48000,aformat=channel_layouts=stereo,volume={volume}[bg]'
        parts += '[bg]'
    mix += f';{parts}amix=inputs={parts.count("[")}:duration=first:normalize=0,alimiter=limit=0.95[aout]'
    reel = folder / 'reel.mp4'
    subprocess.run(cmd + ['-filter_complex', mix, '-map', '0:v', '-map', '[aout]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k',
                          '-ar', '48000', '-ac', '2', '-t', f'{duration:.3f}', '-movflags', '+faststart', reel.name],
                   check=True, cwd=folder)
    for f in files + [silent, listing, clicks]:
        f.unlink(missing_ok=True)
    return reel, cover
