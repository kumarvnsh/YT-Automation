"""Debug and Chill reels in Histold's video style: animated scenes, one narrated voice, burned captions.

The pieces are Histold's own: each scene is an HTML page whose CSS animations are seeked frame by frame and
captured (claude_motion._render_scene), the narration is one Chatterbox take timed by forced alignment
(tts.synthesize), captions are an ASS file burned in by video_builder.finalize, and the same quiet transition
ticks sit under the voice with a limiter. What changes is the look: a code editor and a terminal, with words and
code typed out as they are spoken, syntax colours, a moving caret and soft key clicks.

Scenes are templates, never AI-written HTML, so every reel renders the same way each time.
"""
from __future__ import annotations

import math
import random
import re
import struct
import wave
from copy import deepcopy
from html import escape
from pathlib import Path

from .config import Config

W, H, FPS = 1080, 1920, 30
TOP, CAPTION_BAND = 230, 640  # Instagram's top bar; below the window: captions, then the Reel buttons and caption
TAIL = 0.6

# ---------------------------------------------------------------- syntax colours (posts and reels)

KEYWORDS = set('''abstract as async await base bool break case catch class const continue def default del delegate do
double elif else enum event except export extends false final finally float for foreach from func function get go if
implements import in int interface internal is lambda let long namespace new nil none not null object of or out
override package pass private protected public raise readonly ref return sealed self set static string struct super
switch this throw true try type typeof using var virtual void while with yield fn mut impl pub use match echo sudo
git npm pip install cd export'''.split())
TOKEN = re.compile(r'''(?P<comment>//[^\n]*|\#[^\n]*|/\*.*?\*/)|(?P<string>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`[^`]*`)'''
                   r'''|(?P<number>\b\d+(?:\.\d+)?f?\b)|(?P<word>[A-Za-z_][A-Za-z0-9_]*)|(?P<space>\s+)|(?P<other>.)''', re.S)
COLOURS = {'comment': '#8b949e', 'string': '#a5d6ff', 'number': '#79c0ff', 'keyword': '#ff7b72', 'call': '#d2a8ff',
           'type': '#ffa657', 'plain': '#e6edf3', 'punct': '#c9d1d9'}


def tokens(code: str) -> list[tuple[str, str]]:
    """[(text, kind)] for a snippet in C#, Python, JS, Rust, Go or shell: good enough to colour, never to parse."""
    out: list[tuple[str, str]] = []
    for m in TOKEN.finditer(code or ''):
        kind, text = m.lastgroup, m.group()
        if kind == 'comment' and text.startswith('#') and out and out[-1][1] not in ('space',) and out[-1][0][-1:] not in ('\n', ''):
            kind = 'punct'  # a # inside a line (C# preprocessor, hex) is not a comment
        if kind == 'word':
            rest = code[m.end():m.end() + 1]
            kind = ('keyword' if text in KEYWORDS else 'call' if rest == '(' else 'type' if text[:1].isupper() else 'plain')
        elif kind == 'other':
            kind = 'punct'
        out.append((text, kind))
    return out


def highlight(code: str) -> str:
    """HTML for a snippet with syntax colours (used by image and carousel posts)."""
    return ''.join(text if kind == 'space' else f'<span style="color:{COLOURS[kind]}">{escape(text)}</span>'
                   for text, kind in tokens(code))


# ---------------------------------------------------------------- typing

