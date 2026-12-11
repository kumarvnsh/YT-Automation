#!/usr/bin/env python3
"""Build the laptop dashboard: one self-contained HTML file from the repo's data.

Reads committed exports (YouTube, Facebook, Instagram), the strategist, growth plan and
weekly reviews, plus local-only files (data/private earnings import, laptop logs). No
server and no network: open the output file in a browser. Rebuilt hourly by the runner.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.config import load_config  # noqa: E402
from src.growth import active_hours, dedupe, hour_stats, settings  # noqa: E402
from src.strategy import WINDOW_DAYS, peaks, rows, score_as_configured, scoring_platform  # noqa: E402
from src.insights import evidence  # noqa: E402
from src.facebook_monetization import summarize_api  # noqa: E402

DEFAULT_OUT = ROOT.parent / 'dashboard' / 'index.html'
DEFAULT_LOG = ROOT.parent / 'strategist.log'


def num(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


NICKNAMES = 'data/private/video-nicknames.json'  # {title: short name}; written by the dashboard server's local model
_LEAD = re.compile(r"^(?:why|how|what|who|when|where|which|did|does|do|was|were|is|are|the|a|an|this|these|inside|meet)\b\s*", re.I)
_SMALL = {'the', 'a', 'an', 'of', 'in', 'to', 'and', 'was', 'were', 'is', 'its', 'it', 'his', 'her', 'their', 'that', 'for', 'on',
          'at', 'by', 'from', 'as', 'with', 'be', 'into', 'than', 'they', 'them', 'did', 'does', 'do', 'really', 'nobody', 'who',
          'how', 'why', 'what', 'when', 'where', 'could', 'would', 'just', 'ever', 'still', 'had', 'has', 'have', 'so', 'but'}


def fallback_nick(title: str) -> str:
    """Short name until the local model has named the video: drop the question lead-in and filler words."""
    rest = title.strip()
    while (m := _LEAD.match(rest)):
        rest = rest[m.end():]
    words = [w.strip('?!.,:;"“”') for w in rest.split()]
    keep = [w for w in words if w and w.lower() not in _SMALL]
    return ' '.join(keep[:4]) or title[:32]


def md_to_html(text: str) -> str:
    """Just enough Markdown for the weekly review: headings, bullets, bold, italics, tables."""
    out, in_list, table = [], 0, []

    def inline(s):
        s = html.escape(s)
        s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
        s = re.sub(r'\*(.+?)\*', r'<em>\1</em>', s)
        return re.sub(r'`(.+?)`', r'<code>\1</code>', s)

    def flush_table():
        if table:
            head, *body = [r for r in table if not re.fullmatch(r'\|?[-| :]+\|?', r)]
            cells = lambda r: [c.strip() for c in r.strip('|').split('|')]  # noqa: E731
            out.append('<div class="scroll"><table><thead><tr>' + ''.join(f'<th>{inline(c)}</th>' for c in cells(head))
                       + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join(f'<td>{inline(c)}</td>' for c in cells(r)) + '</tr>'
                                                          for r in body) + '</tbody></table></div>')
            table.clear()

    for line in text.splitlines():
        if line.startswith('|'):
            table.append(line)
            continue
        flush_table()
        m = re.match(r'^(\s*)- (.*)', line)
        depth = len(m.group(1)) // 2 + 1 if m else 0
        while in_list > depth:
            out.append('</ul>')
            in_list -= 1
        while in_list < depth:
            out.append('<ul>')
            in_list += 1
        if m:
            out.append(f'<li>{inline(m.group(2))}</li>')
        elif line.startswith('#'):
            level = min(len(line) - len(line.lstrip('#')) + 2, 5)
            out.append(f'<h{level}>{inline(line.lstrip("#").strip())}</h{level}>')
        elif line.strip():
            out.append(f'<p>{inline(line)}</p>')
    flush_table()
    out.extend('</ul>' for _ in range(in_list))
    return '\n'.join(out)


def log_health(log: Path, now: datetime) -> dict:
    try:
        lines = log.read_text(encoding='utf-8', errors='replace').splitlines()[-4000:]
    except OSError:
        return {'last_run': None, 'problems': ['no laptop log found']}
    last_run, problems = None, []
    for line in lines:
        try:
            at = datetime.strptime(line[:19], '%Y-%m-%d %H:%M:%S').astimezone(timezone.utc)
        except ValueError:
            continue
        if '== strategist run start' in line:
            last_run = at
        if now - at < timedelta(hours=24) and ('!!' in line or 'failed' in line.lower() or 'fatal' in line.lower()):
            problems.append(line[21:200])
    return {'last_run': last_run.isoformat() if last_run else None, 'problems': problems[-8:]}


def collect(now: datetime, log: Path, root: Path | None = None, exports: dict | None = None) -> dict:
    root = root or ROOT
    exports = exports or {}
    cfg = load_config(root / 'config.yaml')
    index = exports.get('index', read_json(root / 'data/published_index.json', []))
    best = peaks(root, (now - timedelta(days=WINDOW_DAYS + 3)).date().isoformat())
    analytics = exports.get('analytics', read_json(root / 'data/analytics.json', {}))
    meta = exports.get('meta', read_json(root / 'data/meta_analytics.json', {}))
    local_fb=read_json(root/'data/private/facebook-reel-analytics.json',{}) or {}
    if local_fb.get('status')=='connected' and local_fb.get('updated','')>meta.get('facebook',{}).get('updated',''):
        meta={**meta,'facebook':local_fb}
    for platform, records in [('yt', analytics.get('channels', {}).get('histold', {}).get('videos', [])),
                              ('fb', meta.get('facebook', {}).get('videos', [])),
                              ('ig', meta.get('instagram', {}).get('videos', []))]:
        for record in records:
            prior = best[platform].get(str(record['id']), {})
            if platform=='fb' or (record.get('views') or 0) >= (prior.get('views') or 0):
                best[platform][str(record['id'])] = record
    scored = score_as_configured(cfg, rows(index, best, now))
    scores = {v['title']: round(v['score'], 3) for v in scored}

    nicknames = read_json(root / NICKNAMES, {}) or {}
    videos = []
    for e in dedupe(index):
        if e.get('channel', 'histold') != 'histold' or not e.get('published_at'):
            continue
        at = datetime.fromisoformat(e['published_at'].replace('Z', '+00:00'))
        if now - at > timedelta(days=WINDOW_DAYS):
            continue
        yt = best['yt'].get(e.get('video_id'), {})
        fb = best['fb'].get(str(e.get('facebook_id')), {})
        ig = best['ig'].get(str(e.get('instagram_id')), {})
        videos.append({
            'at': at.isoformat(), 'title': e.get('title', ''), 'yt_id': e.get('video_id'),
            'series': e.get('category') or '', 'region': e.get('editorial_region') or '',
            'length': e.get('duration_variant') or '', 'scheduled': bool(e.get('scheduled')),
            'design': e.get('design'),
            'format': e.get('format') or ('long' if str(e.get('stage_dir_name', '')).endswith('_long') else 'short'),
            'fb': num(fb.get('views')), 'fb_likes': num(fb.get('likes')),
            'fb_plays':fb.get('plays'),'fb_initial_plays':fb.get('initial_plays'),'fb_replays':fb.get('replays'),
            'fb_views_metric':fb.get('views_metric'),'fb_insight_status':fb.get('insight_status'),
            'fb_watch_seconds':fb.get('average_watch_time_seconds'),
            'ig': num(ig.get('views')), 'ig_likes': num(ig.get('likes')), 'ig_skip': ig.get('skip_rate'),
            'yt': num(yt.get('views')), 'yt_likes': num(yt.get('likes')), 'yt_pct': yt.get('avg_view_pct'),
            'yt_analytics': yt.get('analytics_status'),
            'score': scores.get(e.get('title', '')),
            'fb_id': str(e['facebook_id']) if e.get('facebook_id') else None,
            'ig_id': str(e['instagram_id']) if e.get('instagram_id') else None,
            'nick': nicknames.get(e.get('title', '')) or fallback_nick(e.get('title', '')),
        })
    videos.sort(key=lambda v: v['at'], reverse=True)

    gaps = {}
    for platform, items in (('YouTube', analytics.get('channels', {}).get('histold', {}).get('videos', [])),
                            ('Facebook', meta.get('facebook', {}).get('videos', [])),
                            ('Instagram', meta.get('instagram', {}).get('videos', []))):
        counts = {}
        for item in items:
            um = item.get('unavailable_metrics') or []
            for key in (um.keys() if isinstance(um, dict) else um):
                reason = um[key] if isinstance(um, dict) else 'not returned by the API'
                counts.setdefault(key, {})
                counts[key][reason] = counts[key].get(reason, 0) + 1
        if counts:
            gaps[platform] = {key: '; '.join(f'{n} of {len(items)} videos: {reason}' for reason, n in reasons.items())
                              for key, reasons in counts.items()}

    reviews = sorted((root / 'data/reviews').glob('*.md')) if (root / 'data/reviews').exists() else []
    s = settings(cfg)
    hours, hours_source = active_hours(root, cfg, now)
    return {
        'built': now.isoformat(),
        'strategy_primary_platform':cfg.get('editorial.primary_platform','combined'),
        'growth_trial':{'configuration':cfg.get('editorial.growth_trial') or {},
                       'report':read_json(root/'data/private/growth-trial-report.json',{}) or {}},
        'videos': videos,
        'content_evidence': evidence(videos, now),
        'ai_insights': read_json(root / 'data/private/content-insights.json'),
        'freshness': {
            'YouTube export': analytics.get('channels', {}).get('histold', {}).get('updated'),
            'Facebook/Instagram export': meta.get('facebook', {}).get('updated'),
            'Topic strategy': (read_json(root / 'data/strategy.json', {}) or {}).get('updated'),
            'Growth plan': (read_json(root / 'data/growth_plan.json', {}) or {}).get('updated'),
            'Laptop dispatcher': (read_json(root.parent / 'dispatch_state.json', {}) or {}).get('last_run'),
        },
        'health': log_health(log, now),
        'strategy': read_json(root / 'data/strategy.json', {}),
        'plan': read_json(root / 'data/growth_plan.json', {}) or {},
        'hours': hours, 'hours_source': hours_source, 'weekly_longform': cfg.get('growth.weekly_longform'),
        'allowed_hours': s['allowed_hours_utc'], 'posts_per_day': s['posts_per_day'],
        'hour_stats': {str(h): v for h, v in hour_stats(index, best, now).items()},
        'review': {'name': reviews[-1].stem, 'html': md_to_html(reviews[-1].read_text(encoding='utf-8'))} if reviews else None,
        'monetization': read_json(root / 'data/private/facebook-monetization-report.json'),
        'monetization_api': summarize_api(read_json(root / 'data/private/facebook-api-live.json') or read_json(root / 'data/private/facebook-api-monetization.json'),
                                         read_json(root / 'data/private/facebook-api-live.json') or read_json(root / 'data/private/facebook-api-bonus-probe.json')),
        'earnings_status': read_json(root / 'data/private/earnings-status.json'),
        'operations': read_json(root / 'data/private/operations.json'),
        'audience': read_json(root / 'data/private/audience.json'),
        'youtube_earnings': read_json(root / 'data/private/youtube-earnings.json'),
        'overrides': read_json(root / 'data/growth_overrides.json', {}),
        'options': {'series': [x['id'] for x in cfg.get('editorial.series') or []],
                    'region': [x['id'] for x in cfg.get('editorial.regions') or []],
                    'duration_variant': [x['id'] for x in cfg.get('editorial.duration_variants') or []]},
        'gaps': gaps,
    }


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Histold Dashboard</title>
<style>
:root{--bg:#f6f5f2;--panel:#fff;--ink:#1d1d1b;--muted:#6b6a65;--line:#e4e2dc;--fb:#1877f2;--ig:#c13584;--yt:#e62117;
--good:#1a7f37;--warn:#b26a00;--bad:#c62828;--accent:#5b4bd6;--soft:#efedf9}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#141413;--panel:#1e1e1c;--ink:#ecebe6;--muted:#a09e96;
--line:#33322e;--soft:#2a2840;--accent:#9d93f0;--fb:#4a95f5;--ig:#e05aa6;--yt:#ff5148;--good:#4cc36a;--warn:#e0a03a;--bad:#ff6b6b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:16px clamp(16px,3vw,32px);border-bottom:1px solid var(--line);background:var(--panel)}
h1{font-size:20px;margin:0}h2{font-size:15px;margin:0 0 12px}h3,h4,h5{margin:14px 0 6px}
main{padding:16px clamp(16px,3vw,32px) 48px;display:grid;gap:16px;grid-template-columns:repeat(12,1fr)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;grid-column:span 12;min-width:0}
@media(min-width:1000px){.half{grid-column:span 6}.third{grid-column:span 4}.twothird{grid-column:span 8}}
.muted{color:var(--muted)}.small{font-size:12px}
.pills{display:flex;flex-wrap:wrap;gap:6px}.pill{border:1px solid var(--line);border-radius:999px;padding:3px 10px;font-size:12px;white-space:nowrap}
.pill b{font-weight:600}.ok{color:var(--good)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.kpis{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));grid-column:span 12}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px}
.kpi .v{font-size:24px;font-weight:650;margin-top:2px;font-variant-numeric:tabular-nums}.kpi .l{font-size:12px;color:var(--muted)}
.kpi .s{font-size:12px;color:var(--muted);margin-top:2px}
.legend{display:flex;gap:14px;font-size:12px;color:var(--muted);margin-bottom:8px}.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
svg{display:block;width:100%;height:auto}svg text{fill:var(--muted);font-size:10px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}td.t{white-space:normal;min-width:260px}
th{font-size:12px;color:var(--muted);font-weight:600;cursor:pointer;user-select:none;position:sticky;top:0;background:var(--panel)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}tr:hover td{background:var(--soft)}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}input,select{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
.bar{height:8px;border-radius:4px;background:var(--accent)}.wrow{display:grid;grid-template-columns:120px 1fr 44px;gap:8px;align-items:center;font-size:12px;margin:3px 0}
.hours{display:flex;flex-wrap:wrap;gap:8px}.hour{border:1px solid var(--line);border-radius:10px;padding:8px 10px;min-width:118px}
.hour b{font-size:16px}.review ul{padding-left:20px}.review p{margin:6px 0}.empty{color:var(--muted);font-style:italic}
a{color:var(--accent)}code{font-size:12px}
.tag{font-size:10px;border-radius:4px;padding:1px 5px;margin-left:4px;background:var(--soft);color:var(--accent)}
</style>
<style>
:root{--bg:#f3f5f9;--panel:#fff;--ink:#182539;--muted:#65738a;--line:#e4e9f1;--accent:#315de5;--soft:#edf2ff;--good:#138463;--warn:#a86a14;--bad:#bd4555}
html{scroll-behavior:smooth;scroll-padding-top:92px}body{font-size:14px;letter-spacing:-.1px}code{overflow-wrap:anywhere}
.sidebar{position:fixed;inset:0 auto 0 0;width:218px;background:#101c31;color:#fff;padding:30px 18px;z-index:20;display:flex;flex-direction:column}
.brand{display:flex;align-items:center;gap:12px;font-size:22px;font-weight:750;padding:0 12px 30px}
.brandmark{display:grid;place-items:center;background:#5778ed;color:#fff;border-radius:12px;width:36px;height:36px;font-size:21px;font-weight:800}
.sidebar nav{display:grid;gap:7px}.sidebar nav a{display:block;padding:13px 15px;color:#afbed5;text-decoration:none;border-radius:9px;font-size:14px;font-weight:550}
.sidebar nav a:hover,.sidebar nav a:first-child{background:#233650;color:#fff}.sidebar footer{margin-top:auto;padding:18px 12px;color:#aabbd2;font-size:12px;line-height:1.7}
header{margin-left:218px;position:sticky;top:0;z-index:10;padding:18px 30px;background:var(--panel)}header>div:first-child{flex:1;min-width:0}
header h1{font-size:20px;font-weight:700}header .pills{display:none}
main{margin-left:218px;padding:24px 30px 50px;gap:20px;max-width:1700px}
.panel,.kpi{border-radius:16px;box-shadow:0 3px 16px #18253904;border:1px solid var(--line)}
.panel{padding:22px}h2{font-size:17px;font-weight:680;letter-spacing:-.35px}h4{font-size:13px}
.eyebrow{font-size:11px;text-transform:uppercase;letter-spacing:1.2px;font-weight:750;color:var(--muted)}
.intro{grid-column:1/-1;display:flex;justify-content:space-between;align-items:center;gap:12px}.intro h2{font-size:28px;letter-spacing:-1px;margin:5px 0}.intro p{margin:0;color:var(--muted)}
.kpis{grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.kpi{padding:20px}.kpi .l{font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.6px}.kpi .v{font-size:29px;letter-spacing:-1px;margin:8px 0}.kpi .s{font-size:11px}
.insight-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}.finding-list{display:grid;gap:10px}
.finding{background:var(--bg);padding:14px 16px;border-radius:12px;border-left:3px solid var(--good)}.finding.weak{border-color:var(--warn)}
.finding b{display:block;font-size:14px;margin:0 0 5px}.finding p{font-size:12px;margin:4px 0;color:var(--muted)}.finding .delta{font-weight:750;color:var(--good)}.finding.weak .delta{color:var(--warn)}
.ai-note{padding:15px;background:var(--soft);border-radius:12px;margin-top:16px;font-size:13px;line-height:1.65}.ai-note p{margin:5px 0}
.section-row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:16px}.section-row h2{margin:0}
.segmented{display:flex;gap:5px;background:var(--bg);padding:4px;border-radius:10px}.segmented button{border:0;background:transparent;min-height:36px}.segmented button[aria-pressed="true"]{background:var(--panel);box-shadow:0 1px 5px #18253912;color:var(--accent)}
.compare-row{display:grid;grid-template-columns:135px 1fr 90px;align-items:center;gap:15px;margin:14px 0;font-size:12px}.compare-row .track{height:10px;background:var(--bg);border-radius:9px}.compare-row .fill{height:100%;border-radius:9px;background:var(--accent)}.compare-row .sample{font-size:11px;color:var(--muted)}
.video-picks{display:grid;gap:10px}.pick{border:1px solid var(--line);border-radius:12px;padding:14px;display:flex;gap:12px;align-items:start}.rank{flex-shrink:0;width:27px;height:27px;border-radius:8px;display:grid;place-items:center;background:var(--soft);color:var(--accent);font-size:12px;font-weight:700}.pick-title{font-weight:600;font-size:13px;line-height:1.5}.pick .small{margin-top:6px}
.mobile-videos{display:none}.mobile-nav{display:none}.health-details{grid-column:1/-1}.health-details summary{cursor:pointer;font-weight:600}.health-details .pills{margin-top:15px;gap:9px}
input,select,button{min-height:44px;font:inherit}input,select{max-width:100%;border-radius:9px}button{border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--ink);padding:8px 13px;cursor:pointer;transition:background .15s,transform .15s}button:active{transform:translateY(1px)}button[hidden]{display:none}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #7897ff;outline-offset:3px}
.toolbar input{flex:1;min-width:140px}.toolbar select{max-width:190px}.table-caption{font-size:12px;color:var(--muted);margin:12px 0}.hour{padding:12px 14px;background:var(--bg);border:0;flex:1}.wrow{grid-template-columns:135px 1fr 40px}
#daily,#hours{overflow-x:auto}#daily svg{min-width:500px}#hours svg{min-width:700px}
.view-nav{display:flex;gap:8px;align-items:center;flex-shrink:0}.status-dot{width:8px;height:8px;border-radius:50%;background:var(--good);display:inline-block;margin-right:6px}
@media(prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0e1727;--panel:#172338;--ink:#e9eff8;--muted:#9aaec8;--line:#293850;--accent:#91acff;--soft:#243550;--good:#5bd1aa;--warn:#e1b15e;--bad:#ff8a9b}.sidebar{background:#0a1220}.kpi,.panel{box-shadow:none}}
@media(min-width:1450px){main{gap:24px;padding:28px 38px}header{padding:20px 38px}}
@media(max-width:1099px){.sidebar{width:176px;padding:22px 10px}.sidebar .brand{font-size:19px;padding:0 10px 25px}header,main{margin-left:176px}main{padding:20px;gap:16px}.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:699px){.sidebar{display:none}header{margin:0;padding:13px 16px}header h1{font-size:18px}header #built{font-size:10px;max-width:240px}
main{margin:0;padding:18px 14px calc(95px + env(safe-area-inset-bottom));gap:14px;display:block}main>.panel,main>.kpis,main>.intro,main>.health-details{margin-bottom:16px}
.intro h2{font-size:24px}.intro p{font-size:12px}.intro{align-items:start}.panel{padding:16px;border-radius:14px}h2{font-size:16px}.kpis{display:grid;gap:10px}.kpi{padding:14px;border-radius:14px}.kpi .v{font-size:25px}.kpi:last-child .v{font-size:22px}.kpi .l{font-size:10px}.kpi .s{line-height:1.5}
.insight-grid{grid-template-columns:1fr;gap:17px}.finding{padding:12px}.compare-row{grid-template-columns:92px 1fr 65px;gap:10px;font-size:11px}.segmented{width:100%}.segmented button{flex:1;font-size:12px}
.toolbar{gap:8px}.toolbar input{flex-basis:100%;font-size:16px}.toolbar select{flex:1 1 calc(50% - 4px);min-width:0;max-width:none;font-size:16px}#videoSort{flex-basis:100%}.desktop-videos{display:none}.mobile-videos{display:grid;gap:10px}
.video-card{border:1px solid var(--line);border-radius:12px;padding:14px}.video-card .title{font-size:14px;font-weight:650;line-height:1.5;margin:8px 0 10px}.video-card .meta{font-size:10px;color:var(--muted);display:flex;justify-content:space-between;gap:8px}.video-metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;background:var(--bg);border-radius:9px;padding:10px}.video-metrics b{display:block;font-size:16px}.video-metrics span{font-size:10px;color:var(--muted)}
.mobile-nav{display:flex;position:fixed;bottom:0;left:0;right:0;background:var(--panel);border-top:1px solid var(--line);padding:8px 6px calc(8px + env(safe-area-inset-bottom));z-index:30;box-shadow:0 -3px 15px #101c3108}.mobile-nav a{flex:1;text-align:center;text-decoration:none;color:var(--muted);font-size:10px;font-weight:650;min-height:42px;display:grid;align-content:center;gap:4px}.mobile-nav a span{font-size:17px;color:var(--accent)}
.view-nav{gap:6px}.view-nav span,.view-nav a{display:none}.row{gap:8px}.chat{max-height:340px!important}.msg{max-width:95%!important;font-size:13px}#chatInput{font-size:16px;min-width:0}#chatForm{flex-wrap:nowrap}.wrow{grid-template-columns:117px 1fr 33px;gap:7px}.hour{min-width:105px}.pick{padding:12px}.health-details .pill{white-space:normal}}
</style>__HEAD__
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700&family=Rajdhani:wght@500;600;700&display=swap" rel="stylesheet">
<style id="hud">
/* Jarvis workspace: charcoal surfaces and restrained slate-blue accents. */
:root:root:root{--bg:#111827;--panel:#1b2535;--ink:#e7ecf3;--muted:#a5b1c2;--line:#344155;--accent:#a7bbd5;--soft:rgba(125,151,184,.08);
--good:#83bba5;--warn:#d5b578;--bad:#df9299;--fb:#86a8d6;--ig:#bd9dbb;--yt:#d59b92;--glow:0 0 10px rgba(125,151,184,.55);color-scheme:dark}
body{background:var(--bg);font-family:"Rajdhani","Segoe UI",system-ui,sans-serif;font-size:15px;font-weight:500;letter-spacing:.2px;min-height:100vh}
body::before{content:"";position:fixed;inset:0;z-index:-2;pointer-events:none;background:
 radial-gradient(ellipse at 75% -10%,rgba(0,130,255,.20),transparent 55%),radial-gradient(ellipse at 0% 110%,rgba(125,151,184,.12),transparent 50%),
 linear-gradient(rgba(125,151,184,.045) 1px,transparent 1px) 0 0/44px 44px,linear-gradient(90deg,rgba(125,151,184,.045) 1px,transparent 1px) 0 0/44px 44px}
body::after{content:"";position:fixed;left:0;right:0;top:-35vh;height:35vh;z-index:-1;pointer-events:none;background:linear-gradient(transparent,rgba(125,151,184,.045),transparent);animation:hudscan 10s linear infinite}
@keyframes hudscan{to{transform:translateY(170vh)}}
h1,h2,.eyebrow,.kpi .l,th,.brand,.sidebar nav a,.hud-mono,.mobile-nav a{font-family:"Orbitron","Rajdhani",system-ui,sans-serif;text-transform:uppercase;letter-spacing:1.4px}
h1{font-size:16px!important;color:var(--accent);text-shadow:var(--glow)}h2{font-size:13px!important;color:var(--accent);text-shadow:var(--glow);font-weight:700}
h4{color:var(--ink);letter-spacing:.6px}.eyebrow{color:var(--accent);font-size:10px}
.panel,.kpi{background:var(--panel);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);border:1px solid var(--line);border-radius:3px;box-shadow:inset 0 0 40px rgba(125,151,184,.035),0 0 0 1px rgba(0,0,0,.4);position:relative}
.panel::before,.kpi::before,.panel::after,.kpi::after{content:"";position:absolute;width:14px;height:14px;border:2px solid var(--accent);pointer-events:none;filter:drop-shadow(0 0 4px var(--accent))}
.panel::before,.kpi::before{top:-1px;left:-1px;border-right:0;border-bottom:0}.panel::after,.kpi::after{bottom:-1px;right:-1px;border-left:0;border-top:0}
.kpi{overflow:hidden}.kpi .l{font-size:10px;color:var(--muted)}
.kpi .v{font-family:"Orbitron",system-ui,sans-serif;font-weight:700;font-size:28px;color:#fff;text-shadow:0 0 14px rgba(125,151,184,.7);letter-spacing:0}
.kpi .v.tick{animation:hudtick 1.2s ease-out}@keyframes hudtick{0%{color:var(--good);text-shadow:0 0 22px var(--good)}100%{}}
.kpi .spark{display:block;margin-top:8px;height:34px}.kpi .spark polyline{fill:none;stroke-width:1.6;vector-effect:non-scaling-stroke}.kpi .spark polygon{opacity:.16}
.kpi .s{color:var(--muted)}
.sidebar{background:#151e2c;border-right:1px solid var(--line);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px)}
.brandmark{background:transparent;border:2px solid var(--accent);color:var(--accent);box-shadow:var(--glow),inset 0 0 10px rgba(125,151,184,.4);border-radius:50%;font-family:"Orbitron",sans-serif}
.brand{color:#fff;font-size:17px}.sidebar nav a{font-size:11px;color:var(--muted);border-left:2px solid transparent;border-radius:2px}
.sidebar nav a:hover,.sidebar nav a:first-child{background:rgba(125,151,184,.08);color:var(--accent);border-left-color:var(--accent)}.sidebar footer{color:var(--muted)}
header{background:rgba(17,24,39,.96);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.status-dot{background:var(--good);box-shadow:0 0 8px var(--good);animation:hudblink 2s infinite}.status-dot.off{background:var(--bad);box-shadow:0 0 8px var(--bad)}
@keyframes hudblink{50%{opacity:.35}}
.hud-clock{font-size:12px;color:var(--ink);display:grid;text-align:right;line-height:1.25}.hud-clock small{color:var(--muted);font-size:9px}
#uplink{font-size:10px;color:var(--muted);white-space:nowrap}
.intro{display:grid!important;grid-template-columns:minmax(0,1fr) minmax(0,330px) auto;align-items:center;gap:22px}
.intro h2{font-family:"Rajdhani",sans-serif;text-transform:none;letter-spacing:.3px;font-size:34px!important;color:#fff;text-shadow:0 0 18px rgba(125,151,184,.35)}
.feed{list-style:none;margin:0;padding:10px 12px;border:1px solid var(--line);background:rgba(0,0,0,.28);font:11px/1.6 ui-monospace,Consolas,monospace;color:var(--muted);height:118px;overflow:hidden;border-radius:3px}
.feed li{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;animation:hudfeed .5s ease-out}.feed li b{color:var(--accent);font-weight:500}.feed li:first-child{color:var(--ink)}
@keyframes hudfeed{from{opacity:0;transform:translateX(-8px)}}
.core{all:unset;cursor:pointer;display:grid;justify-items:center;gap:6px;border-radius:50%}.core:focus-visible{outline:2px solid var(--accent);outline-offset:6px}
.core svg{width:132px;height:132px;overflow:visible;filter:drop-shadow(0 0 8px rgba(125,151,184,.55))}
.core circle{stroke:var(--accent);transform-origin:60px 60px}.core .r1{animation:hudspin 24s linear infinite;stroke-width:1.2}
.core .r2{animation:hudspin 13s linear infinite reverse;stroke-width:3;opacity:.85}.core .r3{animation:hudspin 7s linear infinite;stroke-width:1.5;opacity:.7}
.core .hub{stroke:none;animation:hudbreathe 3.2s ease-in-out infinite}.core span{font-size:9px;color:var(--accent);text-shadow:var(--glow)}
.core.listening .hub{animation-duration:.8s}.core.listening circle{stroke:var(--good)}.core.listening span{color:var(--good)}
.core.thinking .r2{animation-duration:1.4s}.core.thinking .r3{animation-duration:1s}.core.thinking span{color:var(--warn)}
.core.speaking .hub{animation-duration:.32s}.core.speaking .r1{animation-duration:4s}
@keyframes hudspin{to{transform:rotate(360deg)}}@keyframes hudbreathe{50%{transform:scale(.82);opacity:.75}}
input,select{background:rgba(0,0,0,.35)!important;border:1px solid var(--line)!important;color:var(--ink)!important;border-radius:3px!important}
button{background:rgba(125,151,184,.05)!important;border:1px solid var(--line)!important;color:var(--accent)!important;border-radius:3px!important;font-family:"Orbitron","Rajdhani",sans-serif;font-size:11px;text-transform:uppercase;letter-spacing:1px}
button:hover:not(:disabled){border-color:var(--accent)!important;box-shadow:var(--glow)}
button.primary,.segmented button[aria-pressed="true"]{background:rgba(125,151,184,.2)!important;color:#fff!important;border-color:var(--accent)!important;box-shadow:inset 0 0 12px rgba(125,151,184,.35)}
button.on{color:var(--good)!important;border-color:var(--good)!important}
.segmented{background:rgba(0,0,0,.3);border:1px solid var(--line);border-radius:3px}
th{background:#202c3e!important;color:var(--accent)!important;font-size:10px!important}td{border-color:rgba(125,151,184,.08)!important}tr:hover td{background:rgba(125,151,184,.06)!important}
.bar,.compare-row .fill{background:linear-gradient(90deg,rgba(125,151,184,.35),var(--accent))!important;box-shadow:0 0 8px rgba(125,151,184,.5)}
.compare-row .track{background:rgba(125,151,184,.07)!important}
.finding,.hour,.video-metrics{background:rgba(0,0,0,.28)!important}.finding{border-radius:2px}.ai-note{background:rgba(125,151,184,.07);border:1px solid var(--line);border-radius:3px}
.pick,.video-card,.prop{border-color:var(--line)!important;background:rgba(0,0,0,.2)!important;border-radius:3px!important}
.rank{background:transparent;border:1px solid var(--accent);color:var(--accent);border-radius:50%;font-family:"Orbitron",sans-serif}
.pill{border-color:var(--line)}svg text{fill:var(--muted);font-family:"Rajdhani",sans-serif}
a{color:var(--accent)}code{color:var(--good)}.tag{background:rgba(125,151,184,.12);color:var(--accent)}
body .msg{border-radius:3px;border:1px solid var(--line)}body .me{background:rgba(125,151,184,.16);color:#fff}body .ai{background:rgba(0,0,0,.3);border-left:2px solid var(--accent)}
.mobile-nav{background:rgba(17,24,39,.98);border-top:1px solid var(--line)}
::-webkit-scrollbar{width:8px;height:8px}::-webkit-scrollbar-thumb{background:rgba(125,151,184,.25);border-radius:4px}::-webkit-scrollbar-track{background:transparent}
/* pages */
main>[data-page]:not(.on){display:none!important}
.sidebar nav a{display:flex;gap:12px;align-items:center}.sidebar nav a i{font-style:normal;width:16px;text-align:center}
.sidebar nav a:first-child:not(.active):not(:hover){background:transparent;color:var(--muted);border-left-color:transparent}
.sidebar nav a.active{background:rgba(125,151,184,.1)!important;color:var(--accent)!important;border-left-color:var(--accent)!important;text-shadow:var(--glow)}
.mobile-nav a.active{color:var(--accent)}.mobile-nav a{font-size:8px!important}
#ai .chat{max-height:calc(100vh - 300px)!important;min-height:340px}
.brain-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin-top:6px}.brain{padding:14px;border:1px solid var(--line);background:rgba(0,0,0,.25);border-radius:3px}
.brain .track{height:6px;background:rgba(125,151,184,.08);border-radius:6px;margin-top:4px}.brain .fill{height:100%;border-radius:6px;background:var(--accent)}
.via{margin-top:8px;font:10px ui-monospace,Consolas,monospace;color:var(--muted);text-transform:uppercase;letter-spacing:.8px}
main>[data-page].on{animation:hudpage .35s ease-out}@keyframes hudpage{from{opacity:0;transform:translateY(6px)}}
/* briefing */
.brief{display:grid;gap:10px}.brief-hello{font-size:22px;font-weight:600;color:#fff}.brief-item{display:grid;grid-template-columns:26px 1fr;gap:10px;align-items:start;padding:10px 12px;background:rgba(0,0,0,.25);border-left:2px solid var(--accent);border-radius:2px}
.brief-item.up{border-color:var(--good)}.brief-item.warn{border-color:var(--warn)}.brief-item.bad{border-color:var(--bad)}.brief-item .ic{font-size:15px;text-align:center;line-height:1.4}
/* video chips + drawer */
.vchip{all:unset;cursor:pointer;display:inline-flex;align-items:center;gap:6px;padding:1px 8px 1px 2px;margin:1px 2px;border:1px solid var(--line);border-radius:999px;background:rgba(125,151,184,.08);color:var(--accent);font-weight:600;font-size:.95em;line-height:1.5;vertical-align:baseline;max-width:100%}
.vchip:hover,.vchip:focus-visible{border-color:var(--accent);box-shadow:var(--glow)}.vchip img{width:28px;height:18px;object-fit:cover;border-radius:999px}.vchip span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.drawer{position:fixed;inset:0;z-index:50;background:rgba(0,5,12,.72);display:grid;place-items:center;padding:16px;-webkit-backdrop-filter:blur(4px);backdrop-filter:blur(4px)}.drawer[hidden]{display:none}
.drawer-card{position:relative;width:min(560px,100%);max-height:90vh;overflow:auto;background:#1b2535;border:1px solid var(--accent);box-shadow:0 0 30px rgba(125,151,184,.25);border-radius:4px;padding:20px}
.drawer-x{position:absolute;top:10px;right:10px;min-height:32px!important;padding:4px 10px!important}.drawer-card img.thumb{width:100%;aspect-ratio:16/9;object-fit:cover;border:1px solid var(--line);border-radius:3px;background:#000}
.drawer-card h3{margin:12px 0 4px;color:#fff;font-size:19px;line-height:1.3}.dstats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:12px 0}.dstats div{background:rgba(0,0,0,.3);padding:10px;border:1px solid var(--line);border-radius:3px}.dstats b{display:block;font:700 18px "Orbitron",sans-serif;color:#fff}.dstats span{font-size:11px;color:var(--muted)}
/* rich AI answers */
.chat .msg.ai{white-space:normal;max-width:96%!important}.msg.ai p{margin:4px 0}.msg.ai ul,.msg.ai ol{margin:4px 0;padding-left:20px}.msg.ai strong{color:#fff}.msg.ai table{margin:6px 0;font-size:12px}.msg.ai h4,.msg.ai h5{margin:8px 0 2px;color:var(--accent)}
.steps{list-style:none;margin:0;padding:0;font:12px ui-monospace,Consolas,monospace;color:var(--muted)}.steps li::before{content:"▸ ";color:var(--accent)}.steps li.done{color:var(--good)}.steps li.done::before{content:"✓ ";color:var(--good)}
.att{margin-top:10px;padding:10px;border:1px solid var(--line);background:rgba(0,0,0,.25);border-radius:3px}.att h5{margin:0 0 6px;font:600 10px "Orbitron",sans-serif;letter-spacing:1.2px;color:var(--muted);text-transform:uppercase}
.vcards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}.vcard{all:unset;cursor:pointer;display:grid;gap:4px;border:1px solid var(--line);border-radius:3px;overflow:hidden;background:rgba(0,0,0,.3)}.vcard:hover,.vcard:focus-visible{border-color:var(--accent)}
.vcard img{width:100%;aspect-ratio:16/9;object-fit:cover;background:#000}.vcard b{padding:0 8px;font-size:12px;color:#fff;line-height:1.3}.vcard span{padding:0 8px 8px;font-size:11px;color:var(--muted)}
.followups{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}.followups button{min-height:32px!important;font-size:10px!important;padding:4px 10px!important;text-transform:none!important;letter-spacing:.3px!important;font-family:"Rajdhani",sans-serif!important;font-size:13px!important}
.suggest{display:grid;gap:8px}.suggest button{text-align:left;text-transform:none;font-family:"Rajdhani",sans-serif;font-size:14px;letter-spacing:.2px;min-height:44px}
body .core{background:none!important;border:0!important;box-shadow:none!important;padding:0;min-height:0;border-radius:50%!important}
header #built{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media(max-width:1099px){.intro{grid-template-columns:minmax(0,1fr) auto}.feed{display:none}.hud-clock,.view-nav a{display:none!important}}
@media(max-width:699px){.intro{grid-template-columns:minmax(0,1fr) auto;gap:10px}.intro h2{font-size:24px!important}.core svg{width:84px;height:84px}.hud-clock,#uplink{display:none}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}

/* Keep Jarvis controls; remove decorative glare and scanning backgrounds. */
:root:root:root{--glow:none}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;font-size:14px;letter-spacing:0}
body::before,body::after,.panel::before,.panel::after,.kpi::before,.kpi::after{display:none!important}
h1,h2,.eyebrow,.kpi .l,th,.brand,.sidebar nav a,.mobile-nav a,button,.kpi .v,.dstats b,.att h5,.intro h2,.suggest button,.followups button{font-family:system-ui,-apple-system,"Segoe UI",sans-serif!important;text-shadow:none!important;letter-spacing:.15px!important;text-transform:none}
h1{color:var(--ink);font-size:19px!important}h2{color:var(--ink);font-size:16px!important}.eyebrow,.kpi .l{letter-spacing:.7px!important;text-transform:uppercase;font-size:10px}
.panel,.kpi{border-radius:12px;box-shadow:0 4px 16px #00000012;backdrop-filter:none}
.kpi .v{font-size:30px;font-weight:650;text-shadow:none;animation:none!important}
.brandmark{box-shadow:none;border-width:1px;background:#253449}.sidebar nav a{font-size:13px;border-radius:7px}.sidebar nav a.active{text-shadow:none}
.status-dot{animation:none;box-shadow:none}.status-dot.off{box-shadow:none}.intro h2{font-size:30px!important;text-shadow:none}
.core svg{filter:none}.core span{text-shadow:none}.core .r1{animation-duration:40s}.core .r2{animation-duration:28s}.core .r3{animation-duration:18s}
button{font-size:12px;border-radius:7px!important;min-height:44px}button:hover:not(:disabled){box-shadow:none;background:#28384e!important}
button.primary,.segmented button[aria-pressed="true"]{background:#425f83!important;box-shadow:none;border-color:#6886aa!important;color:#fff!important}
input,select{border-radius:7px!important}.segmented,.finding,.hour,.video-metrics,.pick,.video-card,.prop,.ai-note,.att,.brain,.feed,.drawer-card,.dstats div{border-radius:9px!important}
.bar,.compare-row .fill{background:#8fa8c8!important;box-shadow:none}.rank{border-color:var(--line);font-family:inherit}.vchip:hover{box-shadow:none}
body .me{background:#344e70}body .ai{background:#162131}.chat .msg{border-radius:9px}.drawer-card{box-shadow:0 20px 60px #0006;border-color:var(--line)}
@media(max-width:699px){.intro h2{font-size:23px!important}.mobile-nav a{font-size:10px!important}}
</style></head><body>
<aside class="sidebar"><div class="brand"><span class="brandmark">H</span>Histold</div><nav aria-label="Main navigation"><a href="#/overview" data-nav="overview"><i>◈</i>Overview</a><a href="#/insights" data-nav="insights"><i>✦</i>Insights</a><a href="#/videos" data-nav="videos"><i>▤</i>Videos</a><a href="#/ai" data-nav="ai"><i>◎</i>AI assistant</a><a href="#/strategy" data-nav="strategy"><i>↗</i>Strategy</a><a href="#/earnings" data-nav="earnings"><i>◉</i>Earnings</a><a href="#/settings" data-nav="settings"><i>⚙</i>Settings</a></nav><footer><span class="status-dot"></span>Local AI workspace<br>Facebook · Instagram · YouTube</footer></aside>
<header><div><h1 id="pageTitle">Mission overview</h1><div class="muted small" id="built"></div></div><div class="view-nav"><span id="uplink" class="hud-mono"><i class="status-dot"></i>Static snapshot</span><span class="hud-clock hud-mono" id="hudClock"></span><a href="#/ai" class="small">Ask AI ↗</a><button id="topRefresh" aria-label="Refresh dashboard" title="Refresh dashboard" type="button">↻ <span>Refresh</span></button></div></header>
<main id="main">
<div class="intro" data-page="overview"><div><div class="eyebrow">Histold analytics</div><h2>Your channel, in focus.</h2><p id="cadenceSummary">Performance, content decisions and your next three posts.</p></div>
<ol class="feed" id="feed" aria-live="polite" aria-label="Live telemetry"></ol>
<button class="core" id="core" type="button" aria-label="Talk to Histold AI"><svg viewBox="0 0 120 120" aria-hidden="true"><defs><radialGradient id="hubg"><stop offset="0" stop-color="#fff"/><stop offset=".35" stop-color="#d4deec"/><stop offset=".7" stop-color="#a7bbd5" stop-opacity=".55"/><stop offset="1" stop-color="#a7bbd5" stop-opacity="0"/></radialGradient></defs>
<circle class="r1" cx="60" cy="60" r="56" fill="none" stroke-dasharray="3 7"/><circle class="r2" cx="60" cy="60" r="45" fill="none" stroke-dasharray="70 18 12 18"/>
<circle class="r3" cx="60" cy="60" r="34" fill="none" stroke-dasharray="2 5"/><circle class="hub" cx="60" cy="60" r="24" fill="url(#hubg)"/></svg><span id="coreState" class="hud-mono">AI core · standby</span></button></div>
<div class="kpis" id="kpis" data-page="overview"></div>
<section class="panel twothird" id="briefingPanel" data-page="overview"><div class="section-row"><h2>AI briefing</h2><button id="readBriefing" type="button">▶ Read aloud</button></div><div id="briefing"></div></section>
<section class="panel third" data-page="overview"><h2>Publish schedule</h2><div id="schedule"></div></section>
<section class="panel" data-page="overview"><h2>Views by publish day (last 28 days)</h2>
<p class="small muted">Peak cumulative views on videos published that day, rather than views earned that day.</p>
<div class="legend"><span><i class="sw" style="background:var(--fb)"></i>Facebook</span><span><i class="sw" style="background:var(--ig)"></i>Instagram</span><span><i class="sw" style="background:var(--yt)"></i>YouTube</span></div>
<div id="daily"></div></section>
<section class="panel" id="insights" data-page="insights"><div class="section-row"><h2>What’s working</h2><span id="insightsStamp" class="small muted"></span></div><p class="small muted" id="insightsScope"></p><div class="insight-grid"><div><h4 class="ok">Keep exploring</h4><div id="workingFindings" class="finding-list"></div></div><div><h4 class="warn">Needs attention</h4><div id="weakFindings" class="finding-list"></div></div></div><div id="aiTakeaway"></div></section>
<section class="panel" data-page="insights"><h2>Histold growth experiment</h2><div id="growthTrial"></div></section>
<section class="panel half" data-page="insights"><div class="section-row"><h2>Content comparison</h2><div class="segmented" aria-label="Compare content"><button data-dim="region" aria-pressed="true">Regions</button><button data-dim="length" aria-pressed="false">Length</button><button data-dim="series" aria-pressed="false">Series</button></div></div><p class="small muted">Median Facebook views per video · minimum 6 videos for a finding</p><div id="contentCompare"></div></section>
<section class="panel half" data-page="insights"><h2>Videos to learn from</h2><div class="segmented" style="margin-bottom:14px"><button id="bestPicks" aria-pressed="true">Top performers</button><button id="weakPicks" aria-pressed="false">Lower reach</button></div><div id="videoPicks" class="video-picks"></div></section>
<section class="panel" data-page="insights"><h2>Like rate by publish hour</h2><p class="muted small">Facebook and YouTube likes per view, converted to a percentile score for each publish hour. Filled bars are current publish hours; faded hours are outside the US/Europe window.</p><div id="hours"></div></section>
<p class="small muted" data-page="insights" style="grid-column:1/-1">Topic weights and manual pauses live on the <a href="#/strategy">Strategy</a> page.</p>
<section class="panel" id="videos" data-page="videos"><h2>Video library</h2><div class="toolbar"><input id="q" aria-label="Search video titles" placeholder="Search videos…" size="28"><select id="fSeries" aria-label="Filter series"></select><select id="fRegion" aria-label="Filter region"></select><select id="videoSort" aria-label="Sort videos"><option value="at">Latest first</option><option value="fb">Facebook views</option><option value="score">Overall score</option></select></div><div id="videoCount" class="table-caption"></div>
<div class="scroll desktop-videos" style="max-height:620px"><table id="vt"></table></div><div class="mobile-videos" id="videoCards"></div><button id="moreVideos" class="mobile-videos" style="width:100%;margin-top:12px">Show more videos</button></section>
__PANELS__
<section class="panel half" id="strategy-section" data-page="strategy"><h2>Topic strategy</h2><div id="strategy"></div></section>
<section class="panel half review" data-page="strategy"><details><summary id="reviewTitle" style="font-weight:650;cursor:pointer">Weekly notes archive</summary><p class="small muted">Earlier model-written narrative. Use the measured content findings above for current decisions.</p><div id="review"></div></details></section>
<section class="panel" id="money-section" data-page="earnings"><h2>Monetization</h2><div id="money"></div></section>
<section class="panel half" data-page="settings"><h2>Data gaps</h2><div id="gaps"></div></section>
<section class="panel half" id="healthPanel" data-page="settings"><h2>System health &amp; data freshness</h2><div class="pills" id="pills"></div></section>
<section class="panel half" data-page="overview"><h2>Operations alerts</h2><div id="operationsAlerts"></div></section>
<section class="panel half" data-page="insights"><h2>USA &amp; Europe audience</h2><div id="audienceReport"></div></section>
<section class="panel" data-page="strategy"><h2>Weekly growth review</h2><div id="weeklyOperations"></div></section>
<section class="panel half" data-page="settings"><h2>WhatsApp updates</h2><div id="whatsappStatus"></div></section>
</main>
<div class="drawer" id="drawer" hidden><div class="drawer-card" role="dialog" aria-modal="true" aria-labelledby="drawerTitle"><button class="drawer-x" id="drawerClose" type="button" aria-label="Close">✕</button><div id="drawerBody"></div></div></div>
<nav class="mobile-nav" aria-label="Mobile navigation"><a href="#/overview" data-nav="overview"><span>◈</span>Overview</a><a href="#/insights" data-nav="insights"><span>✦</span>Insights</a><a href="#/videos" data-nav="videos"><span>▤</span>Videos</a><a href="#/ai" data-nav="ai"><span>◎</span>Ask AI</a><a href="#/earnings" data-nav="earnings"><span>◉</span>Earnings</a><a href="#/settings" data-nav="settings"><span>⚙</span>Settings</a></nav>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=n=>n==null?'–':n>=1e4?(n/1e3).toFixed(1)+'k':n.toLocaleString();
const ago=iso=>{if(!iso)return null;const h=(Date.now()-new Date(iso))/36e5;return h<1?Math.round(h*60)+' min':h<48?Math.round(h)+' h':Math.round(h/24)+' d'};
const local=(iso,o)=>new Date(iso).toLocaleString([], o||{dateStyle:'medium',timeStyle:'short'});
const tz=(h,zone)=>{const d=new Date();d.setUTCHours(h,0,0,0);return d.toLocaleTimeString([], {hour:'numeric',minute:'2-digit',timeZone:zone})};
const builtLine=()=>{$('built').textContent='Data built '+local(D.built)+' · last 28 days'};builtLine();
$('topRefresh').onclick=()=>location.reload();

// HUD: clock + telemetry feed (works in the static file too)
const clock=()=>{const d=new Date();$('hudClock').innerHTML=d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})+'<small>UTC '+d.toISOString().slice(11,19)+'</small>'};clock();setInterval(clock,1000);
const HUD={log(msg){const li=document.createElement('li');li.innerHTML='<b>'+new Date().toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'})+'</b> '+esc(msg);
 $('feed').prepend(li);while($('feed').children.length>6)$('feed').lastChild.remove()},renders:[],rerender(){V=D.videos;HUD.renders.forEach(f=>{try{f()}catch(e){console.error(e)}})}};
window.HUD=HUD;$('core').onclick=()=>{location.hash='#/ai'};

// ---- pages (hash router) ----
const PAGES={overview:'Mission overview',insights:'Content intelligence',videos:'Video library',ai:'AI assistant',strategy:'Topic strategy',earnings:'Earnings',settings:'Settings & controls'};
const LEGACY={controls:'settings','strategy-section':'strategy','money-section':'earnings',main:'overview'};
function route(){let p=(location.hash.match(/^#\/?([\w-]+)/)||[])[1]||'overview';p=LEGACY[p]||p;
 if(!PAGES[p]||!document.querySelector(`main>[data-page="${p}"]`))p='overview';
 document.querySelectorAll('main>[data-page]').forEach(s=>s.classList.toggle('on',s.dataset.page===p));
 document.querySelectorAll('[data-nav]').forEach(a=>{a.classList.toggle('active',a.dataset.nav===p);a.hidden=!document.querySelector(`main>[data-page="${a.dataset.nav}"]`)});
 $('pageTitle').textContent=PAGES[p];document.title=PAGES[p]+' · Histold';HUD.page=p;scrollTo(0,0);dispatchEvent(new Event('hud-page'))}
addEventListener('hashchange',route);

// ---- videos: nicknames, chips, detail drawer ----
const nick=v=>v?.nick||v?.title||'video';
const thumb=v=>v?.yt_id?`https://i.ytimg.com/vi/${encodeURIComponent(v.yt_id)}/mqdefault.jpg`:'';
const vidKey=v=>v.yt_id||v.fb_id||v.ig_id||v.title;
HUD.findVideo=k=>D.videos.find(v=>[v.yt_id,v.fb_id,v.ig_id,v.title].some(x=>x!=null&&String(x)===String(k)));
HUD.chip=v=>`<button type="button" class="vchip" data-video="${esc(vidKey(v))}" title="${esc(v.title)}">${thumb(v)?`<img src="${thumb(v)}" alt="" loading="lazy">`:''}<span>${esc(nick(v))}</span></button>`;
HUD.openVideo=k=>{const v=HUD.findVideo(k);if(!v)return;const m=(n,l)=>`<div><b>${fmt(n)}</b><span>${l}</span></div>`;
 $('drawerBody').innerHTML=`${thumb(v)?`<img class="thumb" src="${thumb(v).replace('mqdefault','hqdefault')}" alt="">`:''}<div class="eyebrow" style="margin-top:12px">${esc(nick(v))}</div><h3 id="drawerTitle">${esc(v.title)}</h3>
 <div class="small muted">${local(v.at)} · ${esc(pretty(v.series))} · ${esc(pretty(v.region))} · ${esc(v.length)}</div>
 <div class="dstats">${m(v.fb,'Facebook count')}${m(v.fb_plays,'FB Reel plays')}${m(v.fb_initial_plays,'FB initial plays')}${m(v.fb_replays,'FB replays')}${m(v.fb_watch_seconds,'FB average watch seconds')}${m(v.ig,'Instagram views')}${m(v.yt,'YouTube views')}${m(v.fb_likes,'FB likes')}${m(v.ig_likes,'IG likes')}${m(v.yt_likes,'YT likes')}</div>
 <p class="small muted">Facebook measure: ${esc(v.fb_views_metric||'legacy exported views')} · ${esc(v.fb_insight_status||'legacy export')}. Reel plays include replays; initial plays exclude replays. Missing values are unavailable, not zero.</p><p class="small">${v.score!=null?`${D.strategy_primary_platform==='youtube'?'YouTube score':'Overall score'} <b>${v.score.toFixed(2)}</b> (percentile vs recent videos)`:'Not scored yet (under 48 hours old or not an editorial Short).'}${v.yt_pct!=null?` · YouTube viewers watched ${Math.round(v.yt_pct)}% on average`:''}</p>
 <div class="row">${v.yt_id?`<a href="https://youtube.com/shorts/${esc(v.yt_id)}" target="_blank" rel="noopener">Open on YouTube ↗</a>`:''}${v.fb_id?` · <a href="https://www.facebook.com/${esc(v.fb_id)}" target="_blank" rel="noopener">Facebook ↗</a>`:''}${HUD.ask?` · <a href="#/ai" id="askAbout">Ask AI about this video</a>`:''}</div>`;
 $('drawer').hidden=false;$('drawerClose').focus();const a=$('askAbout');if(a)a.onclick=()=>{$('drawer').hidden=true;HUD.ask(`Why did "${nick(v)}" perform the way it did, and what should I learn from it?`)}};
$('drawerClose').onclick=()=>{$('drawer').hidden=true};$('drawer').onclick=e=>{if(e.target===$('drawer'))$('drawer').hidden=true};
addEventListener('keydown',e=>{if(e.key==='Escape')$('drawer').hidden=true});
document.addEventListener('click',e=>{const c=e.target.closest('[data-video]');if(c){e.preventDefault();HUD.openVideo(c.dataset.video)}});
// Replace raw IDs, full titles and nicknames in text with video chips. Input is already-escaped HTML text.
HUD.linkVideos=html=>{const keys=[];D.videos.forEach(v=>{[v.title,v.nick,v.yt_id,v.fb_id,v.ig_id].forEach(x=>{if(x&&String(x).length>=5)keys.push([esc(String(x)),v])})});
 keys.sort((a,b)=>b[0].length-a[0].length);const slots=[];
 for(const [k,v] of keys){if(!html.includes(k))continue;html=html.split(k).join('\u0001'+slots.length+'\u0001');slots.push(v)}
 return html.replace(/(?:&quot;|[“'])?\u0001(\d+)\u0001(?:&quot;|[”'])?/g,(_,i)=>HUD.chip(slots[+i]))};

// ---- AI briefing: what changed since the last visit (computed locally, no model call) ----
HUD.address=()=>{let a='sir',n='';try{a=localStorage.getItem('hud-address')||'sir';n=localStorage.getItem('hud-name')||''}catch(e){}return a==='sir'?', sir':a==='maam'?', ma’am':a==='boss'?', boss':a==='name'&&n?', '+n:''};
HUD.say=t=>{if('speechSynthesis' in window){speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(t))}};
let briefText='';
function renderBriefing(){const now=Date.now(),h=new Date().getHours(),hello=(h<12?'Good morning':h<18?'Good afternoon':'Good evening')+HUD.address()+'.';
 const tot={fb:sum(V,'fb'),ig:sum(V,'ig'),yt:sum(V,'yt'),n:V.length};let last=null;try{last=JSON.parse(localStorage.getItem('hud-last')||'null')}catch(e){}
 const items=[],speech=[hello];const add=(cls,ic,html,say)=>{items.push(`<div class="brief-item ${cls}"><span class="ic">${ic}</span><div>${html}</div></div>`);speech.push(say)};
 if(last&&last.t&&now-last.t>5*60e3){const d=k=>tot[k]-(last[k]||0),gain=d('fb')+d('ig')+d('yt');
  add(gain>0?'up':'', gain>0?'▲':'•',`Since your last visit <b>${ago(new Date(last.t).toISOString())} ago</b>: <b>${gain>=0?'+':''}${fmt(gain)}</b> views (FB ${d('fb')>=0?'+':''}${fmt(d('fb'))}, IG ${d('ig')>=0?'+':''}${fmt(d('ig'))}, YT ${d('yt')>=0?'+':''}${fmt(d('yt'))})${d('n')>0?` and <b>${d('n')}</b> new video${d('n')>1?'s':''}`:''}.`,
   `Since your last visit, ${gain>=0?'up':'down'} ${Math.abs(gain).toLocaleString()} views across platforms.`)}
 const week=V.filter(v=>now-new Date(v.at)<7*864e5&&v.fb>0&&v.fb_likes!=null).sort((a,b)=>b.fb_likes/b.fb-a.fb_likes/a.fb);
 if(week[0])add('up','★',`Top video this week: ${HUD.chip(week[0])} with <b>${(100*week[0].fb_likes/week[0].fb).toFixed(2)}%</b> Facebook like rate.`,`The standout this week is ${nick(week[0])}, with a ${(100*week[0].fb_likes/week[0].fb).toFixed(2)} percent Facebook like rate.`);
 const W=(E.working||[])[0],N=(E.not_working||[])[0];
 if(W)add('up','✦',`<b>${esc(pretty(W.option))}</b> ${esc(W.dimension)} is running <b>${W.vs_baseline_pct>0?'+':''}${W.vs_baseline_pct}%</b> above your channel median in like lift.`,`${pretty(W.option)} is running ${W.vs_baseline_pct} percent above your median.`);
 if(N)add('warn','▼',`<b>${esc(pretty(N.option))}</b> ${esc(N.dimension)} is <b>${N.vs_baseline_pct}%</b> below median; worth a lighter touch.`,`${pretty(N.option)} is lagging, ${Math.abs(N.vs_baseline_pct)} percent below median.`);
 const stale=Object.entries(D.freshness).filter(([k,v])=>!v||(now-new Date(v))/36e5>limits[k]*4).map(([k])=>k);
 if(stale.length)add('bad','!',`Stale data: ${stale.map(esc).join(', ')}. Numbers may lag.`,`One caveat: ${stale.join(' and ')} ${stale.length>1?'are':'is'} out of date.`);
 if(D.health.problems.length)add('bad','!',`<b>${D.health.problems.length}</b> laptop errors in the last 24 hours. See <a href="#/settings">Settings → System health</a>.`,`There were ${D.health.problems.length} errors on the laptop runner today.`);
 const nx=K0.next;if(nx)add('','◷',`Next publish <b>${local(nx.toISOString(),{weekday:'short',hour:'numeric',minute:'2-digit'})}</b> · ${D.posts_per_day} posts a day.`,`Next video goes out at ${local(nx.toISOString(),{hour:'numeric',minute:'2-digit'})}.`);
 if(!stale.length&&!D.health.problems.length)speech.push('All systems nominal.');
 $('briefing').innerHTML=`<div class="brief"><div class="brief-hello">${esc(hello)}</div>${items.join('')}</div>`;briefText=speech.join(' ')}
$('readBriefing').onclick=()=>HUD.say(briefText);
addEventListener('beforeunload',()=>{try{localStorage.setItem('hud-last',JSON.stringify({t:Date.now(),fb:sum(V,'fb'),ig:sum(V,'ig'),yt:sum(V,'yt'),n:V.length}))}catch(e){}});

// health pills
const limits={'YouTube export':3,'Facebook/Instagram export':3,'Topic strategy':6,'Growth plan':30,'Laptop dispatcher':2};
function renderPills(){let pills=Object.entries(D.freshness).map(([k,v])=>{const h=v?(Date.now()-new Date(v))/36e5:1e9;const c=h<=limits[k]?'ok':h<=limits[k]*4?'warn':'bad';
 return `<span class="pill"><b class="${c}">●</b> ${esc(k)}: ${v?ago(v)+' ago':'never'}</span>`});
const p=D.health.problems;pills.push(`<span class="pill" title="${esc(p.join('\n'))}"><b class="${p.length?'bad':'ok'}">●</b> Laptop errors (24h): ${p.length}</span>`);
$('pills').innerHTML=pills.join('')}
renderPills();HUD.renders.push(renderPills,builtLine);

// Local-AI selections use only evidence IDs validated against computed statistics.
const pretty=s=>String(s||'').replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
let E,AI,AE,choice;
function rate(value){return value==null?'–':(100*value).toFixed(2)+'%'}
function lift(value){return value==null?'–':Number(value).toFixed(2)+'×'}
function renderInsights(){E=D.content_evidence||{};AI=D.ai_insights?.evidence?.metric===E.metric?D.ai_insights:null;AE=AI?.evidence||E;choice=AI?.interpretation;
$('insightsStamp').textContent=AI?`${AI.model} · ${ago(AI.generated)} ago`:'Measured analytics';
$('insightsScope').textContent=`${AE.mature_videos||0} videos aged 48 hours–28 days · channel median like lift ${lift(AE.baseline_median)} (likes vs expected across YouTube, Facebook and Instagram; 1.00× = channel average). Findings require ${AE.min_sample||6} videos; small gaps remain exploratory.`;
findings('workingFindings',AE.working||[],false);findings('weakFindings',AE.not_working||[],true);
$('aiTakeaway').innerHTML=(choice?`<div class="ai-note"><div class="eyebrow">Qwen’s interpretation · hypothesis</div><p>${esc(choice.title_hypothesis)}</p><b>Next test:</b> ${esc(choice.next_test)}</div>`:'')+`<details class="small muted" style="margin-top:13px"><summary>How to read these findings</summary><p>${(AE.limitations||[]).map(esc).join('</p><p>')}</p><p>New series with fewer than six measured videos are exploratory; do not pause them on this evidence alone.</p></details>`}
function findings(id,list,weak){$(id).innerHTML=list.length?list.slice(0,3).map(g=>`<article class="finding ${weak?'weak':''}"><b>${esc(pretty(g.option))} <span class="muted small">${esc(g.dimension)}</span></b><span class="delta">${g.vs_baseline_pct>0?'+':''}${g.vs_baseline_pct}%</span> <span class="small">vs channel median</span><p>${lift(g.median)} median like lift · ${g.measured_n} measured videos</p></article>`).join(''):'<p class="empty small">No supported finding yet. Keep gathering data.</p>'}
renderInsights();
let curDim='region',curWeak=false;
function comparison(dim){curDim=dim;const groups=(E.groups||[]).filter(g=>g.dimension===dim).sort((a,b)=>(b.median??-1)-(a.median??-1)),max=Math.max(.0001,...groups.map(g=>g.median||0));
 $('contentCompare').innerHTML=groups.map(g=>`<div class="compare-row"><div>${esc(pretty(g.option))}<div class="sample">${g.measured_n} measured${g.enough_data?'':' · early data'}</div></div><div class="track"><div class="fill" style="width:${(g.median||0)/max*100}%;opacity:${g.enough_data?1:.3}"></div></div><div style="text-align:right"><b>${lift(g.median)}</b><div class="sample">median like lift</div></div></div>`).join('')||'<p class="empty">No comparison data yet.</p>';
 document.querySelectorAll('[data-dim]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.dim===dim)))}
document.querySelectorAll('[data-dim]').forEach(b=>b.onclick=()=>comparison(b.dataset.dim));comparison('region');
function picks(weak=false){curWeak=weak;const rows=(weak?E.weak_videos:E.best_videos)||[];$('videoPicks').innerHTML=rows.slice(0,3).map(r=>({...(HUD.findVideo(r.yt_id)||HUD.findVideo(r.title)||r),like_lift:r.like_lift})).map((v,i)=>`<article class="pick"><span class="rank">${i+1}</span><div><div class="pick-title"><a href="#" data-video="${esc(vidKey(v))}"><b>${esc(nick(v))}</b></a><div class="small muted">${esc(v.title)}</div></div><div class="small muted"><b>${lift(v.like_lift)} like lift</b> · ${esc(pretty(v.region))} · ${esc(v.length)}</div></div></article>`).join('')+(weak?'<p class="small muted">Zero views may reflect distribution or reporting; check before judging content quality.</p>':'');$('bestPicks').setAttribute('aria-pressed',String(!weak));$('weakPicks').setAttribute('aria-pressed',String(weak))}
$('bestPicks').onclick=()=>picks();$('weakPicks').onclick=()=>picks(true);picks();
HUD.renders.push(renderInsights,()=>comparison(curDim),()=>picks(curWeak));

// KPIs: count-up numbers + 14-day sparkline per platform (by publish day)
let V=D.videos;
const sum=(a,k)=>a.reduce((s,v)=>s+(v[k]||0),0), avg=(a,k)=>{const x=a.filter(v=>v[k]!=null);return x.length?sum(x,k)/x.length:null};
const prevK={}, still=matchMedia('(prefers-reduced-motion: reduce)').matches;
function countTo(el,key,to){const from=prevK[key]??0;prevK[key]=to;if(from===to||still){el.textContent=fmt(to);return}
 if(from){el.classList.remove('tick');void el.offsetWidth;el.classList.add('tick')}
 const t0=performance.now(),step=t=>{const p=Math.min(1,(t-t0)/1300),e=1-Math.pow(1-p,3);el.textContent=fmt(Math.round(from+(to-from)*e));if(p<1)requestAnimationFrame(step)};requestAnimationFrame(step)}
function spark(k,color){const n=14,now=Date.now(),pts=Array(n).fill(0);V.forEach(v=>{const i=n-1-Math.floor((now-new Date(v.at))/864e5);if(i>=0&&i<n)pts[i]+=v[k]||0});
 const max=Math.max(1,...pts),xy=pts.map((y,i)=>`${(i/(n-1)*100).toFixed(1)},${(30-y/max*28).toFixed(1)}`).join(' ');
 return `<svg class="spark" viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden="true"><polygon points="0,32 ${xy} 100,32" fill="${color}"/><polyline points="${xy}" stroke="${color}"/></svg>`}
function renderKpis(){const now=Date.now(),in7=V.filter(v=>now-new Date(v.at)<7*864e5);
 const next=(()=>{for(let i=0;i<48;i++){const d=new Date();d.setUTCMinutes(0,0,0);d.setUTCHours(d.getUTCHours()+i+1);if(D.hours.includes(d.getUTCHours()))return d}})();
 const reelRows=V.filter(v=>v.fb_plays!=null),fbTotal=reelRows.length?sum(reelRows,'fb_plays'):sum(V,'fb');
 const kpis=[['fb',reelRows.length?'Facebook Reel plays':'Facebook legacy views',fbTotal,reelRows.length?reelRows.length+' of '+V.length+' videos measured · includes replays; missing excluded':V.filter(v=>v.fb!=null).length+' measured videos · legacy count definition','var(--fb)'],
  ['ig','Instagram views',sum(V,'ig'),V.filter(v=>v.ig!=null).length+' measured videos','var(--ig)'],
  ['yt','YouTube views',sum(V,'yt'),V.filter(v=>v.yt!=null).length+' measured videos','var(--yt)'],
  ['next','Next publish',next?local(next.toISOString(),{hour:'numeric',minute:'2-digit'}):'–',(next?local(next.toISOString(),{weekday:'short'})+' · ':'')+D.posts_per_day+' posts per day']];
 $('kpis').innerHTML=kpis.map(([k,l,v,s,c])=>`<div class="kpi"><div class="l">${l}</div><div class="v" data-k="${k}">${typeof v=='number'?fmt(prevK[k]??0):esc(v)}</div><div class="s">${esc(s)}</div>${c&&k!=='fb'?spark(k,c):''}</div>`).join('');
 kpis.forEach(([k,,v])=>{if(typeof v=='number')countTo(document.querySelector(`.kpi .v[data-k="${k}"]`),k,v)});
 $('cadenceSummary').textContent=`${D.posts_per_day} scheduled posts daily · ${in7.length} videos published in 7 days · ${V.length} in this 28-day view`;
 return {fb:fbTotal,ig:sum(V,'ig'),yt:sum(V,'yt'),next,in7:in7.length}}
const K0=renderKpis();HUD.renders.push(renderKpis);
HUD.log('Systems online · '+V.length+' videos in 28-day window');
HUD.log('FB '+fmt(K0.fb)+' · IG '+fmt(K0.ig)+' · YT '+fmt(K0.yt)+' views');
if(K0.next)HUD.log('Next publish '+local(K0.next.toISOString(),{weekday:'short',hour:'numeric',minute:'2-digit'}));
HUD.log(D.health.problems.length?D.health.problems.length+' laptop errors in 24h':'Laptop runner: no errors in 24h');
renderBriefing();HUD.renders.push(renderBriefing);

// daily stacked bars
function renderDaily(){const now=Date.now(),days=[];for(let i=27;i>=0;i--){const d=new Date(now-i*864e5);days.push(d.toISOString().slice(0,10))}
 const by=Object.fromEntries(days.map(d=>[d,{fb:0,ig:0,yt:0,n:0}]));
 V.forEach(v=>{const d=by[new Date(v.at).toISOString().slice(0,10)];if(d){d.fb+=v.fb||0;d.ig+=v.ig||0;d.yt+=v.yt||0;d.n++}});
 const max=Math.max(1,...days.map(d=>by[d].fb+by[d].ig+by[d].yt)),W=760,H=200,bw=W/days.length;
 let s=`<svg viewBox="0 0 ${W} ${H+28}" role="img" aria-label="Views by publish day">`;
 [0,.5,1].forEach(f=>{const y=H-f*H;s+=`<line x1="0" x2="${W}" y1="${y}" y2="${y}" stroke="var(--line)"/><text x="2" y="${y-3}">${fmt(Math.round(max*f))}</text>`});
 days.forEach((d,i)=>{let y=H;const x=i*bw+3,w=bw-6,b=by[d];
  [['fb','var(--fb)'],['ig','var(--ig)'],['yt','var(--yt)']].forEach(([k,c])=>{const h=b[k]/max*H;y-=h;s+=`<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}" rx="2"><title>${d}: ${k.toUpperCase()} ${b[k].toLocaleString()} (${b.n} videos)</title></rect>`});
  if(i%4==0)s+=`<text x="${x}" y="${H+16}">${d.slice(5)}</text>`});
 $('daily').innerHTML=s+'</svg>'}
renderDaily();HUD.renders.push(renderDaily);

// schedule
(()=>{const pl=D.plan||{};let s='<div class="hours">'+D.hours.map(h=>`<div class="hour"><b>${tz(h)}</b><div class="small muted">${String(h).padStart(2,'0')}:00 UTC</div><div class="small">NY ${tz(h,'America/New_York')} · Paris ${tz(h,'Europe/Paris')}</div></div>`).join('')+'</div>';
 s+=`<p class="small muted">Source: ${esc(D.hours_source)}</p>`;
 if(pl.status)s+=`<p class="small"><b>Agent:</b> ${esc(pl.status)}</p>`;
 const hist=(pl.history||[]).slice(-5).reverse();
 const what=c=>c.pinned?'pinned '+c.pinned.map(h=>String(h).padStart(2,'0')).join(', ')+' UTC':c.removed!=null?`${String(c.removed).padStart(2,'0')}→${String(c.added).padStart(2,'0')} UTC`:'';
 s+=hist.length?'<h4>Recent changes</h4><ul class="small">'+hist.map(c=>`<li>${local(c.at,{dateStyle:'medium'})}: ${what(c)} — ${esc(c.reason)}</li>`).join('')+'</ul>':'<p class="empty small">No hour changes yet.</p>';
 $('schedule').innerHTML=s})();

// reach by hour
function renderHours(){const W=760,H=150,bw=W/24;let s=`<svg viewBox="0 0 ${W} ${H+44}" role="img" aria-label="Like rate by publish hour">`;
 for(let h=0;h<24;h++){const st=D.hour_stats[h],x=h*bw+3,w=bw-6,on=D.hours.includes(h),ok=D.allowed_hours.includes(h);
  if(st){const bh=st.shrunk*H;s+=`<rect x="${x}" y="${H-bh}" width="${w}" height="${bh}" rx="3" fill="var(--accent)" opacity="${on?1:ok?.45:.18}"><title>${h}:00 UTC · score ${st.shrunk} · ${st.n} videos</title></rect><text x="${x+w/2}" y="${H-bh-4}" text-anchor="middle">${st.n}</text>`}
  else s+=`<rect x="${x}" y="${H-4}" width="${w}" height="4" fill="var(--line)"><title>${h}:00 UTC · no data</title></rect>`;
  if(on)s+=`<circle cx="${x+w/2}" cy="${H+8}" r="3" fill="var(--accent)"/>`;
  s+=`<text x="${x+w/2}" y="${H+24}" text-anchor="middle">${h}</text>`;
  if(h%3==0)s+=`<text x="${x+w/2}" y="${H+38}" text-anchor="middle">${tz(h)}</text>`}
 s+=`<line x1="0" x2="${W}" y1="${H-.5*H}" y2="${H-.5*H}" stroke="var(--line)" stroke-dasharray="4 4"/></svg>`;
 $('hours').innerHTML=s+'<p class="small muted">Row 1: UTC hour (numbers above bars = videos). Row 2: your local time.</p>'}
renderHours();HUD.renders.push(renderHours);

function renderGrowthTrial(){const t=D.growth_trial||{},c=t.configuration||{},r=t.report||{},rows=r.lanes||[];
 const names={ingenious_solutions:'Ingenious solutions',decisions:'Decisions with consequences',everyday_origins:'Everyday objects'};
 $('growthTrial').innerHTML=`<p>${esc(c.id||'No trial configured')} · ${c.enabled?'Enabled':'Inactive'} · ${fmt(c.posts)} planned assignments</p><p class="small muted">Three content lanes · fixed 35-second target · first observations at 24 hours, 72 hours and seven days. Columns below compare only recorded 72-hour observations. Missing values are unavailable.</p><div class="scroll"><table><thead><tr><th>Lane</th><th>Published</th><th>YouTube median like rate at 72h</th><th>YT measured</th><th>Facebook median like rate at 72h</th><th>FB measured</th><th>Facebook median watch seconds at 72h</th><th>FB watch measured</th></tr></thead><tbody>`+Object.entries(names).map(([key,label])=>{const v=rows.find(x=>x.id===c.id&&x.lane===key)||{};return `<tr><td>${esc(label)}</td><td>${fmt(v.published??0)}</td><td>${rate(v.youtube?.median_like_rate_72h)}</td><td>${fmt(v.youtube?.like_rate_samples_72h??0)}</td><td>${rate(v.facebook?.median_like_rate_72h)}</td><td>${fmt(v.facebook?.like_rate_samples_72h??0)}</td><td>${fmt(v.facebook?.median_watch_seconds_72h)}</td><td>${fmt(v.facebook?.watch_seconds_samples_72h??0)}</td></tr>`}).join('')+`</tbody></table></div><p class="small muted">${esc(r.note||'Collecting observations. No winner is declared from a tiny sample, and older lifetime counts are never backfilled as historical checkpoints.')}</p>`;
}renderGrowthTrial();HUD.renders.push(renderGrowthTrial);

// video table
const cols=[['at','Published'],['title','Title'],['series','Series'],['region','Region'],['length','Length'],['fb','FB count','n'],['fb_plays','FB Reel plays','n'],['fb_initial_plays','FB initial plays','n'],['fb_replays','FB replays','n'],['ig','IG views','n'],['yt','YT views','n'],['yt_pct','YT % viewed','n'],['score','Score','n']];
let sortK='at',sortD=-1,videoLimit=12;
const opts=(id,k,label)=>{$(id).innerHTML=`<option value="">${label}</option>`+[...new Set(V.map(v=>v[k]).filter(Boolean))].sort().map(x=>`<option>${esc(x)}</option>`).join('')};
opts('fSeries','series','All series');opts('fRegion','region','All regions');
function table(){const q=$('q').value.toLowerCase(),fs=$('fSeries').value,fr=$('fRegion').value;
 const rows=V.filter(v=>(!q||(v.title+' '+(v.nick||'')).toLowerCase().includes(q))&&(!fs||v.series==fs)&&(!fr||v.region==fr))
  .sort((a,b)=>{const x=a[sortK],y=b[sortK];return x==null?1:y==null?-1:(x>y?1:x<y?-1:0)*sortD});
 $('vt').innerHTML='<thead><tr>'+cols.map(([k,l,c])=>`<th class="${c||''}" data-k="${k}">${l}${sortK==k?(sortD>0?' ▲':' ▼'):''}</th>`).join('')+'</tr></thead><tbody>'+
 rows.map(v=>`<tr><td>${local(v.at,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})}</td><td class="t"><a href="#" data-video="${esc(vidKey(v))}"><b>${esc(nick(v))}</b></a><div class="small muted">${esc(v.title)}</div></td><td>${esc(v.series)}</td><td>${esc(v.region)}</td><td>${esc(v.length)}</td><td class="n">${fmt(v.fb)}</td><td class="n">${fmt(v.fb_plays)}</td><td class="n">${fmt(v.fb_initial_plays)}</td><td class="n">${fmt(v.fb_replays)}</td><td class="n">${fmt(v.ig)}</td><td class="n">${fmt(v.yt)}</td><td class="n">${v.yt_pct==null?'–':Math.round(v.yt_pct)+'%'}</td><td class="n">${v.score==null?'<span class="muted" title="under 48h old or not an editorial Short">–</span>':v.score.toFixed(2)}</td></tr>`).join('')+'</tbody>';
 $('videoCount').textContent=rows.length+' matching videos · Facebook uses latest export; other counts use highest snapshots. Reel plays include replays; legacy counts differ.';
 $('videoCards').innerHTML=rows.slice(0,videoLimit).map(v=>`<article class="video-card"><div class="meta"><span>${local(v.at,{month:'short',day:'numeric'})}</span><span>${esc(pretty(v.region))} · ${esc(v.length)}</span></div><div class="title"><a href="#" data-video="${esc(vidKey(v))}"><b>${esc(nick(v))}</b></a><div class="small muted">${esc(v.title)}</div></div><div class="video-metrics"><div><b>${fmt(v.fb)}</b><span>Facebook</span></div><div><b>${fmt(v.ig)}</b><span>Instagram</span></div><div><b>${fmt(v.yt)}</b><span>YouTube</span></div></div><div class="small muted" style="margin-top:9px">${esc(pretty(v.series))} · FB plays ${fmt(v.fb_plays)} · initial ${fmt(v.fb_initial_plays)} · replays ${fmt(v.fb_replays)}${v.yt_pct!=null?' · YT viewed '+Math.round(v.yt_pct)+'%':''}</div></article>`).join('')||'<p class="empty">No videos match these filters.</p>';
 $('moreVideos').hidden=rows.length<=videoLimit;
 document.querySelectorAll('#vt th').forEach(th=>th.onclick=()=>{const k=th.dataset.k;sortD=sortK==k?-sortD:-1;sortK=k;table()})}
['q','fSeries','fRegion'].forEach(id=>$(id).oninput=()=>{videoLimit=12;table()});$('videoSort').onchange=()=>{sortK=$('videoSort').value;sortD=-1;table()};$('moreVideos').onclick=()=>{videoLimit+=12;table()};table();HUD.renders.push(table);

// strategy
(()=>{const st=D.strategy||{};if(!st.weights){$('strategy').innerHTML='<p class="empty">No strategy yet.</p>';return}
 let s=`<p class="small muted">${st.videos_scored} videos scored · updated ${ago(st.updated)} ago. Weights decide how often each option is picked for new videos.</p>`;
 const ov=D.overrides||{};
 for(const [dim,w] of Object.entries(st.weights)){const max=Math.max(...Object.values(w)),o=ov[dim]||{};s+=`<h4>${esc(dim.replace('_',' '))}</h4>`+Object.entries(w).sort((a,b)=>b[1]-a[1]).map(([k,v])=>{const tag=(o.paused||[]).includes(k)?'<span class="tag">paused</span>':(o.boost||{})[k]?`<span class="tag">×${o.boost[k]}</span>`:'';return `<div class="wrow"><span>${esc(k)}${tag}</span><div class="bar" style="width:${v/max*100}%"></div><span class="n">${Math.round(v*100)}%</span></div>`}).join('')}
 if(Object.keys(ov).filter(k=>k!='updated').length)s+='<p class="small muted">Tags show your manual pauses and boosts; new videos apply them on top of these computed weights.</p>';
 if(st.winners)s+='<h4>Best recent</h4><ul class="small">'+st.winners.slice(0,5).map(t=>`<li>${esc(t)}</li>`).join('')+'</ul>';
 $('strategy').innerHTML=s})();

// monetization
(()=>{const m=D.monetization,a=D.monetization_api;if(a?.available){const money=v=>a.currency?new Intl.NumberFormat(undefined,{style:'currency',currency:a.currency,maximumFractionDigits:2}).format(Number(v)):v+' (unit not verified)';
 const hasRolling=a.rolling_28_excluding_bonuses!=null,amount=money(hasRolling?a.rolling_28_excluding_bonuses:a.total);
 $('money').innerHTML=`<div class="eyebrow">Facebook · ${hasRolling?'Meta rolling 28-day estimate':'Daily-detail subtotal'} excluding bonuses</div><div style="font-size:36px;font-weight:750;margin:12px 0">${esc(amount)}</div><p>Through ${local(a.rolling_bucket_end||a.last_bucket_end,{dateStyle:'medium'})} · estimated, not a payout</p>
 <div class="finding ${a.bonus_earnings!=null?'':'weak'}"><b>Extra Bonus: ${a.bonus_earnings!=null?esc(money(a.bonus_earnings)):'unavailable'}</b><p>${a.bonus_earnings!=null?a.bonus_daily_buckets+' daily buckets returned by Meta. This covers the Extra Bonus field, not every possible bonus program.':esc(a.bonus_status||'Unavailable does not mean zero.')}</p></div>
 <p class="small">Daily-detail subtotal: <b>${esc(money(a.total))}</b> across ${a.daily_buckets} buckets.</p>${a.reconciliation?'<p class="small warn">'+esc(a.reconciliation)+'</p>':''}<p class="small"><b>All-in total including every bonus: not verified.</b></p>
 <p class="small muted">Fetched ${ago(a.rolling_checked||a.checked)} ago directly from Meta · ${esc(a.version)}. Private collection is attempted hourly when local credentials are configured; see collection status below.</p><p class="small">Per-Reel earnings require a matched Page post and a successful earnings response. Unavailable values are not converted into revenue-per-view estimates.</p><details class="small muted"><summary>Source &amp; access details</summary><p>${esc(a.metric)} · ${esc(a.currency_source)}</p><p>Daily bucket end times: ${local(a.first_bucket_end)} – ${local(a.last_bucket_end)}.</p>${(a.limitations||[]).map(t=>'<p>'+esc(t)+'</p>').join('')}${(a.per_video_errors||[]).map(t=>'<p>'+esc(t)+'</p>').join('')}</details>`;if(m)$('money').innerHTML+='<details><summary>Imported Reel-level report</summary><pre class="small" style="white-space:pre-wrap">'+esc(JSON.stringify(m,null,2))+'</pre></details>';return}
 if(!m){$('money').innerHTML=`<p><b class="warn">No earnings data.</b> No earnings snapshot or CSV report is available on this laptop.</p>
<ul class="small"><li><b>Now:</b> export your earnings CSV in Meta Business Suite (Monetization → Earnings) and run<br><code>.venv\\Scripts\\python scripts\\import_facebook_monetization.py earnings.csv</code><br>in <code>D:\\histold\\YT-Automation</code>. It stays on this laptop (<code>data/private/</code>, never committed).</li>
<li><b>Status:</b> you reported Facebook monetization active. This app cannot independently verify eligibility or payout status. YouTube and Instagram monetization status is not recorded.</li>
<li>Automatic earnings depend on the reporting access Meta makes available to this app; granting a permission alone does not guarantee it.</li></ul>`;return}
 $('money').innerHTML='<pre class="small" style="white-space:pre-wrap">'+esc(JSON.stringify(m,null,2)).slice(0,4000)+'</pre>'})();

// review & gaps
function renderOperations(){const o=D.operations||{},a=D.audience||{},w=o.weekly_review||{};
 $('operationsAlerts').innerHTML=o.generated?'<p class="small muted">Checked '+esc(local(o.generated))+' · workflow checks '+esc(o.workflow_check)+'</p>'+(o.alerts?.length?o.alerts.map(x=>'<div class="finding"><b class="'+(x.severity==='error'?'bad':'warn')+'">'+esc(x.message)+'</b></div>').join(''):'<p class="ok">No active alerts in the monitored checks.</p>'):'<p class="muted">First monitoring check pending.</p>';
 $('operationsAlerts').innerHTML+='<p class="small muted">Automatic recovery: bounded analytics refreshes and local service restarts. '+esc(o.export_source||'Source verification pending.')+'</p>'+(o.repairs||[]).map(r=>'<div class="finding"><b>'+esc(r.action)+' · '+esc(r.status)+'</b><p class="small">'+esc(r.message)+'</p></div>').join('')+((o.recent_repairs||[]).length?'<details><summary>Recent recovery history</summary>'+(o.recent_repairs||[]).slice(-5).reverse().map(r=>'<p class="small">'+esc(local(r.at))+' · '+esc(r.action)+' · '+esc(r.status)+'</p>').join('')+'</details>':'');
 $('operationsAlerts').innerHTML+='<p class="small muted">Automatic recovery: enabled · '+esc(o.export_source||'source check pending')+'</p>'+(o.repairs||[]).map(r=>'<div class="finding"><b>'+esc(r.action)+' · '+esc(r.status)+'</b><p class="small">'+esc(r.message)+'</p></div>').join('')+(o.recent_repairs?.length?'<details><summary>Recent recovery activity</summary>'+o.recent_repairs.slice(-5).reverse().map(r=>'<p class="small">'+esc(local(r.at))+' · '+esc(r.action)+' · '+esc(r.status)+'</p>').join('')+'</details>':'');
 const summaries=w.audience||{};
 $('audienceReport').innerHTML='<p class="small muted">Actual audience locations, separate from the historical region a video discusses. Europe uses a broad reporting-country group including UK, Russia and Turkey.</p>'+Object.entries(summaries).map(([p,r])=>'<div class="finding"><b>'+esc(p)+'</b><p>'+esc(r.basis||r.status)+' · '+(r.usa_europe_share_of_reported==null?'Unavailable':(r.usa_europe_share_of_reported*100).toFixed(1)+'% USA + Europe of reported countries')+'</p><p class="small muted">'+esc(r.reason||r.note||'')+'</p></div>').join('')+(Object.keys(summaries).length?'':'<p>Audience collection pending.</p>');
 const trend=w.youtube_week_comparison,group=g=>esc(g.option)+' ('+g.n+' videos; median like lift '+lift(g.median)+')';
 $('weeklyOperations').innerHTML=w.generated?'<p class="small muted">Updated '+esc(local(w.generated))+' · advisory only</p><h4>Working</h4><p>'+((w.working||[]).slice(0,3).map(group).join('<br>')||'Insufficient measured evidence.')+'</p><h4>Underperforming</h4><p>'+((w.not_working||[]).slice(0,3).map(group).join('<br>')||'Insufficient measured evidence.')+'</p>'+(trend?'<h4>YouTube weekly comparison</h4><p>'+esc(trend.current.start)+'–'+esc(trend.current.end)+': '+fmt(trend.current.views)+' views; +'+fmt(trend.current.subscribersGained)+' subscribers, −'+fmt(trend.current.subscribersLost)+' lost. Previous window: '+fmt(trend.previous.views)+' views; +'+fmt(trend.previous.subscribersGained)+' gained, −'+fmt(trend.previous.subscribersLost)+' lost.</p><p class="small muted">'+(trend.complete?'Both windows contain seven returned days.':'Incomplete reporting windows; do not treat differences as a full-week comparison.')+'</p><details><summary>Daily retention values</summary><pre class="small">'+esc(JSON.stringify(trend.current.daily_retention,null,2))+'</pre></details>':'<p>Daily audience report pending.</p>')+'<h4>Recommendations to review</h4><ul>'+(w.proposals||[]).map(p=>'<li>'+esc(p)+'</li>').join('')+'</ul><p class="small muted">Earnings stay in the Earnings page; unverified bonuses are excluded. Apply changes through the existing confirmation controls.</p>':'<p>First weekly review pending.</p>';
 $('whatsappStatus').innerHTML='<p><b>'+esc(o.notification?.status||'Not configured')+'</b> · daily briefing at 9:00 AM IST.</p><p class="small muted">Uses only your configured recipient. Gateway acceptance is not proof of delivery. Calls and remote publishing commands are not enabled.</p>';
}renderOperations();HUD.renders.push(renderOperations);
(()=>{const s=D.earnings_status,y=D.youtube_earnings;
 if(s){const box=document.createElement('div');box.className='finding';box.innerHTML='<b>Automatic earnings collection</b><p class="small">Last attempt '+esc(local(s.checked))+'</p>'+['facebook','youtube'].map(p=>'<p class="small"><b>'+esc(p)+': '+esc(s[p]?.status||'unknown')+'</b> · '+esc(s[p]?.message||'Read-only report collected; estimates may be revised.')+'</p>').join('');$('money').appendChild(box)}
 if(y){const rows=y.data?.rows||[],sum=rows.reduce((n,r)=>n+Number(r[1]||0),0),box=document.createElement('div');box.className='finding';box.innerHTML='<b>YouTube estimated revenue: '+esc(new Intl.NumberFormat(undefined,{style:'currency',currency:y.currency}).format(sum))+'</b><p class="small">Requested '+esc(y.requested_start)+'–'+esc(y.requested_end)+' · latest returned day '+esc(y.latest_returned_day||'none')+'. Not a payout statement.</p>';$('money').appendChild(box)}
})();
if(D.review){$('reviewTitle').textContent='Weekly notes archive · '+D.review.name;$('review').innerHTML=D.review.html}else $('review').innerHTML='<p class="empty">The first review is written on the laptop\'s next weekly run.</p>';
(()=>{const g=Object.entries(D.gaps);$('gaps').innerHTML=g.length?'<p class="small muted">Metrics the platform APIs did not return for at least one recent video:</p>'+g.map(([p,m])=>`<h4>${esc(p)}</h4><ul class="small">`+Object.entries(m).map(([k,why])=>`<li><code>${esc(k)}</code> — ${esc(why)}</li>`).join('')+'</ul>').join(''):'<p class="ok">No missing-metric flags in the available exports. This does not establish complete platform coverage.</p>'})();
route();
</script>__LIVE_JS__<script>route()</script></body></html>
"""


