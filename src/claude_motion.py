"""Claude-written motion graphics: one animated HTML scene per script segment.

Claude writes each scene as a self-contained HTML page animated only with CSS
@keyframes / element.animate(). Every scene is rendered deterministically
with headless Chromium: all animations are paused, then each frame is captured
by seeking document.getAnimations() to t. That way the output does not depend
on wall-clock speed, and a slow CI runner produces the same video as a fast laptop.

One API call per video returns every scene. Production recovers missing or invalid
scenes using local, checked house templates and vetted maps. Legacy jobs retain
the stock/AI-image recovery chain.
"""
from __future__ import annotations
from .studio_events import call as studio_call, record_response as studio_response, stream_call as studio_stream

import os
import re
import json
import subprocess
import time
from pathlib import Path

from .config import Config, env

# Scenes are authored at half resolution and captured at 2x device scale, so
# Claude works in a 540x960 CSS viewport while the output is 1080x1920.
_SCALE = 2

_SCENE_RE = re.compile(r'''<scene\s+index\s*=\s*['"](\d+)['"]\s*>\s*(.*?)\s*</scene>''', re.DOTALL)
_HEAD_RE = re.compile(r"<head[^>]*>", re.IGNORECASE)

# Shared look (fonts, palette, grain, vignette, drift, motion utilities) is
# injected by us, so Claude's tokens go into composition instead of boilerplate.
_KIT_CSS = Path(__file__).with_name("motion_kit.css").read_text(encoding="utf-8")
_KIT = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Oswald:wght@500;600;700'
        '&family=Cormorant+Garamond:ital,wght@1,500&display=block">\n<style>' + _KIT_CSS + "</style>\n")
_EXAMPLE = Path(__file__).with_name("motion_example.html").read_text(encoding="utf-8")

PALETTES = {
    'navy_teal': dict(ink='#09192e', char='#102d49', soot='#164982', parch='#f5f8ff', bone='#a9c9ec', dim='#c0d2e8', accent='#40e0d0'),
    'ocean_cyan': dict(ink='#07243c', char='#0a3855', soot='#0c628a', parch='#f5f8ff', bone='#7dd3fc', dim='#c0deed', accent='#67e8f9'),
    'deep_teal_mint': dict(ink='#063436', char='#094a4e', soot='#0e6670', parch='#f5f8ff', bone='#67e8f9', dim='#bce2e0', accent='#86efac'),
    'blue_gold': dict(ink='#0b254a', char='#133969', soot='#19559b', parch='#f5f8ff', bone='#93c5fd', dim='#c5dbf5', accent='#facc15'),
    'teal_coral': dict(ink='#082d3b', char='#0b4353', soot='#115e72', parch='#f5f8ff', bone='#fb7185', dim='#bce2e0', accent='#5eead4'),
    'ice_teal': dict(ink='#e6f5fc', char='#d1eff8', soot='#b8e7f5', parch='#102d45', bone='#0369a1', dim='#31566d', accent='#087788'),
}
# Blue and teal lead; gold, coral and the light treatment provide occasional variety.
PALETTE_SEQUENCE = ('navy_teal', 'ocean_cyan', 'deep_teal_mint', 'navy_teal',
                    'ocean_cyan', 'blue_gold', 'teal_coral', 'ice_teal')


def apply_palette(html: str, name: str) -> str:
    html = inject_kit(html)
    html = re.sub(r'<style id="histold-palette">.*?</style>', '', html, flags=re.S)
    variables = ';'.join(f'--{key}:{value}' for key, value in PALETTES[name].items())
    style = ('<style id="histold-palette">:root{' + variables + '}'
             'body{background:radial-gradient(120% 80% at 80% 15%,var(--soot),var(--char) 45%,var(--ink))!important;color:var(--parch)!important}'
             '.k-card{background:var(--parch);color:var(--ink);box-shadow:0 18px 40px #0003}'
             '.k-kicker,.k-title,.k-serif,.k-label{text-shadow:none}</style>')
    return re.sub(r'</head>', lambda _: style + '</head>', html, count=1, flags=re.I)


def inject_kit(html: str) -> str:
    """Put the kit first in <head> so the scene's own CSS overrides it."""
    if _KIT_CSS in html:
        return html
    m = _HEAD_RE.search(html)
    if m:
        return html[:m.end()] + _KIT + html[m.end():]
    return "<!doctype html><html><head>" + _KIT + "</head>" + re.sub(r"(?i)<!doctype[^>]*>", "", html, count=1)


def parse_scenes(text: str, count: int) -> dict[int, str]:
    scenes = {int(i): html for i, html in _SCENE_RE.findall(text)}
    # Some responses use storyboard-style 1-based IDs; normalize only an unambiguous complete set.
    if set(scenes) == set(range(1, count + 1)):
        return {i - 1: html for i, html in scenes.items()}
    return {i: html for i, html in scenes.items() if 0 <= i < count}