def typed(text: str, start: float, end: float, colour_of=None) -> tuple[str, list[float]]:
    """HTML where each character appears at its moment between start and end, with a caret that rides the
    newest character. Returns (html, the time each character appears) so the key clicks can match."""
    parts = tokens(text) if colour_of == 'code' else [(text, 'plain')]
    chars = sum(len(t) for t, _ in parts)
    step = (end - start) / max(chars, 1)
    times, cells = [], []  # (char, html) in order
    i = 0
    for chunk, kind in parts:
        colour = COLOURS.get(kind, COLOURS['plain']) if colour_of == 'code' else None
        for ch in chunk:
            at = start + i * step
            times.append(at)
            style = f'animation-delay:{at:.3f}s,{at:.3f}s;animation-duration:.001s,{max(step, .03):.3f}s'
            if colour:
                style += f';color:{colour}'
            cells.append((ch, '<br>' if ch == '\n' else f'<span class="ch" style="{style}">{escape(ch)}</span>'))
            i += 1
    # Words never split across lines, in prose or code (a code word is everything between spaces, so
    # GetComponent<Rigidbody>() stays together). Spaces and indentation stay as they are. A code word too long
    # for one line, like a URL, is left breakable.
    html, run = [], []

    def flush():
        if run:
            word = ''.join(c for c, _ in run)
            body = ''.join(h for _, h in run)
            whole = colour_of != 'code' or len(word) <= 28
            html.append('<span class="wd">' + body + '</span>' if whole else body)
            run.clear()
    for ch, cell in cells:
        if ch.isspace():
            flush()
            html.append(cell)
        else:
            run.append((ch, cell))
    flush()
    caret = f'<span class="caret" style="animation-delay:{end:.3f}s"></span>'
    return ''.join(html) + caret, times


# ---------------------------------------------------------------- scenes

STYLE_CSS = '''
* { box-sizing: border-box; margin: 0; }
body { width: 1080px; height: 1920px; overflow: hidden; background: #0d1117; color: #e6edf3; font-family: Sans, sans-serif; }
.grid { position: absolute; inset: -120px 0 0 0; background-image: linear-gradient(#ffffff0a 1px, transparent 1px),
  linear-gradient(90deg, #ffffff0a 1px, transparent 1px); background-size: 60px 60px; animation: kit-fx-drift linear both; }
@keyframes kit-fx-drift { from { transform: translateY(0); } to { transform: translateY(120px); } }
.glow { position: absolute; width: 1100px; height: 1100px; border-radius: 50%; right: -420px; top: -260px;
  background: radial-gradient(circle, var(--accent-soft), transparent 64%); animation: kit-fx-breathe ease-in-out both; }
@keyframes kit-fx-breathe { 0%,100% { opacity: .75; transform: scale(1); } 50% { opacity: 1; transform: scale(1.08); } }
.top { position: absolute; left: 60px; right: 60px; top: 150px; display: flex; gap: 10px; }
.seg { flex: 1; height: 8px; border-radius: 4px; background: #30363d; overflow: hidden; }
.seg i { display: block; height: 100%; width: 100%; background: var(--accent); transform-origin: left; }
.seg.done i { transform: scaleX(1); }
.seg.now i { animation: fill linear both; }
.seg.next i { transform: scaleX(0); }
@keyframes fill { from { transform: scaleX(0); } to { transform: scaleX(1); } }
.window { position: absolute; left: 48px; right: 48px; top: 230px; bottom: 640px; border: 2px solid #30363d;
  border-radius: 30px; background: #161b22f2; display: flex; flex-direction: column; overflow: hidden;
  box-shadow: 0 40px 120px #00000080; animation: rise .5s cubic-bezier(.2,.8,.2,1) both; }
@keyframes rise { from { transform: translateY(40px) scale(.97); opacity: 0; } to { transform: none; opacity: 1; } }
.bar { height: 78px; flex: none; display: flex; align-items: center; gap: 14px; padding: 0 30px; background: #0d1117;
  border-bottom: 2px solid #30363d; }
.dot { width: 20px; height: 20px; border-radius: 50%; }
.tab { margin-left: 18px; padding: 10px 22px; border-radius: 12px 12px 0 0; background: #161b22; border: 2px solid #30363d;
  border-bottom: 0; font: 26px 'Cascadia Code', Consolas, monospace; color: #e6edf3; transform: translateY(14px); }
.tab b { color: var(--accent); font-weight: 400; }
.brand { margin-left: auto; font: 700 26px 'Cascadia Code', Consolas, monospace; color: #8b949e; }
.brand b { color: var(--accent); }
.editor { flex: 1; display: flex; overflow: hidden; }
.gutter { width: 74px; flex: none; padding-top: 44px; text-align: right; padding-right: 18px; border-right: 2px solid #21262d;
  font: 26px/2.05 'Cascadia Code', Consolas, monospace; color: #484f58; }
.content { flex: 1; padding: 44px 48px 40px 40px; display: flex; flex-direction: column; justify-content: center;
  gap: calc(34px * var(--s)); overflow: hidden; }
.label { font: 700 calc(28px * var(--s)) 'Cascadia Code', Consolas, monospace; letter-spacing: .14em; color: var(--accent); }
h1 { font-weight: 700; font-size: calc(76px * var(--s)); line-height: 1.1; color: #f0f6fc; }
h2 { font: 700 calc(36px * var(--s)) 'Cascadia Code', Consolas, monospace; color: #8b949e; }
h2 .k { color: var(--accent); }
p { font-size: calc(54px * var(--s)); line-height: 1.36; color: #e6edf3; }
.doc { border-left: 8px solid var(--accent); padding: 8px 0 8px 32px; }
pre { font: calc(36px * var(--s))/1.55 'Cascadia Code', Consolas, monospace; background: #0d1117; border: 2px solid #30363d;
  border-radius: 20px; padding: 30px 32px; white-space: pre-wrap; overflow-wrap: anywhere; }
.term { background: #010409; border-color: var(--accent); }
.term .ps { color: var(--accent); }
.art { flex: none; height: calc(520px * var(--s)); border-radius: 22px; border: 2px solid #30363d; overflow: hidden; }
.art div { width: 100%; height: 100%; background: center / cover no-repeat; animation: kit-fx-zoom linear both; }
@keyframes kit-fx-zoom { from { transform: scale(1.02); } to { transform: scale(1.12); } }
.chips { display: flex; flex-wrap: wrap; gap: 16px; }
.chip { font: calc(30px * var(--s)) 'Cascadia Code', Consolas, monospace; padding: 12px 24px; border-radius: 99px;
  border: 2px solid var(--accent); color: var(--accent); animation: pop .35s cubic-bezier(.3,1.6,.5,1) both; }
@keyframes pop { from { transform: scale(.4); opacity: 0; } to { transform: none; opacity: 1; } }
.content > * { flex-shrink: 0; }
.wd { white-space: nowrap; }
.ch { opacity: 0; animation-name: show, cursor; animation-fill-mode: forwards, none; animation-timing-function: steps(1), steps(1); }
@keyframes show { to { opacity: 1; } }
@keyframes cursor { 0%, 100% { box-shadow: 4px 0 0 var(--accent); } }
.caret { display: inline-block; width: .5em; height: 1em; margin-left: 4px; vertical-align: -.12em; background: var(--accent);
  opacity: 0; animation: blink 1s steps(1) infinite; }
@keyframes blink { 0% { opacity: 1; } 50% { opacity: 0; } }
.cta { align-items: center; text-align: center; }
.cta .big { font-weight: 700; font-size: calc(84px * var(--s)); line-height: 1.08; color: #f0f6fc; animation: pop .45s cubic-bezier(.3,1.6,.5,1) both; }
.cta .handle { font: 700 calc(46px * var(--s)) 'Cascadia Code', Consolas, monospace; color: var(--accent);
  animation: pulse 1.2s ease-in-out infinite both; }
@keyframes pulse { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.06); } }
'''


