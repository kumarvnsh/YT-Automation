import { useEffect, useState } from 'react';
import { ConfirmPanel, type CommandEvent, type Pending, type Send } from './Controls';
import { ArrowUpRight, Pause, Play, RotateCw, Trash2, WandSparkles } from './icons';
import { mediaUrl } from './Media';

type Time = (value: string | null) => string;
type Stats = Record<'ig_reach' | 'ig_saved' | 'ig_likes' | 'ig_comments' | 'ig_shares' | 'ig_views'
  | 'fb_reactions' | 'fb_comments' | 'fb_shares', number | null>;
export type DncPost = {
  id: string; status: string; label: string; pillar: string; pillar_label: string; format: 'image' | 'carousel' | 'reel';
  for_slot: string | null; headline: string | null; body: string | null; images: string[]; video: string | null;
  sources: { publisher: string | null; url: string | null }[]; repo_url: string | null; created: string | null;
  posted_at: string | null; error: string | null; facebook_url: string | null; instagram: boolean; repost: boolean; stats: Stats;
};
export type DncData = {
  schedule: { enabled: boolean; hours_utc: number[]; approve_until: string | null; changed_at: string | null;
    image_every_hours: number | null; reel_every_hours: number | null; images_paused: boolean; reels_paused: boolean;
    stories: boolean; art?: boolean; approve_news: boolean; ramp_until: string | null; owner_set: string[]; planned_at: string | null;
    slots: { slot: string; stream: 'image' | 'reel' | null; pillar: string; format: string }[] };
  posts: DncPost[]; posted_today: number; running: boolean;
  live: { phase: string; label: string; detail: string; post_id: string | null; pillar: string | null; format: string | null;
    stage_started: string | null; heartbeat: string | null; stale: boolean; ready_images: number; ready_reels: number;
    waiting_approval: number; failed_24h: number; posted_24h: number; stories_24h: number;
    events: { at: string; kind: 'info' | 'good' | 'error'; text: string }[] };
  accounts: { facebook_followers: number | null; instagram_followers: number | null; instagram_posts: number | null;
    synced_at: string | null; errors: string[] };
};

const tone: Record<string, string> = { posted: 'good', awaiting_approval: 'warn', failed: 'warn', partly_posted: 'warn',
  waiting_plans: 'warn', skipped: 'neutral', making: 'neutral', approved: 'good', posting: 'good' };