def house_scene(narration: str, maps: list[dict], duration: float = 6.0, photos: list[dict] = ()) -> str:
    """Animated recovery: vetted geography and timed excerpts, without invented facts."""
    from html import escape
    duration = max(duration, .1)
    words = narration.split()
    # Even chunks of <=6 words, so no lone trailing word like "ends." gets its own beat.
    size = -(-len(words) // max(1, -(-len(words) // 6))) if words else 6
    chunks = [' '.join(words[i:i+size]) for i in range(0, len(words), size)] or ['']
    labels = ''.join(
        f'<div class="house-beat" style="--delay:{i * duration / len(chunks):.3f}s;'
        f'--hold:{duration / len(chunks):.3f}s">{escape(chunk)}</div>'
        for i, chunk in enumerate(chunks))
    placeholders = ''.join(f'<histold-map id="{a["map_id"]}"></histold-map>' for a in maps)
    facts = key_facts(narration) or key_words(narration)
    from .portrait_assets import mentioned
    photo = next((p for p in photos if mentioned(p, narration)), None)
    if photo:  # the portrait's own label already names the person
        facts = [f for f in facts if f.casefold() != str(photo.get('name', '')).casefold()] or facts
    # Explain with the narration's own dates, numbers and names; maps only establish place.
    cards = ''.join(
        f'<div class="house-fact k-pop" style="--d:{.1 + i * duration / (len(facts) + 1):.3f}s">'
        f'<div class="k-huge" style="font-size:{72 if len(f) > 4 else 112}px">{escape(f)}</div></div>'
        if any(c.isdigit() for c in f) else
        f'<div class="house-fact k-pop" style="--d:{.1 + i * duration / (len(facts) + 1):.3f}s">'
        f'<div class="k-title" style="font-size:{40 if len(f) > 14 else 56}px">{escape(f)}</div></div>'
        for i, f in enumerate(facts))
    if cards:
        cards = ('<div class="house-facts">' + cards + '</div>'
                 '<svg viewBox="0 0 460 40" aria-hidden="true"><path class="k-draw" pathLength="1" '
                 'd="M20 20H440" fill="none" stroke="var(--accent)" stroke-width="4" style="--t:' f'{duration:.2f}s"/></svg>')
    if cards:
        from .icon_assets import DEFAULTS, candidate_icons
        icon = next((n for n in candidate_icons([narration], limit=1) if n not in DEFAULTS), None)
        if photo:  # the person being talked about beats any illustration
            # Beside the facts, not above them: a portrait stacked over three fact cards ran past the
            # caption band (Jefferson, 2026-11-22) and failed the render check.
            facts_html, _, rule = cards.partition('</div><svg')
            cards = (f'<div class="house-row"><histold-photo id="{photo["id"]}" class="k-pop" '
                     f'style="width:170px;flex-shrink:0"></histold-photo>{facts_html}</div></div><svg{rule}')
        elif icon:  # a matched illustration above the facts
            cards = (f'<histold-icon name="{icon}" class="k-pop" style="width:150px;--d:.05s"></histold-icon>'
                     + cards)
    # Abstract chronological diagram when no geographic asset or fact is available.
    art = placeholders or cards or ('<svg viewBox="0 0 460 220" aria-label="Narration progression">'
        '<path d="M30 110H430" fill="none" stroke="var(--bone)" stroke-width="6"/>'
        + ''.join(f'<circle cx="{x}" cy="110" r="{r}" fill="var(--accent)" '
                  f'class="k-pulse" style="--t:1.8s;--d:{i*.3}s"/>'
                  for i, (x, r) in enumerate(((55, 24), (175, 34), (295, 24), (405, 34))))
        + '</svg>')
    html = ('<!doctype html><html><head><style>'
            '.k-stage{padding:128px 36px 24px;justify-content:flex-start;gap:20px}'
            '.house-copy{position:relative;width:100%;height:100px;flex-shrink:0}'
            '.house-beat{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;'
            'font:700 38px/1.12 var(--display);text-align:center;opacity:0;'
            'animation:house-beat var(--hold) linear var(--delay) both}'
            '@keyframes house-beat{0%{opacity:0;transform:translateY(8px)}1%{opacity:1}'
            '85%{opacity:1;transform:translateY(-4px)}100%{opacity:0;transform:translateY(-8px)}}'
            '.house-art{width:100%;transform-origin:center;animation:house-camera var(--scene) linear both}'
            '@keyframes house-camera{from{transform:scale(.88) translateX(-12px)}'
            'to{transform:scale(.98) translateX(6px)}}'
            '.house-art svg path{stroke:var(--parch);stroke-width:1.5;stroke-dasharray:18 10;'
            'animation:house-outline 1.5s linear infinite}'
            '@keyframes house-outline{to{stroke-dashoffset:-56}}'
            '.house-facts{display:flex;flex-direction:column;align-items:center;gap:14px;text-align:center}'
            '.house-fact{max-width:460px;overflow-wrap:anywhere}'
            '.house-row{display:flex;align-items:center;justify-content:center;gap:18px;text-align:center}'
            '.house-row .house-facts{flex:1;min-width:0}.house-row .house-fact{max-width:100%}'
            '.house-row .k-huge{font-size:72px!important}.house-art .k-icon{margin:0 auto 10px}'
            '.house-rail{height:8px;width:100%;background:var(--bone);overflow:hidden;flex-shrink:0}'
            '.house-rail::after{content:"";display:block;width:42%;height:100%;background:var(--accent);'
            'animation:house-progress 2s linear infinite alternate}'
            '@keyframes house-progress{from{transform:translateX(0)}to{transform:translateX(138%)}}'
            '</style></head><body><div class="k-stage" '
            f'style="--scene:{duration}s" aria-label="{escape(narration, quote=True)}">'
            '<div class="house-copy">' + labels + '</div><div class="house-art">' + art +
            '</div><div class="house-rail"></div></div></body></html>')
    html = bind_maps(html, maps)
    return html

_STOP = set('about after again against because before being below between could during every '
             'first found other their there these thing those through under until where which while '
             'would never still always people really actually today years'.split())


def key_words(narration: str, limit: int = 3) -> list[str]:
    """Longest content words, in spoken order, when the line has no dates, numbers or names."""
    words = [w.strip('.,;:!?"\'()').lower() for w in narration.split()]
    words = list(dict.fromkeys(w for w in words if len(w) >= 5 and w.isalpha() and w not in _STOP))
    keep = set(sorted(words, key=len, reverse=True)[:limit])
    return [w for w in words if w in keep]


_ARROW_ONLY = re.compile(r'<(div|span)\b[^>]*>\s*(?:&[rl]arr;|&[rl]Arr;|[→⇒➜➔➝⟶⟹↓←])\s*</\1>', re.I)


def strip_layout_arrows(html: str) -> str:
    """k-steps/k-cause draw their own arrows; drop arrow-only elements the model adds to them."""
    if 'k-steps' not in html and 'k-cause' not in html:
        return html
    return _ARROW_ONLY.sub('', html)


def key_facts(narration: str, limit: int = 3) -> list[str]:
    """Dates, numbers and proper names stated in the narration, in spoken order."""
    found = []
    pattern = (r'\b\d[\d,.]*(?:\s?%|\s(?:million|billion|thousand)\b|\s?(?:BC|BCE|AD|CE)\b)?'
               r'|(?<![.!?]\s)(?<!^)\b[A-Z][a-z]+(?:\s+(?:of\s+|the\s+)?[A-Z][a-z]+)*')
    for m in re.finditer(pattern, narration.strip()):
        fact = m.group(0).strip().rstrip('.,')
        if fact and fact not in found:
            found.append(fact)
    return found[:limit]


_SYSTEM = """You are a senior motion designer making the visuals for a narrated \
vertical YouTube Short on a history channel called Histold. The voiceover and \
captions are added later; you design one animated scene per narration segment.

HARD TECHNICAL RULES (scenes that break these are thrown away):
- Each scene is ONE complete, self-contained HTML document.
- Viewport is exactly {w}x{h} CSS px.
- Animate ONLY with CSS @keyframes animations, or element.animate() called \
synchronously in an inline <script> at load. No CSS transitions, no \
setTimeout/setInterval/requestAnimationFrame, no canvas, no video, no audio.
- Every animation starts at t=0 (use animation-delay to stage beats) and the \
scene must look finished and intentional at its stated duration. Use \
animation-fill-mode: both.
- No external images or scripts. Inline SVG is encouraged.
- The bottom 30% of the frame (y > {cap_y}px) is reserved for burned-in \
captions: keep it free of text and important detail (background texture only).

HOUSE KIT (already injected into every scene's <head> — do NOT redefine fonts, \
page size, background, grain or vignette; just use it and add scene-specific CSS):
- Vars: --ink --char --soot (backgrounds), --parch --bone --dim (readable text), \
--teal --sky --mint --gold --coral, --amber (gold alias), --verm (coral alias), \
--accent (teal by default), \
--display (Oswald), --serif (Cormorant italic).
- Layout: .k-stage = the safe area above captions (flex column, centered, gap). \
.k-bg = full-frame layer behind it; .k-grid = faint grid texture.
- Type: .k-kicker (small accent label with rules), .k-title (64px condensed caps), \
.k-huge (132px accent number), .k-serif (italic aside), .k-label, .k-accent.
- Objects: .k-card (parchment card), .k-stamp (rotated red stamp), .k-rule, \
.k-dot, .k-ring, .k-sil (silhouette fill for SVG).
- Counter: <span class="k-count" style="--to:515"></span> counts 0→515.
- Illustrations: <histold-icon name="NAME" class="k-pop" style="--d:.4s;width:150px;color:var(--gold)"></histold-icon> \
inserts a vetted, detailed illustration (it fills currentColor). Use ONLY names from the per-video \
icon list. Prefer them to hand-drawn SVG for people, objects, buildings, tools, animals and vehicles; \
combine 2-4 into a small diagram. Never draw your own figurative SVG when an icon fits.
- Explainer layouts (children reveal one by one every --gap, default .8s, starting at --d): \
.k-steps (a process, 2-4 steps, arrows added), .k-cause (cause => effect, 2 children), \
.k-compare (then/now or A/B, exactly 2 children), .k-timeline (2-4 children, each <b>date</b> + label). \
Each child = one icon + one short .k-label. Arrows are drawn automatically: never add arrow \
characters or arrow elements inside these layouts. Use one whenever the narration explains how or why \
something happened, a process, a change, a comparison or a sequence of dates.
- Motion classes (stagger with style="--d:.4s", length with --t): k-rise, \
k-fade, k-pop, k-wipe, k-slam (stamp; tilt via --r), k-draw (SVG stroke with \
pathLength="1"), k-grow (bar scaleX), k-count, k-pan (slow camera move: \
--x0 --y0 --s0 → --x1 --y1 --s1), k-pulse, k-spin, k-ringout (loops). \
One element = one motion class; nest wrappers to combine.

EXAMPLE of the quality bar — narration "In four days in 1666, the Great Fire \
of London destroyed 13,200 houses." (3.5s):
<example>
{example}
</example>

CREATIVE DIRECTION:
- Use the approved blue/teal family, with cyan, mint, small gold or coral accents. \
No purple, sepia wash or brown/orange-dominated scenes. The renderer supplies \
each scene's palette; use CSS variables rather than hardcoded background/text colors. \
Use two or three coordinated colors for meaningful objects and diagrams, not a rainbow. \
- Editorial documentary feel, like a premium history explainer. Every scene \
needs depth: a background layer (silhouette, map, diagram, grid) with slow \
motion, plus a foreground payoff (number, date, name, stamp).
- Open each scene on its payoff. No intros. Movement starts in the first 0.3s, \
and something keeps moving until the end.
- Never open on a standalone static map or narration slide. Integrate geography \
with animated outlines, meaningful diagram builds, timed emphasis and short labels. \
A tiny camera zoom or ambient background drift alone is insufficient. Develop \
the foreground throughout every scene, including the first spoken line.
- Show, don't transcribe: maps, timelines, counters, silhouettes, diagrams, \
dates, names and numbers. On-screen text is short (max ~6 words per element). \
The narration is already captioned, so do not repeat it.
- Vary the composition from scene to scene; don't reuse one layout.
- Only state facts that appear in the narration. Never invent dates, numbers \
or quotes. Draw people as simple silhouettes or icons, never realistic faces; \
supplied <histold-photo> portraits are the only real faces allowed.
- Be economical: no comments, compact CSS, no unused rules. Keep each scene under ~6,000 characters.
- LAYOUT (each scene is measured automatically; overlaps and clipping get flagged):
  * Put ALL text inside .k-stage, in normal flex flow, so it stacks without \
overlapping. Absolute positioning is for decorative, text-free layers in .k-bg only.
  * No text element wider than {w_text}px. A .k-huge number of 5+ characters \
needs a smaller font-size; .k-title lines max ~14 characters at 64px.
  * Keep tall or busy .k-bg art out from behind text: put it below the text \
block (y 440-{cap_y}px) or along the edges, never across a title or number.
  * Every element sits fully inside the frame with a 24px margin; nothing \
clipped at the edges, nothing in the caption band.

OUTPUT FORMAT: for every segment, emit exactly
<scene index="N">
<!doctype html>...full document...
</scene>
in order, with nothing else between scenes."""


def segment_windows(segments: list[str], words: list, total: float) -> list[tuple[float, float]]:
    """(start, end) seconds per segment, aligned to the voiceover's word timings.

    Segments are mapped onto the TTS word list by cumulative word count,
    rescaled because TTS tokenisation differs slightly from str.split(). The
    last segment runs to `total`.
    """
    counts = [max(len(s.split()), 1) for s in segments]
    n_script = sum(counts)
    starts, acc = [], 0
    for c in counts:
        k = min(round(acc * len(words) / n_script), len(words) - 1) if words else 0
        starts.append(words[k].start if words and acc else 0.0)
        acc += c
    ends = starts[1:] + [total]
    return [(s, max(e, s + 0.5)) for s, e in zip(starts, ends)]


def sample_times(duration: float, fps: int, cues: list[dict]) -> list[float]:
    final = max(0, (round(duration * fps) - 1) / fps)
    return sorted({0.0, min(final, duration / 2), final,
                   *[min(final, t) for t in (.15, .3)],
                   *[min(final, n * .75) for n in range(1, int(duration / .75) + 1)],
                   *[min(final, max(0, float(c['time']))) for c in cues],
                   *[min(final, float(t)) for t in range(2, int(duration), 2)]})


def summarize_motion(differences: list[float], times: list[float], limit: float = 1.5) -> list[str]:
    idle = 0.0
    for difference, start, end in zip(differences, times, times[1:]):
        idle = idle + end - start if difference < .002 else 0
        if idle >= limit:
            return ['static_foreground']
    return []


# Large framed boxes (cards, panels, screens, chart areas) a viewer reads as containers.
_PANEL_JS = """() => [...document.querySelectorAll('.k-stage *')].filter(e => !e.closest('.histold-painting')).map(e => {
  const r = e.getBoundingClientRect(), tag = e.tagName.toLowerCase(), s = getComputedStyle(e);
  if (r.width < 140 || r.height < 90 || r.width > innerWidth * .97) return null;
  for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
    const c = getComputedStyle(n); if (c.display === 'none' || c.visibility === 'hidden' || +c.opacity < .5) return null; }
  let framed = false;
  if (tag === 'rect') framed = (s.fill !== 'none' && +s.fillOpacity > .3) || (s.stroke !== 'none' && parseFloat(s.strokeWidth) >= 1.5);
  else if (!(e instanceof SVGElement)) framed = (s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== 'transparent')
    || parseFloat(s.borderTopWidth) >= 1.5 || s.boxShadow !== 'none';
  if (!framed || r.bottom > innerHeight * .82) return null;
  return {x: r.left, y: r.top, w: r.width, h: r.height};
}).filter(Boolean)"""


def _panel_is_empty(shot, box: dict, css_width: float) -> bool:
    """True when the inside of a framed box shows no content: near-flat pixels, nothing drawn on it."""
    import numpy as np
    scale = shot.width / max(1.0, css_width)
    x0, y0 = (box['x'] + box['w'] * .12) * scale, (box['y'] + box['h'] * .15) * scale
    x1, y1 = (box['x'] + box['w'] * .88) * scale, (box['y'] + box['h'] * .85) * scale
    if x1 - x0 < 20 or y1 - y0 < 20:
        return False
    inner = np.asarray(shot.crop((int(x0), int(y0), int(x1), int(y1))), dtype=float) / 255
    marked = np.abs(inner - np.median(inner)) > .06  # strokes, text, shapes on the panel
    return float(marked.mean()) < .004


def inspect_scene(page, html: str, duration: float, fps: int, cues: list[dict], branding: bool) -> dict:
    """Inspect actual timeline samples; ambient film effects cannot satisfy motion checks."""
    import io
    import numpy as np
    from PIL import Image
    page.set_content(html, wait_until='load')
    page.evaluate('async () => { await document.fonts.ready; document.getAnimations().forEach(a => a.pause()); }')
    page.add_style_tag(content='html::before,html::after{visibility:hidden!important}')
    errors, differences, previous = [], [], None
    visible_samples = []
    empty_since: dict = {}
    seen_empty: set = set()
    times = sample_times(duration, fps, cues)

    def empty_panels(page, shot):
        found = []
        for box in page.evaluate(_PANEL_JS):
            if _panel_is_empty(shot, box, page.viewport_size['width']):
                key = tuple(round(v / 8) for v in (box['x'], box['y'], box['w'], box['h']))
                found.append(key)
                seen_empty.add(key)
        return found
    for time in times:
        page.evaluate("t => document.getAnimations().forEach(a => {a.currentTime = (a.animationName || '').startsWith('kit-fx-') ? 0 : t})", time * 1000)
        errors.extend(f'{time:.2f}s: {e}' for e in page.evaluate(_LINT_JS))
        errors.extend(f'{time:.2f}s: {e}' for e in page.evaluate(_COVER_JS))
        if branding:
            # Judge the text itself, not the boxes that hold it: a wrapper whose padding reaches the logo
            # area while its words sit lower used to reject good scenes (2026-11-23).
            collisions = page.evaluate("""() => [...document.querySelectorAll('.k-stage *')].filter(e => {
              if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) return false;
              for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
                const s = getComputedStyle(n); if (s.display === 'none' || s.visibility === 'hidden' || +s.opacity < 0.05) return false; }
              const g = document.createRange(); g.selectNodeContents(e); const r = g.getBoundingClientRect();
              return r.width > 1 && r.left<innerWidth*.17 && r.right>innerWidth*.045 && r.top<innerHeight*.12 && r.bottom>innerHeight*.045;
            }).length""")
            if collisions:
                errors.append(f'{time:.2f}s: text overlaps HISTOLD safe area')
        shot = Image.open(io.BytesIO(page.screenshot(type='png'))).convert('L')
        frame = np.asarray(shot.resize((108, 192)), dtype=float) / 255
        if time >= .5:
            for key in empty_panels(page, shot):
                empty_since.setdefault(key, time)
                if time - empty_since[key] >= 1.0:
                    errors.append(f'{empty_since[key]:.2f}s: a framed panel stays empty for over a second '
                                  '(bring it in with its content, or start it holding a first state)')
                    empty_since[key] = float('inf')
            for key in [k for k in empty_since if k not in seen_empty]:
                empty_since.pop(key)
            seen_empty.clear()
        if previous is not None:
            # Share of pixels that visibly changed: a moving label or diagram counts even when
            # the frame-wide mean barely moves (that mean rejected our own reference scene).
            differences.append(float(np.mean(np.abs(frame - previous) > .04)))
        previous = frame
        visible_samples.append(page.evaluate("""() => [...document.querySelectorAll('.k-stage *, svg path, svg circle, svg rect, svg polygon')].some(e => {
          const r=e.getBoundingClientRect(); let visible=true;
          for(let n=e;n&&n.nodeType===1;n=n.parentElement){const s=getComputedStyle(n);if(s.display==='none'||s.visibility==='hidden'||+s.opacity<.05)visible=false;}
          return visible && r.width>2 && r.height>2 && r.right>0 && r.left<innerWidth && r.bottom>0 && r.top<(innerHeight - (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--caption-reserve')) || innerHeight * .3)) &&
            (['path','circle','rect','polygon'].includes(e.tagName.toLowerCase())||[...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()));
        })"""))
    # An opening reveal may begin invisible, but later blank samples are defects.
    for time, visible in zip(times, visible_samples):
        if time >= .3 and not visible:
            errors.append(f'{time:.2f}s: Scene has no visible foreground content')
    if not any(visible_samples):
        errors.append('Scene has no visible foreground content')
    if 'data-map-id=' in html:
        # Independently sample the establishing labels; a hidden placeholder is not a map.
        held = 0.0
        for tick in range(int(min(duration, 5) * 4) + 1):
            time = min(tick / 4, max(0, duration - 1 / fps))
            page.evaluate("t => document.getAnimations().forEach(a => {a.currentTime = (a.animationName || '').startsWith('kit-fx-') ? 0 : t})", time * 1000)
            visible = page.evaluate("""() => [...document.querySelectorAll('[data-map-id]')].every(e => {
              for(let n=e;n&&n.nodeType===1;n=n.parentElement){const s=getComputedStyle(n);if(s.display==='none'||s.visibility==='hidden'||+s.opacity<.9)return false;}
              const r=e.getBoundingClientRect();return r.width>5&&r.height>5&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=(innerHeight - (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--caption-reserve')) || innerHeight * .3));
            })""")
            held = held + .25 if visible else 0
            if held >= 2.25:
                break
        if held < 2.25:
            errors.append('Required map outlines and labels are not visible for two seconds')
    if duration >= .3 and sum(d for d, t in zip(differences, times[1:]) if t <= .3) < .002:
        errors.append('static_opening')
    # A built-up scene may hold its payoff briefly; only a long freeze is a defect.
    warnings = []
    if summarize_motion(differences, times, limit=3.0):
        errors.append('static_foreground')
    elif summarize_motion(differences, times):
        warnings.append('brief_static_hold')
    return {'errors': sorted(set(errors)), 'warnings': warnings, 'sample_times': times}


# Animated establishing maps (ideas adapted from map-motion, SpaceZephyr, MIT; our own vetted Natural Earth
# outlines, no tiles or keys): a short fly-in, the outline drawing on, the land filling, then locator pins
# dropping with a ripple. Names avoid kit-fx- so the checks count them as real motion.
_MAP_MOTION_CSS = (
    '<style id="histold-map-motion">'
    '.histold-map svg{overflow:hidden!important}'
    '.histold-map .hm-cam{transform-box:view-box;transform-origin:50% 50%;animation:hm-fly 1.6s cubic-bezier(.2,.7,.2,1) both}'
    '@keyframes hm-fly{from{transform:scale(1.3)}to{transform:scale(1)}}'
    '.histold-map .hm-cam path.hm-land{stroke:currentColor;stroke-dasharray:1;stroke-dashoffset:1;fill-opacity:0;'
    'animation:hm-draw 1.2s ease-out var(--hd,0s) both,hm-fill .7s ease-out calc(var(--hd,0s) + .9s) both}'
    '@keyframes hm-draw{to{stroke-dashoffset:0}}@keyframes hm-fill{to{fill-opacity:1}}'
    '.histold-map .hm-drop{transform-origin:0 0;animation:hm-drop .45s cubic-bezier(.3,1.7,.5,1) var(--pd,2s) both}'
    '@keyframes hm-drop{from{transform:scale(0)}to{transform:scale(1)}}'
    '.histold-map .hm-ripple{transform-origin:0 0;fill:none;stroke:var(--parch);opacity:0;'
    'animation:hm-ripple 1.6s ease-out calc(var(--pd,2s) + .3s) infinite}'
    '@keyframes hm-ripple{from{transform:scale(.4);opacity:.9}to{transform:scale(2.6);opacity:0}}'
    '</style>')


def _view_box(svg: str) -> tuple[float, float]:
    found = re.search(r'viewBox="\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)"', svg)
    return (float(found.group(1)), float(found.group(2))) if found else (480.0, 366.0)


def _map_pins(asset: dict, width: float, size: float | None = None) -> str:
    """Locator pins for verified coordinates inside this map's extent (equirectangular, 6 px/degree)."""
    from html import escape
    extent = asset.get('extent')
    if not extent or not asset.get('pins'):
        return ''
    west, south, east, north = extent
    size = size or width * .022
    marks = []
    for n, pin in enumerate(asset['pins'][:3]):
        lon, lat = pin['lon'], pin['lat']
        if not (west <= lon <= east and south <= lat <= north):
            continue
        x, y = (lon - west) * 6, (north - lat) * 6
        delay = 2.1 + n * .5
        label = escape(str(pin['label'])[:28])
        anchor = 'end' if x > width * .7 else 'start'
        dx = -size * 1.6 if anchor == 'end' else size * 1.6
        marks.append(
            f'<g transform="translate({x:.2f} {y:.2f})" style="--pd:{delay:.2f}s">'
            f'<circle class="hm-ripple" r="{size:.2f}" stroke-width="{size * .25:.2f}"/>'
            f'<g class="hm-drop"><path d="M0 0 C{-size:.2f} {-size * 1.4:.2f} {-size:.2f} {-size * 2.6:.2f} 0 {-size * 2.6:.2f} '
            f'C{size:.2f} {-size * 2.6:.2f} {size:.2f} {-size * 1.4:.2f} 0 0Z" fill="var(--parch)" stroke="var(--ink)" '
            f'stroke-width="{size * .2:.2f}"/><circle cy="{-size * 1.9:.2f}" r="{size * .45:.2f}" fill="var(--ink)"/>'
            f'<text x="{dx:.2f}" y="{-size * .9:.2f}" text-anchor="{anchor}" font-size="{size * 2.1:.2f}" '
            f'fill="var(--parch)" stroke="var(--ink)" stroke-width="{size * .5:.2f}" paint-order="stroke">{label}</text></g></g>')
    return ''.join(marks)


def _land(path: str) -> str:
    return path.replace('<path', '<path class="hm-land" pathLength="1"', 1)


def _animate_svg(svg: str, asset: dict) -> str:
    """Wrap a vetted map SVG's paths in the camera group and add pins; geometry is untouched."""
    width, height = _view_box(svg)
    opened = re.search(r'<svg\b[^>]*>', svg)
    body_end = svg.rfind('</svg>')
    inner = re.sub(r'<path\b[^>]*/>', lambda m: _land(m.group(0)), svg[opened.end():body_end])
    return (svg[:opened.end()] + f'<g class="hm-cam" stroke-width="{width * .006:.2f}">' + inner
            + _map_pins(asset, width, height * .075) + '</g>' + svg[body_end:])  # cards are 180px tall


# Rich establishing maps: Natural Earth II shaded relief with neighbours, rivers, lakes and a graticule,
# themed to the scene style (assets built offline by scripts/build_rich_maps.py; all public domain).
_RICH_DIR = Path(__file__).resolve().parent.parent / 'assets' / 'maps' / 'rich'
_THEMES = {'flatlit': 'dark', 'papercut': 'vintage', 'inkfolk': 'ink', 'cartoon': 'comic'}
_RICH_CSS = (
    '<style id="histold-rich-map">'
    '.hm-rich{position:relative;width:100%;border-radius:12px;overflow:hidden;border:2px solid color-mix(in srgb,var(--ink) 70%,transparent);'
    '--hm-line:rgba(45,30,15,.55);--hm-water:#4f7f9a;--hm-grat:rgba(45,30,15,.2);background:var(--ink)}'
    '.hm-rich[data-theme=dark]{--hm-line:rgba(255,255,255,.42);--hm-water:#3a7593;--hm-grat:rgba(255,255,255,.13)}'
    '.hm-rich[data-theme=vintage]{--hm-water:#6d8584}'
    '.hm-rich[data-theme=ink]{--hm-line:rgba(25,25,25,.6);--hm-water:#7d8e96;--hm-grat:rgba(25,25,25,.16);background:var(--parch)}'
    '.hm-rich[data-theme=comic]{border:4px solid var(--ink);box-shadow:4px 5px 0 var(--ink);--hm-line:rgba(23,17,27,.68);--hm-water:#3e8ec4;--hm-grat:rgba(23,17,27,.18)}'
    '.hm-rich svg{display:block;width:100%;height:auto;overflow:hidden!important}'
    '.hm-rich .hm-relief{filter:saturate(.92)}'
    '.hm-rich[data-theme=dark] .hm-relief{filter:brightness(.45) saturate(.65) contrast(1.15)}'
    '.hm-rich[data-theme=vintage] .hm-relief{filter:sepia(.6) saturate(.75) contrast(.95) brightness(1.04)}'
    '.hm-rich[data-theme=ink] .hm-relief{filter:grayscale(1) contrast(1.2) brightness(1.18);opacity:.5}'
    '.hm-rich[data-theme=comic] .hm-relief{filter:saturate(1.25) contrast(1.14) brightness(1.04)}'
    '.hm-rich .hm-cam{transform-box:view-box;animation:hm-dive 7s cubic-bezier(.2,.6,.3,1) both}'
    '@keyframes hm-dive{from{transform:scale(1)}to{transform:scale(1.1)}}'
    '.hm-rich .hm-grat{fill:none;stroke:var(--hm-grat);stroke-width:calc(var(--u)*.8);stroke-dasharray:calc(var(--u)*4) calc(var(--u)*4)}'
    '.hm-rich .hm-nbr{fill:none;stroke:var(--hm-line);stroke-width:calc(var(--u)*.9);stroke-linejoin:round}'
    '.hm-rich .hm-river{fill:none;stroke:var(--hm-water);stroke-width:calc(var(--u)*1.1);opacity:.85;stroke-linecap:round}'
    '.hm-rich .hm-lake{fill:var(--hm-water);opacity:.85}'
    '.histold-map.hm-rich .hm-cam path.hm-land{stroke:currentColor;stroke-dasharray:1;stroke-dashoffset:1;fill-opacity:0;stroke-width:calc(var(--u)*2.6);stroke-linejoin:round;'
    'filter:drop-shadow(0 0 calc(var(--u)*5) currentColor);fill:currentColor;'
    'animation:hm-draw 1.4s ease-out var(--hd,0s) both,hm-tint .8s ease-out calc(var(--hd,0s) + 1s) both}'
    '@keyframes hm-tint{from{fill-opacity:0}to{fill-opacity:.32}}'
    '.hm-rich .hm-name{font:700 calc(var(--u)*17px)/1 var(--display);fill:var(--parch);stroke:var(--ink);'
    'stroke-width:calc(var(--u)*4);paint-order:stroke;animation:hm-pop .4s cubic-bezier(.3,1.6,.5,1) calc(var(--hd,0s) + 1.3s) both;transform-box:fill-box;transform-origin:50% 50%}'
    '@keyframes hm-pop{from{transform:scale(0);opacity:0}to{transform:scale(1);opacity:1}}'
    '.hm-rich .hm-coord{position:absolute;left:10px;bottom:10px;padding:5px 9px 6px;border-radius:5px;background:var(--ink);'
    'color:var(--parch);font:700 13px/1 var(--body);letter-spacing:.03em;animation:hm-pop .35s cubic-bezier(.3,1.6,.5,1) 2.6s both}'
    '.hm-rich .hm-credit{position:absolute;right:8px;bottom:6px;font:600 9px/1 var(--body);color:#fff;opacity:.7;'
    'text-shadow:0 0 3px #000}'
    '</style>')


def _rich(map_id: str) -> dict | None:
    """The rich asset for a vetted map, checked against its recorded hashes; None if it is missing."""
    import base64
    import hashlib
    try:
        index = json.loads((_RICH_DIR / 'index.json').read_text(encoding='utf-8'))
        entry = index[map_id]
        raw = (_RICH_DIR / entry['json']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['json_sha256']:
            return None
        record = json.loads(raw.decode('utf-8'))
        image = (_RICH_DIR / record['relief']).read_bytes()
        if hashlib.sha256(image).hexdigest() != record['relief_sha256']:
            return None
        record['relief_b64'] = base64.b64encode(image).decode('ascii')
        return record
    except (OSError, KeyError, ValueError):
        return None


def _map_theme(html: str) -> str:
    from .cinematic_motion import scene_style, tagged_style
    return _THEMES.get(tagged_style(html) or scene_style(), 'relief')


def _coord_text(pin: dict) -> str:
    lat, lon = pin['lat'], pin['lon']
    return f"{abs(lat):.2f}° {'N' if lat >= 0 else 'S'} · {abs(lon):.2f}° {'E' if lon >= 0 else 'W'}"


def _rich_card(group: list[dict], theme: str, labels: bool = True) -> str | None:
    """One themed map for maps that share a projection (a country and its states, or a single map)."""
    from html import escape
    records = [_rich(a['map_id']) for a in group]
    if any(r is None for r in records):
        return None
    base = next((r for r, a in zip(records, group) if a['map_id'] == 'united_states'), records[0])
    if any((r['width'], r['height']) != (base['width'], base['height']) for r in records):
        return None
    width, height = base['width'], base['height']
    unit = width / 470
    focus = next((r['focus'] for r, a in zip(records, group) if a['map_id'] in ('minnesota', 'washington')), base['focus'])
    subjects = []
    for record, asset in zip(records, group):
        state = asset['map_id'] in ('minnesota', 'washington')
        color = 'var(--gold)' if state else 'var(--bone)' if asset['map_id'] == 'canada' else 'var(--accent)'
        name = (f'<text class="hm-name" x="{record["focus"][0]}" y="{record["focus"][1]}" text-anchor="middle">'
                f'{escape(asset.get("label", ""))}</text>') if labels and asset.get('label') else ''
        subjects.append(f'<g data-map-id="{escape(asset["map_id"])}" color="{color}" style="--hd:{1.2 if state else 0}s">'
                        f'<path class="hm-land" pathLength="1" d="{record["subject"]}"/>{name}</g>')
    pins_from = [a for a in group if a.get('pins')]
    pin_marks = ''.join(_map_pins({'extent': base['extent'], 'pins': a['pins']}, width, unit * 9) for a in pins_from[:1])
    first_pin = pins_from[0]['pins'][0] if pins_from and pins_from[0]['pins'] else None
    coord = f'<div class="hm-coord">{escape(_coord_text(first_pin))}</div>' if first_pin else ''
    return (f'<div class="histold-map hm-rich" data-theme="{theme}">'
            f'<svg viewBox="0 0 {width} {height}" style="--u:{unit:.3f}" role="img" aria-label="Present-day geography">'
            f'<g class="hm-cam" style="transform-origin:{focus[0]}px {focus[1]}px">'
            f'<image class="hm-relief" href="data:image/jpeg;base64,{base["relief_b64"]}" width="{width}" height="{height}" preserveAspectRatio="none"/>'
            f'<path class="hm-grat" d="{base["graticule"]}"/><path class="hm-lake" d="{base["lakes"]}"/>'
            f'<path class="hm-river" d="{base["rivers"]}"/><path class="hm-nbr" d="{base["neighbours"]}"/>'
            + ''.join(subjects) + pin_marks + '</g></svg>'
            f'{coord}<div class="hm-credit">Present-day · Natural Earth</div></div>')


def attach_pins(maps: list[dict], research: dict) -> None:
    """Give each map the research locations that carry coordinates inside its extent (up to three)."""
    for asset in maps:
        west, south, east, north = asset.get('extent') or (0, 0, 0, 0)
        pins = []
        for location in research.get('locations', []) or []:
            if not isinstance(location, dict):
                continue
            lat, lon = location.get('lat'), location.get('lon')
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and west <= lon <= east and south <= lat <= north:
                pins.append({'label': str(location.get('pin_label') or location.get('name', '')).split(',')[0].strip(),
                             'lat': float(lat), 'lon': float(lon)})
        asset['pins'] = pins[:3]


def bind_maps(html: str, assets: list[dict]) -> str:
    """Replace map placeholders with pinned geometry; the model never authors these paths."""
    from html import escape
    tokens = [f'<histold-map id="{a["map_id"]}"></histold-map>' for a in assets]
    if any(token in html for token in tokens):
        theme = _map_theme(html)
        shared = [a for a in assets if a['map_id'] in {'canada', 'united_states', 'washington', 'minnesota'}]
        groups = ([shared] if shared else []) + [[a] for a in assets if a not in shared]
        cards = [_rich_card(g, theme) for g in groups]
        if cards and all(cards):
            bundle = _MAP_MOTION_CSS + _RICH_CSS + (cards[0] if len(cards) == 1 else
                '<div style="display:flex;flex-direction:column;gap:10px;width:100%">' + ''.join(cards) + '</div>')
            placed = False
            for token in tokens:
                if token in html:
                    html = html.replace(token, bundle if not placed else '')
                    placed = True
            return re.sub(r'<histold-map\b[^>]*>\s*</histold-map>', '', html)
    if any(token in html for token in tokens) and any(
            a['map_id'] not in {'canada', 'united_states', 'washington', 'minnesota'} for a in assets):
        # Different extents need separate viewports; overlaying would invent relative positions.
        cards = []
        for asset in assets:
            svg = _animate_svg(asset['svg'], asset).replace('<svg ', '<svg style="display:block;width:100%;height:180px;color:var(--accent)" ', 1)
            cards.append(f'<div data-map-id="{escape(asset["map_id"])}" style="flex:1 1 150px;min-width:0;text-align:center">'
                         f'{svg}<div style="font-size:16px;color:var(--parch)">{escape(asset["label"])}</div></div>')
        bundle = _MAP_MOTION_CSS+'<div class="histold-map" style="width:100%"><div style="display:flex;flex-wrap:wrap;gap:12px">'+''.join(cards)+'</div><div class="k-label" style="font-size:10px">Present-day establishing geography · separate extents</div></div>'
        placed = False
        for token in tokens:
            if token in html:
                html = html.replace(token, bundle if not placed else '')
                placed = True
    elif any(token in html for token in tokens):
        labels = {'canada': (190, 135), 'united_states': (200, 294),
                  'washington': (62, 214), 'minnesota': (245, 235)}
        groups = []
        for asset in sorted(assets, key=lambda a: a['map_id'] in ('minnesota', 'washington')):
            x, y = labels[asset['map_id']]
            path = _land(re.search(r'<path\b.*?/>', asset['svg']).group(0))
            color = 'var(--gold)' if asset['map_id'] in ('minnesota', 'washington') else 'var(--bone)' if asset['map_id'] == 'canada' else 'var(--accent)'
            state = asset['map_id'] in ('minnesota', 'washington')  # the region draws after the country
            groups.append(f'<g data-map-id="{asset["map_id"]}" color="{color}" style="--hd:{1.1 if state else 0}s">{path}'
                          f'<text x="{x}" y="{y}" text-anchor="middle" fill="var(--parch)" stroke="var(--ink)" '
                          f'stroke-width="3" paint-order="stroke" font-size="14">{escape(asset["label"])}</text></g>')
        pins = ''.join(_map_pins(a, 480) for a in assets if a['map_id'] in ('united_states', 'canada'))
        bundle = _MAP_MOTION_CSS+'<div class="histold-map" style="width:100%"><svg viewBox="0 0 480 366" role="img" aria-label="Present-day establishing geography"><g class="hm-cam" stroke-width="2">'+''.join(groups)+pins+'</g></svg><div class="k-label" style="font-size:10px">Present-day continental context</div></div>'
        placed = False
        for token in tokens:
            if token in html:
                html = html.replace(token, bundle if not placed else '')
                placed = True
    # Drop requests for maps we have not vetted rather than discarding the whole scene.
    return re.sub(r'<histold-map\b[^>]*>\s*</histold-map>', '', html)


def ensure_opening_maps(html: str, maps: list[dict]) -> str:
    """Insert required establishing-map placeholders the model forgot, at the top of .k-stage."""
    missing = ''.join(f'<histold-map id="{a["map_id"]}"></histold-map>' for a in maps
                      if f'<histold-map id="{a["map_id"]}"></histold-map>' not in html)
    if not missing:
        return html
    return re.sub(r'(<div[^>]*class="[^"]*\bk-stage\b[^"]*"[^>]*>)', lambda m: m.group(1) + missing, html, count=1)


def _request_scenes(cfg: Config, title: str, segs: list, windows, w: int, h: int, indices=None) -> dict[int, str]:
    import anthropic

    if indices is None and w > h and cfg.get('video.claude_motion.style') == 'cinematic_2d' and len(segs) > 3:
        scenes = {}
        for start in range(0, len(segs), 3):
            selected = range(start, min(start + 3, len(segs)))
            scenes.update(_request_scenes(cfg, title, segs, windows, w, h, selected))
        return scenes
    from . import plan_ai
    if indices is None and plan_ai.enabled(cfg) and len(segs) > 2:
        # Plan replies are capped well below the API's, so ask for two scenes at a time, several
        # batches at once. Each worker gets a copy of the run's context so usage still reaches Studio HQ.
        import contextvars
        from concurrent.futures import ThreadPoolExecutor
        batches = [range(start, min(start + 2, len(segs))) for start in range(0, len(segs), 2)]
        workers = max(1, min(len(batches), int(cfg.get('local_ai.parallel_scenes', 3))))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(contextvars.copy_context().run, _request_scenes, cfg, title, segs, windows, w, h, batch)
                       for batch in batches]
            scenes = {}
            for future in futures:
                scenes.update(future.result())
        return scenes
    requested = list(range(len(segs)) if indices is None else indices)
    lines = [f"Video title: {title}", ""]
    if indices is not None:
        lines.append(f'Return only scenes {requested}, using these original episode indices.')
    design = cfg.get('production.design')
    if design:
        lines.append(f"Episode design: {design['name']}. {design['visuals']}. Use this treatment "
                     "throughout, with varied compositions. Show the twist in scene zero at time 0 "
                     "with a concrete visual already on screen. Skip introductory title cards.")
    board = cfg.get('production.storyboard')
    if board:
        board = {**board, 'scenes': [{**scene, 'scene_id': scene['segment_id']} for scene in board['scenes']
                                    if scene['segment_id'] in requested]}
        lines.append('Measured storyboard with ZERO-BASED scene IDs (scene-local word/cue seconds drive animation delays):\n' + json.dumps(board))
        lines.append('Use reveal cues for meaningful development every 2–4 seconds. Hold key labels at least two seconds. '
                     'Reserve upper-left x=4.5%-17%, y=4.5%-12% for the small translucent HISTOLD logo. '
                     'Use present-day maps only as establishing context; never invent historical borders.')
    maps = cfg.get('production.map_assets', [])
    editorial = cfg.get('production.editorial')
    if editorial:
        trial=bool(editorial.get('growth_trial'))
        lines.append(('YouTube Shorts' if editorial.get('primary_platform')=='youtube' else 'Facebook')+
                     ' world-history series: ' + editorial['series']['name'] +
                     '. Establish the specific opening subject immediately with a readable map, object, '
                     'diagram or meaningful comparison. Prefer original explanatory visuals to generic stock. '
                     'Use large high-contrast labels, hold important labels long enough to read and avoid flashing '
                     'or decorative rapid cuts. '+('Do not start with a series card; show the subject from the first frame. ' if trial or design else
                     'Keep the series name as a short readable opening label. ')+
                     'Distinguish illustrative reconstructions from archival evidence; never invent archival photographs.')
        opening=cfg.get('production.editorial_opening_visual')
        if trial and opening:
            lines.append('Selected opening visual (editorial suggestion, not historical evidence): '+str(opening)+
                         '. Build this clear explanatory view in scene 0, aligned with the narration. Avoid generic scenery.')
    if maps and 0 in requested:
        lines.append('Verified map IDs (OPTIONAL): ' + ', '.join(a['map_id'] for a in maps) +
                     '. A map is not required. Use one only in a scene whose narration names that place and where '
                     'seeing where it is genuinely helps the story; otherwise show the subject itself (object, '
                     'machine, building, diagram) and no map. When you do use one, place the exact placeholder '
                     '<histold-map id="MAP_ID"></histold-map> inside .k-stage at readable size, clear of other artwork. '
                     'These are present-day establishing outlines; world maps use separate extents and North American country/state maps share a projection. '
                     'The binding supplies the geometry and layout. Keep labels readable for >=2 seconds '
                     'while animating outlines, emphasis and story graphics from the first frame; do not wait '
                     'for a static establishing shot before starting the action. '
                     'Do not draw substitute map paths, invented routes or unsupported borders.')
    portraits = cfg.get('production.portraits', [])
    if portraits:
        lines.append('Archival portraits (real, licence-checked): ' + '; '.join(
            f'id={p["id"]} = {p["name"]} ({p["years"]})' for p in portraits) +
            '. When the narration names that person, show <histold-photo id="ID" class="k-rise" '
            'style="width:260px"></histold-photo> inside .k-stage, readable for at least 2 seconds, with a short '
            'label of who they are. The binding adds the frame, name and dates. Never draw their face yourself. '
            'Show each portrait in at most two scenes.')
    from .icon_assets import candidate_icons
    icons = candidate_icons([title] + [f"{seg.narration} {' '.join(seg.keywords)}" for seg in segs])
    lines.append('Icon list for <histold-icon name="...">: ' + ', '.join(icons) +
                 '. Aim for an icon or explainer layout in most scenes.')
    for i in requested:
        seg, (s, e) = segs[i], windows[i]
        lines.append(
            f"Segment {i} — beat: {seg.beat or 'n/a'} — duration: {e - s:.1f}s\n"
            f"Narration: {seg.narration.strip()}\n"
            f"Visual keywords: {', '.join(seg.keywords[:4])}\n"
        )
    system = _SYSTEM.format(w=w, h=h, cap_y=int(h * 0.7), w_text=w - 72, example=_EXAMPLE.strip())
    if cfg.get('video.claude_motion.style') == 'cinematic_2d':
        from .cinematic_motion import system_prompt
        system = system_prompt(w, h, design)
    from . import plan_ai
    if plan_ai.enabled(cfg):
        # Owner's plans (Claude Code / Codex) instead of paid API credits.
        text, _ = plan_ai.complete(cfg, 'scenes', "\n".join(lines), system=system, json_reply=False)
        scenes = {i: html for i, html in parse_scenes(text, len(segs)).items() if i in requested}
        print(f"  plan scenes: {len(scenes)}/{len(requested)} requested scenes returned")
        for index in sorted(set(requested) - scenes.keys()):
            request = "\n".join(lines) + f"\nReturn ONLY these missing zero-based scene IDs: {[index]}. Return complete HTML documents, not a continuation of partial HTML."
            recovered = {int(i): html for i, html in _SCENE_RE.findall(
                plan_ai.complete(cfg, 'scenes', request, system=system, json_reply=False)[0])}
            if index not in recovered and len(recovered) == 1:
                recovered = {index: next(iter(recovered.values()))}  # one scene asked, one returned: numbering differs
            if index not in recovered:
                raise RuntimeError(f"Scene {index} generation incomplete on the owner's plans")
            scenes[index] = recovered[index]
        return scenes
    # Writing every scene can take well over the SDK's 10-min default, with long
    # quiet stretches while the model thinks; summarized thinking keeps bytes flowing.
    client = anthropic.Anthropic(api_key=env("ANTHROPIC_API_KEY"), timeout=1800, max_retries=1)
    with studio_stream('anthropic', 'motion_generation', None, client.beta.messages.stream,
        model=cfg.get("video.claude_motion.model", "claude-sonnet-5-5"),
        max_tokens=int(cfg.get("video.claude_motion.max_tokens", 30000)),
        thinking={"type": "adaptive", "display": "summarized"},
        output_config={"effort": cfg.get("video.claude_motion.effort", "medium")},
        betas=["server-side-fallback-2026-07-01"],
        extra_body={"fallbacks": "default"},
        system=system,
        messages=[{"role": "user", "content": "\n".join(lines)}],
    ) as stream:
        msg = stream.get_final_message()
    studio_response('anthropic', 'motion_generation', cfg.get('video.claude_motion.model', 'claude-sonnet-5-5'), msg)
    if msg.stop_reason == "refusal":
        raise RuntimeError(f"refused: {msg.stop_details}")
    text = "".join(b.text for b in msg.content if b.type == "text")
    scenes = {i: html for i, html in parse_scenes(text, len(segs)).items() if i in requested}
    print(f"  claude_motion: {len(scenes)}/{len(segs)} scenes, stop={msg.stop_reason}, "
          f"in_tokens={msg.usage.input_tokens} out_tokens={msg.usage.output_tokens}")
    missing = sorted(set(requested) - scenes.keys())
    if missing and cfg.get('video.claude_motion.style') == 'cinematic_2d':
        # Recover individually: batching missing scenes can exhaust the token budget again.
        for index in missing:
            request = "\n".join(lines) + f"\nReturn ONLY these missing zero-based scene IDs: {[index]}. Return complete HTML documents, not a continuation of partial HTML."
            with studio_stream('anthropic', 'motion_generation', None, client.beta.messages.stream,
                model=cfg.get("video.claude_motion.model", "claude-sonnet-5-5"),
                max_tokens=int(cfg.get("video.claude_motion.max_tokens", 30000)),
                thinking={"type": "adaptive", "display": "summarized"},
                output_config={"effort": cfg.get("video.claude_motion.effort", "medium")},
                betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"},
                system=system, messages=[{"role": "user", "content": request}],
            ) as stream:
                recovery = stream.get_final_message()
            studio_response('anthropic', 'motion_completion', cfg.get('video.claude_motion.model', 'claude-sonnet-5-5'), recovery)
            recovered = parse_scenes("".join(b.text for b in recovery.content if b.type == "text"), len(segs))
            if index not in recovered:
                raise RuntimeError(f"Cinematic scene {index} generation incomplete: "
                                   f"stop={recovery.stop_reason}, out_tokens={recovery.usage.output_tokens}")
            scenes[index] = recovered[index]
            print(f"  cinematic completion: {len(scenes)}/{len(segs)} scenes, "
                  f"in_tokens={recovery.usage.input_tokens} out_tokens={recovery.usage.output_tokens}")
    return scenes


# Layout check run on each scene's final frame (ambient kit drift at rest).
# Text boxes are inset vertically to the glyph core so tight-but-clean
# stacks (big number over a label) don't count as overlap.
_LINT_JS = """() => {
  const W = innerWidth, H = innerHeight, CAP = H - (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--caption-reserve')) || H * .3), M = 8;
  const seen = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
    const cs = getComputedStyle(n);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return false; } return true; };
  const slamming = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement)
    if (n.getAnimations().some(a => a.animationName === 'k-slam' && a.effect.getComputedTiming().progress !== null
                                    && a.effect.getComputedTiming().progress < 1)) return true; return false; };
  const boxes = [];
  for (const e of document.body.querySelectorAll('*')) {
    const tag = e.tagName.toLowerCase();
    if (e.closest('svg') && tag !== 'text' && tag !== 'tspan') continue;
    const counter = e.classList.contains('k-count');
    if (!counter && ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    if (!seen(e)) continue;
    // The kit's k-slam stamp enters at 2.4x scale; judge it on its landed size, not mid-flight.
    if (slamming(e)) continue;
    let r = e.getBoundingClientRect();
    if (!counter) { const rg = document.createRange(); rg.selectNodeContents(e); r = rg.getBoundingClientRect(); }
    if (r.width < 2 || r.height < 2) continue;
    const pad = r.height * 0.2;
    boxes.push({ e, l: r.left, r: r.right, t: r.top + pad, b: r.bottom - pad,
                 txt: counter ? 'the counter' : '"' + e.textContent.trim().slice(0, 30) + '"' });
  }
  const out = [];
  for (const x of boxes) {
    if (x.l < M || x.r > W - M || x.t < M) out.push(x.txt + ' is cut off at the frame edge');
    if (x.b > CAP) out.push(x.txt + ' sits in the caption band (y > ' + Math.round(CAP) + 'px)');
  }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const w = Math.min(a.r, b.r) - Math.max(a.l, b.l), h = Math.min(a.b, b.b) - Math.max(a.t, b.t);
    if (w > 0 && h > 0 && w * h > 0.1 * Math.min((a.r - a.l) * (a.b - a.t), (b.r - b.l) * (b.b - b.t)))
      out.push(a.txt + ' overlaps ' + b.txt);
  }
  return [...new Set(out)];
}"""

_EXTENT_JS = """() => {
  // Where the scene's visible text and art sit right now (full-frame backgrounds excluded).
  const W = innerWidth, H = innerHeight;
  const seen = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
    const cs = getComputedStyle(n);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return false; } return true; };
  let top = Infinity, bottom = -Infinity;
  for (const e of document.querySelectorAll('.k-stage *')) {
    const tag = e.tagName.toLowerCase();
    const text = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!text && !['img', 'svg', 'figure'].includes(tag) && !e.classList.contains('k-photo')) continue;
    if (e.closest('svg') && tag !== 'svg' && tag !== 'text') continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || (r.width > W * .8 && r.height > H * .6) || !seen(e)) continue;
    top = Math.min(top, r.top); bottom = Math.max(bottom, r.bottom);
  }
  const s = document.querySelector('.k-stage');
  const cs = s ? getComputedStyle(s) : null;
  return {top, bottom, padTop: cs ? parseFloat(cs.paddingTop) : 124,
          floor: s ? s.getBoundingClientRect().bottom : H * .8};
}"""


def fit_stage(page, html: str) -> str:
    """Keep a scene's content between the HISTOLD logo area and the caption band.

    The stage centres its content, so anything too tall spilled out of both ends: the headline rose into
    the logo area or labels fell into the captions, and the scene was rejected for the plain house
    template. The visible text and art are measured across the timeline, and the stage is scaled and
    shifted just enough for that whole span to fit. Scenes that already fit are left untouched.
    """
    try:
        page.set_content(html, wait_until='load')
        page.evaluate('async () => { await document.fonts.ready; }')
        spans = []
        for moment in (300, 1000, 2000, 3500, 5000, 7000, 9000, 12000):
            page.evaluate("t => document.getAnimations().forEach(a => {a.pause(); "
                          "a.currentTime = (a.animationName || '').startsWith('kit-fx-') ? 0 : t})", moment)
            spans.append(page.evaluate(_EXTENT_JS))
        page.evaluate(_SEEK_END_JS)
        spans.append(page.evaluate(_EXTENT_JS))
    except Exception:  # noqa: BLE001 - measuring is a bonus; the checks still judge the scene
        return html
    found = [x for x in spans if x['top'] not in (None, float('inf')) and x['bottom'] is not None]
    if not found:
        return html
    top = min(x['top'] for x in found)
    bottom = max(x['bottom'] for x in found)
    ceiling, floor = found[0]['padTop'], found[0]['floor'] - 10
    if top >= ceiling - 2 and bottom <= floor + 2:
        return html
    scale = min(1.0, (floor - ceiling) / max(1.0, bottom - top))
    if scale < .55:  # would be unreadable; let the checks and repair handle it
        return html
    # Centre the scaled span in the room between the logo area and the captions (y' = shift + scale*y).
    shift = ceiling + ((floor - ceiling) - scale * (bottom - top)) / 2 - scale * top
    style = ('<style id="histold-fit">.k-stage{overflow:visible!important;transform-origin:50% 0!important;'
             f'transform:translateY({shift:.1f}px) scale({scale:.3f})!important}}</style>')
    head = re.search(r'</head\s*>', html, flags=re.I)
    return html[:head.start()] + style + html[head.start():] if head else style + html


_COVER_JS = """() => {
  // Words hidden under other artwork, and maps laid over other drawings. Text-on-text is in _LINT_JS;
  // these slipped through it (2026-11-23 "Thermostat" Short: a map under the furnace diagram).
  const out = [], W = innerWidth, H = innerHeight;
  const seen = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
    const cs = getComputedStyle(n);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return false; } return true; };
  const big = e => { const r = e.getBoundingClientRect(); return r.width > W * .8 && r.height > H * .6; };
  for (const e of document.querySelectorAll('.k-stage *')) {
    if (e.closest('svg') && !['text', 'tspan'].includes(e.tagName.toLowerCase())) continue;
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) || !seen(e)) continue;
    const g = document.createRange(); g.selectNodeContents(e); const r = g.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    let covered = 0;
    for (const fx of [.5, .25, .75, .12, .88]) {
      const x = r.left + r.width * fx, y = r.top + r.height / 2;
      if (x < 0 || y < 0 || x >= W || y >= H) continue;
      const hit = document.elementFromPoint(x, y);
      if (!hit || hit === e || e.contains(hit) || hit.contains(e) || big(hit) || !seen(hit)) continue;
      if ((hit.closest('svg') || hit).contains(e)) continue;
      covered++;
    }
    if (covered >= 2) out.push('"' + e.textContent.trim().slice(0, 30) + '" is covered by other artwork');
  }
  const arts = [...document.querySelectorAll('.k-stage img, .k-stage svg, .k-stage .k-photo, .k-stage [data-map-id]')]
    .filter(e => !(e.tagName.toLowerCase() === 'svg' && e.parentElement.closest('svg')) && seen(e) && !big(e));
  const area = r => Math.max(0, r.width) * Math.max(0, r.height);
  for (const m of arts.filter(e => e.matches('[data-map-id]'))) {
    const a = m.getBoundingClientRect();
    for (const o of arts) {
      if (o === m || o.contains(m) || m.contains(o) || o.closest('[data-map-id]')) continue;
      const b = o.getBoundingClientRect();
      const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (w > 0 && h > 0 && w * h > .12 * Math.min(area(a), area(b))) out.push('a map overlaps other artwork');
    }
  }
  return [...new Set(out)];
}"""

_SEEK_END_JS = """() => document.getAnimations().forEach(a => {
  a.pause();
  const end = a.effect.getComputedTiming().endTime;
  a.currentTime = (a.animationName || '').startsWith('kit-fx-') ? 0 : (isFinite(end) ? end : 6000);
})"""

_REPAIR_SYSTEM = """You fix layout bugs in animated HTML scenes for a vertical video \
({w}x{h} CSS px). Classes starting with k- and CSS variables like --accent come \
from a shared stylesheet that is injected later; keep using them.

For each scene you get the HTML and problems measured across its timeline. \
For static_foreground or static_opening, add meaningful foreground development from 0–0.3s \
through the end: animated diagrams, map emphasis or staged reveals; ambient \
background drift alone is insufficient. For layout problems, move, resize, re-flow or shorten-to-fit the \
offending elements. Keep the content, wording, animations, timing and style. \
Text must stay inside the frame (8px margin) and above y={cap_y}px. Prefer \
putting text in the .k-stage flex flow over absolute positioning.

Return every scene you were given, complete, as
<scene index="N">
<!doctype html>...full document...
</scene>"""


def _lint(page, html: str) -> list[str]:
    page.set_content(html, wait_until="load")
    page.evaluate("async () => { await document.fonts.ready; }")
    page.evaluate(_SEEK_END_JS)
    return page.evaluate(_LINT_JS)


def _repair_scenes(cfg: Config, raw: dict[int, str], issues: dict[int, list[str]],
                   w: int, h: int) -> dict[int, str]:
    """One cheap call that fixes only the flagged scenes. Failure = keep originals."""
    import anthropic

    if w > h and len(issues) > 2:
        fixed = {}
        ids = list(issues)
        for start in range(0, len(ids), 2):
            batch = {i: issues[i] for i in ids[start:start + 2]}
            fixed.update(_repair_scenes(cfg, raw, batch, w, h))
        return fixed

    parts = []
    for i, probs in issues.items():
        parts.append(f'Scene {i} problems:\n- ' + "\n- ".join(probs)
                     + f'\n<scene index="{i}">\n{raw[i]}\n</scene>\n')
    repair_system = _REPAIR_SYSTEM.format(w=w, h=h, cap_y=int(h * 0.7))
    if cfg.get("video.claude_motion.style") == "cinematic_2d":
        from .cinematic_motion import system_prompt
        repair_system = system_prompt(w, h, cfg.get('production.design')) + "\nRepair the supplied scenes using their measured errors. Preserve content, native timing and authored cinematic artwork. Return every supplied complete scene.\n"
    from . import plan_ai
    if plan_ai.enabled(cfg):
        text, _ = plan_ai.complete(cfg, 'scene_repair', "\n".join(parts), system=repair_system, json_reply=False)
        fixed = {int(i): html for i, html in _SCENE_RE.findall(text) if int(i) in issues}
        print(f"  plan scene repair: {len(fixed)}/{len(issues)} scenes returned")
        return fixed
    client = anthropic.Anthropic(api_key=env("ANTHROPIC_API_KEY"), max_retries=1)
    msg = studio_call('anthropic', 'motion_repair', None, client.messages.create,
        model=cfg.get("video.claude_motion.repair_model", "claude-haiku-5-5"),
        max_tokens=16000,
        output_config={"effort": cfg.get("video.claude_motion.repair_effort", "low")},
        system=repair_system,
        messages=[{"role": "user", "content": "\n".join(parts)}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text")
    fixed = {int(i): html for i, html in _SCENE_RE.findall(text) if int(i) in issues}
    print(f"  claude_motion repair: {len(fixed)}/{len(issues)} scenes returned, "
          f"in_tokens={msg.usage.input_tokens} out_tokens={msg.usage.output_tokens}")
    return fixed


def _check_and_repair(cfg: Config, page, raw: dict[int, str], w: int, h: int) -> dict[int, str]:
    """Lint every scene; repair flagged ones; keep whichever version lints cleaner."""
    def prepared(html, index):
        if cfg.get("video.claude_motion.style") == "cinematic_2d":
            from .cinematic_motion import prepare_html
            return prepare_html(html, index)
        return inject_kit(html)
    issues = {}
    for i, html in raw.items():
        try:
            found = _lint(page, prepared(html, i))
        except Exception as exc:  # noqa: BLE001 - a lint failure must not cost the scene
            print(f"  ! scene {i} lint failed ({exc})")
            continue
        if found:
            issues[i] = found
            print(f"  ~ scene {i} layout: " + "; ".join(found))
    if not issues or not cfg.get("video.claude_motion.repair", True):
        return raw
    try:
        fixed = _repair_scenes(cfg, raw, issues, w, h)
    except Exception as exc:  # noqa: BLE001
        print(f"  ! claude_motion repair failed ({exc}) — keeping originals.")
        return raw
    out = dict(raw)
    for i, html in fixed.items():
        try:
            after = _lint(page, prepared(html, i))
        except Exception:  # noqa: BLE001
            continue
        if len(after) < len(issues[i]):
            out[i] = html
            print(f"  ✓ scene {i} repaired ({len(issues[i])} → {len(after)} issues)")
        else:
            print(f"  ~ scene {i} repair not better ({len(after)} issues) — kept original")
    return out


def _render_scene(page, html: str, duration: float, fps: int, dest: Path, preset: str) -> Path:
    from .video_builder import _crf_args, frame_quality
    page.set_content(html, wait_until="load")
    page.evaluate("async () => { await document.fonts.ready; document.getAnimations().forEach(a => a.pause()); }")
    if not page.evaluate("document.getAnimations().filter(a => !(a.animationName || '').startsWith('kit-fx-')).length"):
        raise RuntimeError("scene has no animations")
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
         "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-preset", preset, *_crf_args(),
         "-pix_fmt", "yuv420p", "-r", str(fps), str(dest)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        for f in range(max(int(round(duration * fps)), 1)):
            page.evaluate("t => document.getAnimations().forEach(a => a.currentTime = t)", f * 1000 / fps)
            ff.stdin.write(page.screenshot(type="jpeg", quality=frame_quality()))
    finally:
        ff.stdin.close()
        err = ff.stderr.read().decode()
        ff.wait()
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg: {err[-500:]}")
    return dest


def render_workers() -> int:
    """How many scenes are captured at once. HISTOLD_RENDER_WORKERS is set by the laptop runner from
    local_production.render_workers; cloud runs leave it unset and keep one scene at a time."""
    try:
        return max(1, int(os.environ.get('HISTOLD_RENDER_WORKERS') or 1))
    except ValueError:
        return 1


RENDER_POOL_MIN_SECONDS = 900
RENDER_POOL_SECONDS_PER_SCENE = 180
RENDER_POOL_CLOSE_GRACE = 60


def _render_parallel(jobs: list[tuple[int, str, float, Path]], fps: int, preset: str, viewport: tuple[int, int],
                     workers: int) -> dict[int, Path | Exception]:
    """Capture several scenes at the same time, each worker with its own Chromium.

    Scenes do not depend on each other and every frame is taken by seeking the animations, so the frames
    are the same as a one-at-a-time render. Playwright's sync API is per thread, so each worker starts
    its own instance. A scene that fails comes back as its exception; the caller retries it on the main
    page with the usual fallbacks.
    """
    import queue
    import threading
    from playwright.sync_api import sync_playwright

    todo: queue.Queue = queue.Queue()
    for job in sorted(jobs, key=lambda job: -job[2]):  # longest first, so the workers finish together
        todo.put(job)
    results: dict[int, Path | Exception] = {}

    def work():
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                try:
                    page = browser.new_page(viewport={'width': viewport[0], 'height': viewport[1]},
                                            device_scale_factor=_SCALE)
                    while True:
                        try:
                            index, html, seconds, dest = todo.get_nowait()
                        except queue.Empty:
                            return
                        try:
                            results[index] = _render_scene(page, html, seconds, fps, dest, preset)
                            print(f"  ✓ scene {index} rendered ({seconds:.1f}s)")
                        except Exception as exc:  # noqa: BLE001 - retried on the main page
                            results[index] = exc
                finally:
                    browser.close()
        except Exception as exc:  # noqa: BLE001 - a worker that cannot start leaves its scenes to the others
            print(f'  ! render worker unavailable ({str(exc)[:120]})')

    threads = [threading.Thread(target=work, daemon=True) for _ in range(max(1, min(workers, len(jobs))))]
    for thread in threads:
        thread.start()
    # Don't wait forever on a worker. On 25 Dec every scene was rendered but one worker never returned
    # (Chromium hung while closing), so the Short sat frozen for hours and missed its slot. Once every
    # scene has a result, give the workers a short grace to close and then move on; the threads are
    # daemons, so a stuck one can't keep the run alive. A scene with no result is redone on the main page.
    deadline = time.monotonic() + max(RENDER_POOL_MIN_SECONDS, RENDER_POOL_SECONDS_PER_SCENE * len(jobs))
    finished_at = None
    while any(thread.is_alive() for thread in threads):
        now = time.monotonic()
        if len(results) >= len(jobs):
            finished_at = finished_at or now
            if now - finished_at > RENDER_POOL_CLOSE_GRACE:
                print('  ! a render worker did not close; carrying on without it')
                break
        elif now > deadline:
            print('  ! render workers ran out of time; redoing the rest one at a time')
            break
        time.sleep(0.5)
    return dict(results)


def render_motion_video(cfg: Config, st: dict, stage: Path, words, duration: float) -> Path:
    """Build silent visuals; production recovers locally, legacy jobs use stock."""
    from . import video_builder as vb
    from .assets import fetch_for_segments
    from .pipeline import _rebuild_segments

    cinematic = cfg.get('video.claude_motion.style') == 'cinematic_2d'
    segs = _rebuild_segments(st)
    w, h, fps = vb._dims(cfg, st["fmt"])
    preset, _ = vb._encode_settings(cfg)
    cw, ch = w // _SCALE, h // _SCALE
    windows = segment_windows([s.narration for s in segs], words, duration + 0.5)
    production = cfg.get('production.enabled', False)
    maps = []
    if production:
        from .config import Config
        from .map_assets import load_map
        from copy import deepcopy
        board = st['storyboard']
        windows = [(s['start'], s['end']) for s in board['scenes']]
        cfg = Config(deepcopy(cfg.raw))
        maps = [load_map(asset['map_id']) for asset in st.get('maps', [])]
        attach_pins(maps, st.get('research', {}))
        if cfg.get('video.claude_motion.portraits', True) and 'portraits' not in st:
            from .portrait_assets import fetch_portraits
            st['portraits'] = fetch_portraits(st.get('research', {}).get('people', []),
                                              ' '.join(s.narration for s in segs), stage / 'portraits')
        cfg.raw.setdefault('production', {})['storyboard'] = board
        cfg.raw['production']['map_assets'] = [{k: v for k, v in a.items() if k != 'svg'} for a in maps]
        cfg.raw['production']['portraits'] = st.get('portraits', [])
        selection=st.get('editorial_selection') or {}
        if st.get('growth_trial') and selection.get('candidates'):
            cfg.raw['production']['editorial_opening_visual']=selection['candidates'][selection['selected_index']]['opening_visual']

    from . import painted_scenes
    painter = paints = None
    if cinematic and painted_scenes.enabled():
        try:  # paintings are a bonus: nothing here may stop the video
            painter = painted_scenes.Painter(cfg, st['script']['title'], [seg.narration for seg in segs][:len(windows)],
                                             stage / 'paintings', w, h)
        except Exception as exc:  # noqa: BLE001
            painted_scenes.disable()  # Claude gets the normal brief, so the scenes stay self-contained
            print(f'  ! painted backdrops off for this video ({str(exc)[:160]})')
        if painter and not painter.settle():  # providers refused straight away: write normal scenes
            painter = None
            painted_scenes.disable()
            print('  ! painted backdrops off for this video (no image provider could draw)')
    chain = []
    if cinematic:  # laptop scene kits: papercut / flatlit chosen per script, each the other's fallback
        from . import cinematic_motion as kits
        primary = kits.resolve_style(st.get('script') or {})
        chain = kits.style_chain(primary)
        if primary:
            os.environ['HISTOLD_STYLE'] = primary  # repairs and untagged scenes use the chosen kit
            st['scene_style'] = primary
            print(f'  scene style: {primary} (fallbacks: {", ".join(chain[1:])})')
    try:
        scenes = None
        for n, kit in enumerate(chain):
            try:
                with kits.writing_style(kit):
                    scenes = {i: kits.tag_style(html, kit) for i, html in
                              _request_scenes(cfg, st["script"]["title"], segs, windows, cw, ch).items()}
                if kit != chain[0]:
                    st['scene_style'] = kit
                break
            except Exception as exc:  # noqa: BLE001 - try the next kit
                if n == len(chain) - 1:
                    raise
                print(f'  ! {kit} scenes failed ({str(exc)[:120]}); trying {chain[n + 1]}')
        if scenes is None:
            scenes = _request_scenes(cfg, st["script"]["title"], segs, windows, cw, ch)
    except Exception as exc:  # noqa: BLE001 - fall back to stock for every segment
        if cinematic:
            raise RuntimeError(f'Cinematic 2D scene generation failed ({str(exc)[:160]}); refusing old-style fallback') from exc
        recovery = 'local house templates' if production else 'stock'
        print(f"  ! claude_motion: scene request failed ({exc}) — using {recovery}.")
        scenes = {}
    if painter:
        try:
            paints = painter.collect()
            st['painted_scenes'] = sorted(paints)
        except Exception as exc:  # noqa: BLE001
            print(f'  ! painted backdrops unavailable ({str(exc)[:160]})')
    fit_page = []  # set once the browser is open: every prepared scene is then fitted to its stage

    def prepare(html, index, paint=True):
        ready = _prepare(html, index, paint)
        return fit_stage(fit_page[0], ready) if fit_page and cinematic else ready

    def _prepare(html, index, paint=True):
        from .icon_assets import bind_icons
        from .portrait_assets import bind_photos
        bound = bind_photos(bind_icons(strip_layout_arrows(html))[0], st.get('portraits', []))[0]
        if cinematic:
            from .cinematic_motion import prepare_html
            if painter and painted_scenes.mode() == 'inset':  # framed picture in a slot the writer placed
                painting = (paints or {}).get(index) if paint else None
                plain = prepare_html(bound, index, landscape=cw > ch,
                                     theme_offset=(st.get('design') or {}).get('palette'))
                s_, e_ = windows[index]
                try:
                    return painted_scenes.apply_inset(plain, painting, e_ - s_, index)
                except Exception as exc:  # noqa: BLE001 - the slot becomes a palette card
                    print(f'  ! scene {index} painting skipped ({str(exc)[:120]})')
                    return painted_scenes.apply_inset(plain, None, e_ - s_, index)
            if painter:  # Claude wrote these scenes for a backdrop: always give them one
                painting = (paints or {}).get(index) if paint else None
                dark = prepare_html(bound, index, landscape=cw > ch, painted=True,
                                    theme_offset=(st.get('design') or {}).get('palette'))
                s_, e_ = windows[index]
                try:
                    return painted_scenes.apply(dark, painting, e_ - s_, index)
                except Exception as exc:  # noqa: BLE001 - fall back to the plain dark backdrop
                    print(f'  ! scene {index} painting skipped ({str(exc)[:120]})')
                    return painted_scenes.apply(dark, None, e_ - s_, index)
            return prepare_html(bound, index, landscape=cw > ch,
                                theme_offset=(st.get('design') or {}).get('palette'))
        palette = PALETTE_SEQUENCE[((st.get('editorial_slot') or 0) + index) % len(PALETTE_SEQUENCE)]
        return apply_palette(bound, palette)

    scene_dir = stage / "scenes"
    scene_dir.mkdir(exist_ok=True)
    for i, html in scenes.items():  # keep the model's originals for diagnosing rejections
        (scene_dir / f"scene_{i:02d}.claude.html").write_text(html, encoding="utf-8")

    clips: list[Path | None] = [None] * len(segs)
    report = {'schema_version': 1, 'scenes': {}, 'warnings': [], 'errors': [], 'recoveries': [],
              'narration_hash': st.get('storyboard', {}).get('narration_hash'),
              'renderer': 'cinematic_2d' if cinematic else 'claude_motion'}
    if scenes or production:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": cw, "height": ch}, device_scale_factor=_SCALE)
            fit_page.append(page)
            if not production:
                scenes = _check_and_repair(cfg, page, scenes, cw, ch)
            else:
                issues = {}
                for i, (s, e) in enumerate(windows):
                    html = scenes.get(i)
                    if not html:
                        report['scenes'][str(i)] = {'errors': ['Missing generated scene'], 'warnings': []}
                        continue
                    s, e = windows[i]  # maps are optional (owner, 24 Nov): only where the writer chose one
                    try:
                        scenes[i] = bind_maps(html, maps)
                        inspection = inspect_scene(page, prepare(scenes[i], i), e-s, fps, board['scenes'][i]['cues'], cfg.get('video.branding.enabled', False))
                    except Exception as exc:
                        inspection = {'errors': [str(exc)], 'warnings': []}
                    report['scenes'][str(i)] = inspection
                    if inspection['errors']:
                        issues[i] = inspection['errors']
                if issues and cfg.get('video.claude_motion.repair', True):
                    try:
                        fixed = _repair_scenes(cfg, scenes, issues, cw, ch)
                    except Exception as exc:
                        print(f'  ! layout repair unavailable ({exc}) — using local house scenes')
                        fixed = {}
                    for i, html in fixed.items():
                        try:
                            html = bind_maps(html, maps)
                            s, e = windows[i]
                            repaired = inspect_scene(page, prepare(html, i), e-s, fps, board['scenes'][i]['cues'], cfg.get('video.branding.enabled', False))
                        except Exception:
                            continue
                        if len(repaired['errors']) < len(report['scenes'][str(i)]['errors']):
                            scenes[i] = html
                            report['scenes'][str(i)] = repaired
                # A scene still failing is rewritten in the other kit, then the textured look,
                # before the plain house template takes its slot.
                for kit in chain[1:]:
                    failing = [i for i in range(len(windows)) if report['scenes'].get(str(i), {}).get('errors')]
                    if not failing:
                        break
                    try:
                        with kits.writing_style(kit):
                            redo = _request_scenes(cfg, st['script']['title'], segs, windows, cw, ch, failing)
                    except Exception as exc:  # noqa: BLE001
                        print(f'  ! {kit} rewrite unavailable ({str(exc)[:120]})')
                        continue
                    for i, html in redo.items():
                        if i not in failing:
                            continue
                        try:
                            html = bind_maps(kits.tag_style(html, kit), maps)
                            s, e = windows[i]
                            rewritten = inspect_scene(page, prepare(html, i), e-s, fps, board['scenes'][i]['cues'],
                                                      cfg.get('video.branding.enabled', False))
                        except Exception:  # noqa: BLE001
                            continue
                        before = report['scenes'][str(i)]['errors']
                        if len(rewritten['errors']) < len(before):
                            scenes[i] = html
                            report['scenes'][str(i)] = rewritten
                            report['recoveries'].append({'scene': i, 'method': f'style_{kit}',
                                                         'original_errors': before, 'validated': not rewritten['errors']})
                            print(f'  ✓ scene {i} rewritten in {kit} style')
                for i, (s, e) in enumerate(windows):
                    original_errors = report['scenes'][str(i)]['errors']
                    if not original_errors:
                        continue
                    # One weak scene should not cancel the publish; the house scene keeps the slot filled.
                    scenes[i] = house_scene(segs[i].narration, [], e-s, st.get('portraits', []))
                    inspection = inspect_scene(page, prepare(scenes[i], i), e-s, fps,
                        board['scenes'][i]['cues'], cfg.get('video.branding.enabled', False))
                    report['recoveries'].append({'scene': i, 'method': 'local_house_scene',
                        'original_errors': original_errors, 'validated': not inspection['errors']})
                    report['scenes'][str(i)] = inspection
                    print(f'  ✓ scene {i} recovered with local house template (was: {"; ".join(original_errors[:3])})')
            from .portrait_assets import cap_photos
            plain = cap_photos(scenes)
            scenes = {i: prepare(html, i) for i, html in plain.items()}
            if any('class="k-icon' in html for html in scenes.values()):
                from .icon_assets import CREDIT
                st['credits'] = sorted(set(st.get('credits', [])) | {CREDIT})
            shown = {p['id'] for p in st.get('portraits', []) if f'data-photo-id="{p["id"]}"' in ''.join(scenes.values())}
            st['credits'] = sorted(set(st.get('credits', [])) |
                                   {p['credit'] for p in st.get('portraits', []) if p['id'] in shown})
            for i, html in scenes.items():
                (scene_dir / f"scene_{i:02d}.html").write_text(html, encoding="utf-8")
            ahead: dict[int, Path | Exception] = {}
            workers = render_workers()
            if workers > 1 and len(scenes) > 1:
                jobs = [(i, scenes[i], e - s, scene_dir / f"scene_{i:02d}.mp4")
                        for i, (s, e) in enumerate(windows) if i in scenes]
                print(f'  rendering {len(jobs)} scenes with {min(workers, len(jobs))} workers')
                ahead = _render_parallel(jobs, fps, preset, (cw, ch), workers)
            for i, (s, e) in enumerate(windows):
                if i not in scenes:
                    continue
                if isinstance(ahead.get(i), Path):
                    clips[i] = ahead[i]
                    continue
                try:
                    try:
                        if i in ahead:  # failed in a worker: go straight to the usual fallbacks below
                            raise ahead[i]
                        clips[i] = _render_scene(page, scenes[i], e - s, fps,
                                                 scene_dir / f"scene_{i:02d}.mp4", preset)
                    except Exception as exc:  # noqa: BLE001
                        if not (paints or {}).get(i):
                            raise
                        print(f'  ! painted scene {i} failed to render ({str(exc)[:120]}); rendering it plain')
                        scenes[i] = prepare(plain[i], i, paint=False)
                        clips[i] = _render_scene(page, scenes[i], e - s, fps, scene_dir / f"scene_{i:02d}.mp4", preset)
                    print(f"  ✓ scene {i} rendered ({e - s:.1f}s)")
                except Exception as exc:  # noqa: BLE001
                    if cinematic:
                        raise
                    if production:
                        scenes[i] = prepare(house_scene(segs[i].narration, [], e-s, st.get('portraits', [])), i)
                        inspection = inspect_scene(page, scenes[i], e-s, fps,
                            board['scenes'][i]['cues'], cfg.get('video.branding.enabled', False))
                        if inspection['errors']:
                            print(f'  ! local scene {i} has layout errors; quality gate will report them')
                        report['scenes'][str(i)] = inspection
                        report['recoveries'].append({'scene':i,'method':'local_house_scene',
                            'original_errors':[str(exc)],'validated':not inspection['errors']})
                        clips[i] = _render_scene(page, scenes[i], e-s, fps, scene_dir / f'scene_{i:02d}.mp4', preset)
                        (scene_dir / f'scene_{i:02d}.html').write_text(scenes[i], encoding='utf-8')
                        continue
                    print(f"  ! scene {i} failed ({exc}) — stock fallback.")
            browser.close()

    for i, (s, e) in enumerate(windows):
        if clips[i] is not None:
            continue
        if cinematic:
            raise RuntimeError(f"Cinematic scene {i} missing; refusing legacy/stock fallback")
        if production:
            report['warnings'].append(f'Scene {i} used stock fallback; visual review required')
            if maps:
                report['errors'].append(f'Scene {i} geographic rendering failed')
        assets = fetch_for_segments(cfg, [segs[i]], stage / f"fallback_{i:02d}", st["fmt"])[0]
        if not assets:
            raise RuntimeError(f"segment {i}: no scene and no fallback asset")
        clips[i] = vb._build_segment_clip(assets[0], e - s, w, h, fps,
                                          scene_dir / f"fallback_{i:02d}.mp4", preset)
    if production:
        for i, inspection in report['scenes'].items():
            report['errors'].extend(f'Scene {i}: {v}' for v in inspection['errors'])
            report['warnings'].extend(f'Scene {i}: {v}' for v in inspection['warnings'])
        st['render_quality'] = report
        (stage / 'render_quality.json').write_text(json.dumps(report, indent=2))
    return vb._concat(clips, stage / "silent.mp4")