def scene_kind(slide: dict, index: int, total: int) -> str:
    if index == 0 or slide.get('kind') == 'cover':
        return 'cover'
    if slide.get('kind') == 'end' or index == total - 1:
        return 'end'
    code = str(slide.get('code') or '')
    if code and ('\n' not in code.strip()) and re.match(r'^\s*(\$|npm |pip |npx |go |cargo |git |brew |winget |dotnet |curl |docker )', code):
        return 'terminal'
    return 'code' if code else 'text'


def scene_html(post: dict, pillar: str, slide: dict, index: int, total: int, duration: float, *, accent: str,
               tab: str, label: str, fonts_css: str, art_uri: str = '', scale: float = 1.0) -> tuple[str, list[float]]:
    """One reel scene at 1080x1920. Returns (html, key click times in seconds)."""
    kind = scene_kind(slide, index, total)
    title = str(slide.get('title') or post.get('headline') or '')
    text = str(slide.get('text') or '')
    code = str(slide.get('code') or '')
    clicks: list[float] = []
    typing_end = max(.9, min(duration * .62, duration - .6))
    if kind == 'cover':
        headline = str(post.get('headline') or title)
        h1, t1 = typed(headline, .35, min(.35 + len(headline) * .045, typing_end))
        clicks += t1
        repo = post.get('repo') or {}
        bits = [f"★ {repo['stars']:,}" if repo.get('stars') else '', repo.get('language') or '', repo.get('license') or '']
        chips = ''.join(f'<span class="chip" style="animation-delay:{typing_end + .15 * n:.2f}s">{escape(str(b))}</span>'
                        for n, b in enumerate(b for b in bits if b))
        picture = f'<div class="art"><div style="background-image:url(\'{art_uri}\');animation-duration:{duration:.2f}s"></div></div>' if art_uri else ''
        name = f'<h2><span class="k">#</span> {escape(repo.get("full_name") or "")}</h2>' if repo.get('full_name') else ''
        body = f'{picture}<div class="label">// {escape(label)}</div>{name}<h1>{h1}</h1>' + (f'<div class="chips">{chips}</div>' if chips else '')
    elif kind == 'end':
        line, t1 = typed(text or title, .3, min(.3 + len(text or title) * .04, typing_end))
        clicks += t1
        body = (f'<div class="label">// {escape(title)}</div><p class="doc">{line}</p>'
                f'<div class="big" style="animation-delay:{typing_end:.2f}s">Follow for more</div>'
                f'<div class="handle" style="animation-delay:{typing_end + .3:.2f}s">@debugandchill</div>')
    else:
        heading, t0 = typed(title, .2, min(.2 + len(title) * .035, .9))
        clicks += t0
        h2 = f'<h2><span class="k">//</span> {heading}</h2>'
        start = min(1.0, typing_end - .3)
        if kind == 'terminal':
            command = re.sub(r'^\s*\$\s*', '', code.strip())
            shell, t1 = typed(command, start, min(start + len(command) * .05, typing_end), 'code')
            clicks += t1
            note = f'<p>{escape(text)}</p>' if text else ''
            body = f'{h2}{note}<pre class="term"><span class="ps">$ </span>{shell}</pre>'
        elif kind == 'code':
            note = f'<p class="doc">{escape(text)}</p>' if text else ''
            snippet, t1 = typed(code.strip('\n'), start, typing_end, 'code')
            clicks += t1
            body = f'{h2}{note}<pre>{snippet}</pre>'
        else:
            para, t1 = typed(text, start, typing_end)
            clicks += t1
            body = f'{h2}<p class="doc">{para}</p>'
    segments = ''.join(f'<div class="seg {"done" if i < index else "now" if i == index else "next"}">'
                       f'<i style="animation-duration:{duration:.2f}s"></i></div>' for i in range(total))
    gutter = '<br>'.join(str(n) for n in range(1, 30))
    soft = accent + '30'
    page = f'''<!doctype html><html><head><meta charset="utf-8"><style>{fonts_css}
:root {{ --accent: {accent}; --accent-soft: {soft}; --s: {scale}; }}
{STYLE_CSS}
.grid {{ animation-duration: {duration:.2f}s; }} .glow {{ animation-duration: {max(duration, 2):.2f}s; }}
</style></head><body><div class="grid"></div><div class="glow"></div>
<div class="top">{segments}</div>
<div class="window"><div class="bar"><span class="dot" style="background:#ff5f56"></span><span class="dot" style="background:#ffbd2e"></span>
<span class="dot" style="background:#27c93f"></span><span class="tab"><b>●</b> {escape(tab)}</span>
<span class="brand"><b>{{</b> Debug and Chill <b>}}</b></span></div>
<div class="editor"><div class="gutter">{gutter}</div>
<div class="content{' cta' if kind == 'end' else ''}" id="content">{body}</div></div></div>
</body></html>'''
    return page, clicks