const ist = (hour: number) => { const m = (hour * 60 + 330) % 1440; const h = Math.floor(m / 60);
  return `${(h % 12) || 12}:${String(m % 60).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };
const num = (value: number | null | undefined) => value === null || value === undefined ? '—' : new Intl.NumberFormat('en-IN').format(value);
const slotTime = (slot: string | null, time: Time) => slot ? time(slot.length === 13 ? slot + ':00:00Z' : slot) + ' IST' : '';
const pillars: [string, string][] = [['', 'Planned for the next slot'], ['repo', 'Repo of the day'], ['news', 'Tech news'], ['dyk', 'Did you know'], ['tip', 'Dev tip'], ['meme', 'Meme (tech or game dev)']];
const formats: [string, string][] = [['', 'Planned format'], ['image', 'Image'], ['carousel', 'Carousel'], ['reel', 'Reel']];

function Preview({ post }: { post: DncPost }) {
  const [slide, setSlide] = useState(0);
  if (post.video) return <video className="dnc-media" src={mediaUrl(post.video)} poster={post.images[0] ? mediaUrl(post.images[0]) : undefined}
    controls preload="none" playsInline />;
  if (!post.images.length) return <div className="fact-placeholder">{post.status === 'making' ? 'Being made…' : 'No preview'}</div>;
  const index = Math.min(slide, post.images.length - 1);
  return <div className="dnc-slides">
    <img src={mediaUrl(post.images[index])} alt={post.headline ?? 'Debug and Chill post'} loading="lazy" />
    {post.images.length > 1 && <div className="dnc-dots" role="group" aria-label="Slides">
      {post.images.map((_, i) => <button key={i} className={i === index ? 'on' : ''} aria-label={`Slide ${i + 1}`}
        aria-pressed={i === index} onClick={() => setSlide(i)} />)}
    </div>}
  </div>;
}

/** Debug and Chill: schedule, approvals and every post made, with slides and reels to preview. */
export function DncPosts({ data, busy, send, recent, time }: { data: DncData; busy: boolean; send?: Send; recent?: CommandEvent; time: Time }) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [limit, setLimit] = useState(9);
  const [pillar, setPillar] = useState('');
  const [format, setFormat] = useState('');
  const waiting = data.posts.filter(post => post.status === 'awaiting_approval');
  const failed = data.posts.filter(post => post.status === 'failed').length;
  const approval = data.schedule.approve_until && new Date(data.schedule.approve_until + 'T23:59:59Z').getTime() >= Date.now();
  const command = (extra: Record<string, string | boolean>) => ({ channel: 'histold', ...extra });
  return <div className="page-stack">
    <section className="panel live-controls" aria-labelledby="dnc-heading">
      <div className="panel-head"><div><h2 id="dnc-heading">Debug and Chill posts</h2>
        <p>New repos, tech news, did you know and dev tips as images, carousels and reels on Facebook and Instagram @debugandchill.</p></div>
        <span className={'status ' + (data.schedule.enabled ? 'good' : 'neutral')}>{data.schedule.enabled ? 'On schedule' : 'Paused'}</span></div>
      <div className="live-metrics">
        <div><small>Posted today</small><strong>{data.posted_today} of {data.schedule.hours_utc.length || '—'}</strong></div>
        <div><small>Waiting for your OK</small><strong>{waiting.length}</strong></div>
        <div><small>Daily times (IST)</small><strong className="small-strong">{data.schedule.hours_utc.map(ist).join(' · ') || '—'}</strong></div>
      </div>
      <div className="live-state">
        <p>{approval ? `Until ${new Date(data.schedule.approve_until + 'T00:00:00Z').toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}, every post waits for your OK here or in Telegram. News always waits for you.`
          : 'Repos, tips and did you know posts go out on their own once they pass every check. News always waits for your OK.'}</p>
        {data.running && <p className="control-note"><WandSparkles size={14}/>A post is being made right now.</p>}
      </div>
      {send && <div className="live-buttons">
        <label className="dnc-pick">Pillar <select value={pillar} onChange={event => setPillar(event.target.value)} disabled={busy}>
          {pillars.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <label className="dnc-pick">Format <select value={format} onChange={event => setFormat(event.target.value)} disabled={busy}>
          {formats.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
        <button className="action primary" disabled={busy || data.running} onClick={() => send(command({ action: 'dnc_make', pillar, format }))}>
          <WandSparkles size={16}/>Make one now</button>
        {data.schedule.enabled
          ? <button className="action" disabled={busy} onClick={() => setPending({ title: 'Pause Debug and Chill posts?',
              detail: 'Nothing is made or posted at the daily times until you turn it back on. Waiting posts stay here.',
              command: command({ action: 'dnc_schedule', enabled: false }) })}><Pause size={16}/>Pause schedule</button>
          : <button className="action" disabled={busy} onClick={() => setPending({ title: 'Start posting on schedule?',
              detail: 'Posts are made ahead on your plans and go out at the times on the Controls page.',
              command: command({ action: 'dnc_schedule', enabled: true }) })}><Play size={16}/>Start schedule</button>}
        {failed > 0 && <button className="action" disabled={busy} onClick={() => setPending({
          title: `Remove ${failed === 1 ? 'the failed post' : `all ${failed} failed posts`} from the list?`,
          detail: 'They are hidden here. Posted and waiting posts are not touched.',
          command: command({ action: 'dnc_remove', id: 'failed' }) })}><Trash2 size={16}/>Remove failed ({failed})</button>}
      </div>}
      {recent && <p className="analytics-info" role="status">{recent.message} · {time(recent.at)} IST</p>}
      {pending && send && <ConfirmPanel pending={pending} busy={busy} send={send} close={() => setPending(null)} />}
    </section>
    {data.posts.length === 0 ? <section className="panel empty">No Debug and Chill posts yet. Use “Make one now” to create the first.</section>
      : <section className="fact-grid" aria-label="Debug and Chill posts">
        {data.posts.slice(0, limit).map(post => <article key={post.id} className="panel fact-card">
          <Preview post={post} />
          <div className="fact-body">
            <span className={'status ' + (tone[post.status] ?? 'neutral')}>{post.label}</span>
            <small>{post.pillar_label} · {post.format}{post.for_slot && !post.posted_at ? ' · for ' + slotTime(post.for_slot, time) : ''}</small>
            <strong>{post.headline ?? 'Researching…'}</strong>
            {post.body && <p>{post.body}</p>}
            {post.sources.length > 0 && <small>Sources: {post.sources.map((s, i) => <span key={i}>{i ? ', ' : ''}
              {s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.publisher ?? 'source'}</a> : s.publisher}</span>)}</small>}
            {post.error && post.status !== 'posted' && <small className="fact-error">{post.error}</small>}
            <small>{post.posted_at ? 'Posted ' + time(post.posted_at) + ' IST' : post.created ? 'Made ' + time(post.created) + ' IST' : ''}
              {post.instagram ? ' · Instagram ✓' : ''}</small>
            {post.posted_at && <small>Reach {num(post.stats.ig_reach)} · Saves {num(post.stats.ig_saved)} · Shares {num(post.stats.ig_shares)}
              {post.format === 'reel' ? ' · Views ' + num(post.stats.ig_views) : ''}</small>}
            <div className="live-buttons">
              {send && post.status === 'awaiting_approval' && <>
                <button className="action primary" disabled={busy} onClick={() => setPending({ title: 'Post this to Facebook and Instagram?',
                  detail: (post.headline ?? '') + (post.for_slot ? ' It goes out at its slot if that is still ahead.' : ''),
                  command: command({ action: 'dnc_decide', id: post.id, choice: 'approve' }) })}>Post it</button>
                <button className="action" disabled={busy} onClick={() => send(command({ action: 'dnc_decide', id: post.id, choice: 'skip' }))}>Skip</button>
              </>}
              {send && ['failed', 'waiting_plans', 'partly_posted'].includes(post.status) && <button className="action primary" disabled={busy || data.running}
                aria-label={`Retry ${post.headline ?? 'post'}`} onClick={() => send(command({ action: 'dnc_retry', id: post.id }))}>
                <RotateCw size={14}/>{post.repost ? 'Post again' : 'Retry'}</button>}
              {send && post.status === 'failed' && <button className="action" disabled={busy} aria-label={`Remove failed post ${post.headline ?? ''}`.trim()}
                onClick={() => send(command({ action: 'dnc_remove', id: post.id }))}><Trash2 size={14}/>Remove</button>}
              {post.repo_url && <a className="action" href={post.repo_url} target="_blank" rel="noreferrer">GitHub <ArrowUpRight size={14}/></a>}
              {post.facebook_url && <a className="action" href={post.facebook_url} target="_blank" rel="noreferrer">Facebook <ArrowUpRight size={14}/></a>}
            </div>
          </div>
        </article>)}
      </section>}
    {data.posts.length > limit && <div className="panel-foot"><button onClick={() => setLimit(n => n + 9)}>Show more posts</button></div>}
  </div>;
}

/** Followers on both accounts and how each posted piece did, best first. */
export function DncStats({ data, time }: { data: DncData; time: Time }) {
  const posted = data.posts.filter(post => post.posted_at);
  const score = (post: DncPost) => (post.stats.ig_saved ?? 0) * 3 + (post.stats.ig_shares ?? 0) * 3 + (post.stats.ig_reach ?? 0) / 100;
  const byPillar = pillars.slice(1).map(([id, label]) => {
    const rows = posted.filter(post => post.pillar === id);
    const reach = rows.reduce((sum, post) => sum + (post.stats.ig_reach ?? 0), 0);
    return { id, label, count: rows.length, reach: rows.length ? Math.round(reach / rows.length) : null };
  });
  return <div className="page-stack">
    <section className="panel live-controls" aria-labelledby="dnc-stats-heading">
      <div className="panel-head"><div><h2 id="dnc-stats-heading">Debug and Chill accounts</h2>
        <p>Refreshed every 3 hours{data.accounts.synced_at ? ', last at ' + time(data.accounts.synced_at) + ' IST' : ''}.</p></div></div>
      <div className="live-metrics">
        <div><small>Facebook followers</small><strong>{num(data.accounts.facebook_followers)}</strong></div>
        <div><small>Instagram followers</small><strong>{num(data.accounts.instagram_followers)}</strong></div>
        <div><small>Instagram posts</small><strong>{num(data.accounts.instagram_posts)}</strong></div>
      </div>
      {data.accounts.errors.length > 0 && <p className="analytics-info">Could not read: {data.accounts.errors.join(' · ')}</p>}
    </section>
    <section className="panel" aria-labelledby="dnc-pillars-heading">
      <div className="panel-head"><div><h2 id="dnc-pillars-heading">Average Instagram reach by pillar</h2>
        <p>After 3 to 4 weeks this decides how the weekly mix changes.</p></div></div>
      <div className="live-metrics">
        {byPillar.map(row => <div key={row.id}><small>{row.label} ({row.count})</small><strong>{num(row.reach)}</strong></div>)}
      </div>
    </section>
    <section className="panel" aria-labelledby="dnc-top-heading">
      <div className="panel-head"><div><h2 id="dnc-top-heading">Posts, best first</h2><p>Ranked by saves and shares, then reach.</p></div></div>
      {posted.length === 0 ? <p className="empty">Nothing posted yet.</p>
        : <div className="table-scroll"><table>
          <thead><tr><th>Post</th><th>Type</th><th>Reach</th><th>Saves</th><th>Shares</th><th>Likes</th><th>FB reactions</th></tr></thead>
          <tbody>{[...posted].sort((a, b) => score(b) - score(a)).slice(0, 30).map(post => <tr key={post.id}>
            <td>{post.headline}<br /><small>{time(post.posted_at)} IST</small></td>
            <td>{post.pillar_label} · {post.format}</td>
            <td>{num(post.stats.ig_reach)}</td><td>{num(post.stats.ig_saved)}</td><td>{num(post.stats.ig_shares)}</td>
            <td>{num(post.stats.ig_likes)}</td><td>{num(post.stats.fb_reactions)}</td>
          </tr>)}</tbody>
        </table></div>}
    </section>
  </div>;
}

const intervals = [2, 3, 4, 6, 8, 12, 24];
const pillarName: Record<string, string> = { repo: 'Repo', news: 'News', dyk: 'Did you know', tip: 'Dev tip', meme: 'Meme' };

/** Posting rhythm: how often images and reels go out, Stories, approvals, and the next posts. */
export function DncControls({ data, busy, send, recent, time }: { data: DncData; busy: boolean; send?: Send; recent?: CommandEvent; time: Time }) {
  const s = data.schedule;
  const [until, setUntil] = useState(s.approve_until ?? '');
  const save = (settings: Record<string, string | number | boolean>) => send?.({ action: 'dnc_settings', channel: 'histold', settings });
  const ramping = s.ramp_until && new Date(s.ramp_until + 'T23:59:59Z').getTime() >= Date.now();
  const every = (key: 'image_every_hours' | 'reel_every_hours', label: string, paused: boolean, pauseKey: 'images_paused' | 'reels_paused') =>
    <div className="dnc-control">
      <label className="dnc-pick">{label} every <select value={s[key] ?? ''} disabled={busy || !send}
        onChange={event => save({ [key]: Number(event.target.value) })}>
        {intervals.map(hours => <option key={hours} value={hours}>{hours} hours</option>)}</select></label>
      <button className="action" disabled={busy || !send} onClick={() => save({ [pauseKey]: !paused })}>
        {paused ? <><Play size={14}/>Resume</> : <><Pause size={14}/>Pause</>}</button>
      {paused && <span className="status neutral">Paused</span>}
    </div>;
  return <div className="page-stack">
    <section className="panel live-controls" aria-labelledby="dnc-controls-heading">
      <div className="panel-head"><div><h2 id="dnc-controls-heading">Posting rhythm</h2>
        <p>Images and carousels run on one clock, reels on another. They never post in the same hour: a reel that lands on an image hour moves one hour later.</p></div></div>
      {ramping && !s.owner_set.includes('image_every_hours') && <p className="analytics-info">Gentle start until {s.ramp_until}: half rate while the pages rebuild trust, then every 3 and 4 hours. Changing an interval here ends the ramp for that stream.</p>}
      {every('image_every_hours', 'Images and carousels', s.images_paused, 'images_paused')}
      {every('reel_every_hours', 'Reels', s.reels_paused, 'reels_paused')}
      <div className="dnc-control">
        <span>Reels also go to Instagram and Facebook Stories</span>
        <button className="action" disabled={busy || !send} onClick={() => save({ stories: !s.stories })}>{s.stories ? 'Turn off' : 'Turn on'}</button>
        <span className={'status ' + (s.stories ? 'good' : 'neutral')}>{s.stories ? 'On' : 'Off'}</span>
      </div>
      <div className="dnc-control">
        <span>AI pictures (Gemini, then Codex) on covers and memes</span>
        <button className="action" disabled={busy || !send} onClick={() => save({ art: s.art === false })}>{s.art === false ? 'Turn on' : 'Turn off'}</button>
        <span className={'status ' + (s.art === false ? 'neutral' : 'good')}>{s.art === false ? 'Off' : 'On'}</span>
      </div>
      {recent && <p className="analytics-info" role="status">{recent.message} · {time(recent.at)} IST</p>}
    </section>
    <section className="panel live-controls" aria-labelledby="dnc-approval-heading">
      <div className="panel-head"><div><h2 id="dnc-approval-heading">Approvals</h2>
        <p>Waiting posts reach you in Telegram with Post it and Skip, and show on the Posts page.</p></div></div>
      <div className="dnc-control">
        <label className="dnc-pick">Every post waits for my OK until <input type="date" value={until} disabled={busy || !send}
          onChange={event => setUntil(event.target.value)} /></label>
        <button className="action" disabled={busy || !send || until === (s.approve_until ?? '')} onClick={() => save({ approve_until: until })}>Save</button>
        <button className="action" disabled={busy || !send || !s.approve_until} onClick={() => { setUntil(''); save({ approve_until: '' }); }}>Stop asking</button>
      </div>
      <div className="dnc-control">
        <span>News always waits for my OK</span>
        <button className="action" disabled={busy || !send} onClick={() => save({ approve_news: !s.approve_news })}>{s.approve_news ? 'Turn off' : 'Turn on'}</button>
        <span className={'status ' + (s.approve_news ? 'good' : 'warn')}>{s.approve_news ? 'On' : 'Off'}</span>
      </div>
    </section>
    <section className="panel" aria-labelledby="dnc-next-heading">
      <div className="panel-head"><div><h2 id="dnc-next-heading">Next posts</h2>
        <p>{s.planned_at ? 'Worked out ' + time(s.planned_at) + ' IST by the laptop.' : 'Appears after the laptop runs once.'}</p></div></div>
      {s.slots.length === 0 ? <p className="empty">Nothing planned. Check that the schedule is on.</p>
        : <div className="table-scroll"><table>
          <thead><tr><th>When (IST)</th><th>Stream</th><th>Post</th></tr></thead>
          <tbody>{s.slots.map(slot => <tr key={slot.slot}>
            <td>{time(slot.slot + ':00:00Z')}</td><td>{slot.stream === 'reel' ? 'Reel' : 'Image'}</td>
            <td>{pillarName[slot.pillar] ?? slot.pillar} {slot.format}</td></tr>)}</tbody>
        </table></div>}
    </section>
  </div>;
}

const stages: [string, string][] = [['researching', 'Find the story'], ['trending', 'Read the trends'], ['joking', 'Write the meme'],
  ['checking', 'Check it'], ['drawing', 'Draw the art'], ['rendering', 'Render slides'],
  ['voicing', 'Voice the reel'], ['posting', 'Post'], ['stories', 'Stories']];
const countdown = (seconds: number) => seconds < 60 ? 'under a minute' : seconds < 3600 ? Math.round(seconds / 60) + ' min'
  : Math.floor(seconds / 3600) + ' h ' + Math.round((seconds % 3600) / 60) + ' min';

/** Live operations: what the laptop is doing for Debug and Chill right now, the next post and recent events. */
export function DncLive({ data, busy, send, recent, time }: { data: DncData; busy: boolean; send?: Send; recent?: CommandEvent; time: Time }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const id = window.setInterval(() => setNow(Date.now()), 15000); return () => window.clearInterval(id); }, []);
  const live = data.live;
  const working = live.phase !== 'idle';
  const active = stages.findIndex(([id]) => id === live.phase);
  const next = data.schedule.slots[0] ?? null;
  const nextAt = next ? Date.parse(next.slot + ':00:00Z') : null;
  const minutesIn = working && live.stage_started ? Math.floor((now - Date.parse(live.stage_started)) / 60000) : null;
  const chip = !data.schedule.enabled ? ['Paused', 'neutral'] : live.stale ? ['Stage looks stuck', 'warn'] : working ? ['Working now', 'good'] : ['On schedule', 'good'];
  return <div className="page-stack">
    <section className="panel live-timers-card" aria-labelledby="dnc-live-heading">
      <div className="panel-head"><div><h2 id="dnc-live-heading">Debug and Chill live operations</h2>
        <p>What the laptop is doing right now, and what goes out next. Times are IST.</p></div>
        <span className={'status ' + chip[1]}>{chip[0]}</span></div>
      <div className="schedule-hero">
        <div className="schedule-next">
          <small>Next post</small>
          {!data.schedule.enabled ? <strong className="schedule-time">Paused</strong>
            : next && nextAt ? <><strong className="schedule-time">{time(next.slot + ':00:00Z')}</strong>
                <span className="schedule-wait">{(pillarName[next.pillar] ?? next.pillar) + ' ' + next.format}
                  {nextAt > now ? ' · in ' + countdown((nextAt - now) / 1000) : ' · due now'}</span></>
            : <strong className="schedule-time">Not planned yet</strong>}
        </div>
        <div className="schedule-next">
          <small>Right now</small>
          <strong className="schedule-time">{live.label}</strong>
          {working && <span className="schedule-wait">{[live.pillar && (pillarName[live.pillar] ?? live.pillar), live.format, live.detail,
            minutesIn != null ? minutesIn + ' min in' : ''].filter(Boolean).join(' · ')}</span>}
        </div>
      </div>
      <ol className="live-stages" aria-label="Making and posting stages">
        {stages.map(([id, label], index) => <li key={id} aria-current={index === active ? 'step' : undefined}>{label}</li>)}
      </ol>
      {live.stale && <p className="chart-note">No heartbeat for over 25 minutes. If it stays like this, the run is stuck; the lock clears itself after an hour.</p>}
      <div className="live-metrics">
        <div><small>Ready images</small><strong>{live.ready_images}</strong></div>
        <div><small>Ready reels</small><strong>{live.ready_reels}</strong></div>
        <div><small>Waiting for your OK</small><strong>{live.waiting_approval}</strong></div>
        <div><small>Posted, last 24 h</small><strong>{live.posted_24h}</strong></div>
        <div><small>Stories, last 24 h</small><strong>{live.stories_24h}</strong></div>
        <div><small>Failed, last 24 h</small><strong>{live.failed_24h}</strong></div>
      </div>
      <div className="planning-detail">
        {live.heartbeat && <span>Last heartbeat {time(live.heartbeat)} IST</span>}
        <span>Images every {data.schedule.image_every_hours ?? '—'} h{data.schedule.images_paused ? ' (paused)' : ''} · reels every {data.schedule.reel_every_hours ?? '—'} h{data.schedule.reels_paused ? ' (paused)' : ''}</span>
      </div>
      {send && <div className="live-buttons">
        <button className="action primary" disabled={busy || working} onClick={() => send({ action: 'dnc_make', channel: 'histold', pillar: '', format: '' })}>
          <WandSparkles size={16}/>Make the next post now</button>
        <button className="action" disabled={busy} onClick={() => send({ action: 'dnc_schedule', channel: 'histold', enabled: !data.schedule.enabled })}>
          {data.schedule.enabled ? <><Pause size={16}/>Pause everything</> : <><Play size={16}/>Resume</>}</button>
      </div>}
      {recent && <p className="analytics-info" role="status">{recent.message} · {time(recent.at)} IST</p>}
    </section>
    <section className="panel" aria-labelledby="dnc-events-heading">
      <div className="panel-head"><div><h2 id="dnc-events-heading">Recent events</h2><p>From the laptop runner, newest first.</p></div></div>
      {live.events.length === 0 ? <p className="empty">No events yet. They appear once the laptop makes or posts something.</p>
        : <ol className="dnc-events">{live.events.map((item, index) => <li key={item.at + index} className={'dnc-event ' + item.kind}>
          <time dateTime={item.at}>{time(item.at)}</time><span>{item.text}</span></li>)}</ol>}
    </section>
  </div>;
}