def render(data: dict, head: str = '', panels: str = '', live_js: str = '') -> str:
    blob = json.dumps(data, separators=(',', ':'), default=str).replace('</', '<\\/')
    document = (PAGE.replace('__HEAD__', head).replace('__PANELS__', panels)
                .replace('__LIVE_JS__', live_js).replace('__DATA__', blob))
    switcher = ('<label for="dashboardChannel" class="small">Channel</label>'
                '<select id="dashboardChannel" aria-label="Switch channel" '
                'onchange="location.assign(\'/?channel=\'+this.value)">'
                '<option value="histold" selected>Histold</option><option value="shotsnip">Shotsnip</option></select>')
    document = document.replace('<span class="brandmark">H</span>Histold', switcher)
    document = document.replace('<h1 id="pageTitle">', '<select aria-label="Switch channel on mobile" class="channel-mobile" onchange="location.assign(\'/?channel=\'+this.value)"><option value="histold">Histold</option><option value="shotsnip">Shotsnip</option></select><h1 id="pageTitle">')
    return document.replace('</head>', '<style>.brand{display:grid;gap:5px}.brand select{max-width:165px;font-size:17px}.channel-mobile{display:none}@media(max-width:699px){.channel-mobile{display:block;margin-bottom:8px}}</style></head>')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--out', type=Path, default=DEFAULT_OUT)
    ap.add_argument('--log', type=Path, default=DEFAULT_LOG)
    args = ap.parse_args()
    data = collect(datetime.now(timezone.utc), args.log)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix('.tmp')
    tmp.write_text(render(data), encoding='utf-8')
    tmp.replace(args.out)
    print(f"dashboard: {len(data['videos'])} videos -> {args.out}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