# ---------------------------------------------------------------- audio

def write_effects(path: Path, duration: float, boundaries: list[float], clicks: list[float], seed: int = 7) -> Path:
    """Histold's quiet transition ticks at each scene change, plus soft key clicks while text is typed.
    The voice stays on top: the clicks are short, filtered noise far below the narration."""
    rate = 24000
    samples = [0.0] * max(1, math.ceil(duration * rate))
    for boundary in boundaries:  # the same tick as cinematic_motion._write_effects
        start = max(0, round(boundary * rate))
        for i in range(min(round(.16 * rate), len(samples) - start)):
            t = i / rate
            envelope = math.sin(math.pi * t / .16) ** 2 * math.exp(-25 * t)
            samples[start + i] += .025 * envelope * (math.sin(2 * math.pi * 730 * t) + .4 * math.sin(2 * math.pi * 1237 * t))
    rng = random.Random(seed)
    last = -1.0
    for at in sorted(clicks):
        if at - last < .055:  # fast typing reads as a patter, not a buzz
            continue
        last = at
        start, level, tone = round(at * rate), .012 + rng.random() * .008, 1800 + rng.random() * 900
        previous = 0.0
        for i in range(min(round(.018 * rate), len(samples) - start)):
            t = i / rate
            noise = rng.uniform(-1, 1)
            previous = .55 * previous + .45 * noise  # soften the click
            samples[start + i] += level * math.exp(-t / .004) * (previous + .5 * math.sin(2 * math.pi * tone * t))
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        out.writeframes(b''.join(struct.pack('<h', round(max(-1, min(1, v)) * 32767)) for v in samples))
    return path


# ---------------------------------------------------------------- timing

def spoken_lines(post: dict, slides: list[dict]) -> list[str]:
    """One spoken line per scene; a scene with nothing to say reads its own title, so it still gets time."""
    lines = [str(n).strip() for n in post.get('narration') or []]
    lines = (lines + [''] * len(slides))[:len(slides)]
    return [line or str(s.get('title') or s.get('text') or post.get('headline') or '').strip() or 'Debug and Chill.'
            for line, s in zip(lines, slides)]


def scene_windows(lines: list[str], words, duration: float) -> list[tuple[float, float]]:
    """(start, end) of each scene: a scene starts when the first word of its line is spoken.
    The aligner may split numbers into more words than the script has, so lines are mapped by share of words."""
    counts = [max(1, len(line.split())) for line in lines]
    total, n = sum(counts), len(words)
    starts, done = [0.0], 0
    for count in counts[:-1]:
        done += count
        k = min(n - 1, round(done / total * n)) if n else 0
        starts.append(float(words[k].start) - .12 if n else duration * done / total)
    end = duration + TAIL
    starts = [max(0.0, s) for s in starts]
    for i in range(1, len(starts)):  # never shorter than a second, even if the aligner bunched words up
        starts[i] = max(starts[i], starts[i - 1] + 1.0)
    return [(starts[i], starts[i + 1] if i + 1 < len(starts) else max(end, starts[i] + 1.5)) for i in range(len(starts))]


# ---------------------------------------------------------------- build

def reel_config(cfg: Config) -> Config:
    """Histold's video settings, scoped for Debug and Chill: no Histold logo, captions above the Reel buttons."""
    raw = deepcopy(cfg.raw)
    video = raw.setdefault('video', {})
    video.setdefault('short', {}).update(width=W, height=H, fps=FPS)
    video.setdefault('branding', {})['enabled'] = False
    caps = video.setdefault('captions', {})
    mine = (cfg.get('debugandchill.reel_captions') or {})
    caps.update(enabled=mine.get('enabled', True), font=mine.get('font', 'Arial'), fontsize_short=mine.get('fontsize', 64),
                outline=mine.get('outline', 4), margin_bottom=mine.get('margin_bottom', 470),
                primary_color='&H00FFFFFF', outline_color='&H00000000')
    raw.setdefault('production', {})['enabled'] = False
    raw['video'].pop('effects_file', None)
    return Config(raw)


def caption_groups(words, boundaries: list[float], size: int = 4) -> list[list]:
    """Histold's few-words-at-a-time cards, but a card never runs past a full stop, a comma or a scene change."""
    groups, current = [], []
    cuts = sorted(boundaries)
    for i, w in enumerate(words):
        current.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        crosses = nxt is not None and any(w.start < cut <= nxt.start + .12 for cut in cuts)
        if len(current) >= size or re.search(r'[.!?,;:]$', str(w.word)) or crosses or nxt is None:
            groups.append(current)
            current = []
    return groups


def write_captions(rcfg: Config, words, boundaries: list[float], path: Path, size: int = 4) -> Path:
    from .captions import _fmt_ts, build_ass
    build_ass(rcfg, [], path, 'short')  # Histold's header and caption style
    lines = []
    for group in caption_groups(words, boundaries, size):
        text = ' '.join(str(w.word) for w in group).replace('{', '(').replace('}', ')').replace('\n', ' ').strip()
        lines.append(f'Dialogue: 0,{_fmt_ts(group[0].start)},{_fmt_ts(group[-1].end)},Default,,0,0,0,,{text}\n')
    with path.open('a', encoding='utf-8') as out:
        out.writelines(lines)
    return path


def _fit(page, html_for, steps=(1.0, .9, .8, .72, .64, .56)) -> str:
    """The largest type scale whose finished scene fits its window."""
    for scale in steps:
        html = html_for(scale)
        page.set_content(html, wait_until='load')
        page.evaluate("async () => { await document.fonts.ready; document.getAnimations().forEach(a => { a.pause(); "
                      "a.currentTime = 60000; }); }")
        if page.evaluate("(() => { const c = document.getElementById('content'); return c.scrollHeight <= c.clientHeight + 2; })()"):
            return html
    raise RuntimeError('A reel scene does not fit even at the smallest type')


def build_reel(cfg: Config, post: dict, pillar: str, folder: Path, *, accent: str, tab: str, label: str,
               fonts_css: str, art: Path | None = None, music_root: Path | None = None) -> tuple[Path, Path]:
    """Voice, scenes, captions and sound into folder/reel.mp4. Returns (reel, cover frame)."""
    from playwright.sync_api import sync_playwright
    from . import tts
    from .claude_motion import _render_scene
    from .video_builder import _concat, _encode_settings, finalize
    rcfg = reel_config(cfg)
    slides = post.get('slides') or [{'kind': 'cover'}]
    lines = spoken_lines(post, slides)
    voice = tts.synthesize(cfg, ' '.join(lines), folder / 'voice.wav')
    windows = scene_windows(lines, voice.words, voice.duration)
    art_uri = ''
    if art and art.is_file():
        from .fact_posts import _data_uri
        art_uri = _data_uri(art, 'image/png' if art.suffix == '.png' else 'image/jpeg')
    preset, _ = _encode_settings(rcfg)
    work = folder / 'reel-work'
    work.mkdir(exist_ok=True)
    clips, clicks = [], []
    cover = folder / 'frame01.jpg'
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={'width': W, 'height': H})
            for i, (slide, (start, end)) in enumerate(zip(slides, windows)):
                seconds = end - start
                made = {}

                def html_for(scale, i=i, slide=slide, seconds=seconds, made=made):
                    html, keys = scene_html(post, pillar, slide, i, len(slides), seconds, accent=accent, tab=tab, label=label,
                                            fonts_css=fonts_css, art_uri=art_uri if i == 0 else '', scale=scale)
                    made['keys'] = keys
                    return html
                html = _fit(page, html_for)
                clicks += [start + k for k in made['keys']]
                if i == 0:  # the finished cover is the thumbnail Telegram and Studio HQ show
                    page.screenshot(path=str(cover), type='jpeg', quality=92)
                clips.append(_render_scene(page, html, seconds, FPS, work / f'scene{i + 1:02d}.mp4', preset))
        finally:
            browser.close()
    silent = _concat(clips, work / 'silent.mp4')
    effects = write_effects(work / 'effects.wav', windows[-1][1], [s for s, _ in windows[1:]], clicks)
    captions = write_captions(rcfg, voice.words, [s for s, _ in windows[1:]], work / 'captions.ass',
                              int(cfg.get('video.captions.words_per_beat', 4)))
    rcfg.raw['video']['effects_file'] = str(effects.resolve())
    reel = finalize(rcfg, silent, Path(voice.audio_path), captions, folder / 'reel.mp4', work, music_root or folder)
    for clip in clips:
        clip.unlink(missing_ok=True)
    return reel, cover
