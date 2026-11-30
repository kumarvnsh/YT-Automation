import { useState } from 'react';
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
  schedule: { enabled: boolean; hours_utc: number[]; approve_until: string | null; changed_at: string | null };
  posts: DncPost[]; posted_today: number; running: boolean; next_slots: string[];
  accounts: { facebook_followers: number | null; instagram_followers: number | null; instagram_posts: number | null;
    synced_at: string | null; errors: string[] };
};

const tone: Record<string, string> = { posted: 'good', awaiting_approval: 'warn', failed: 'warn', partly_posted: 'warn',
  waiting_plans: 'warn', skipped: 'neutral', making: 'neutral', approved: 'good', posting: 'good' };
const ist = (hour: number) => { const m = (hour * 60 + 330) % 1440; const h = Math.floor(m / 60);
  return `${(h % 12) || 12}:${String(m % 60).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };
const num = (value: number | null | undefined) => value === null || value === undefined ? '—' : new Intl.NumberFormat('en-IN').format(value);
const slotTime = (slot: string | null, time: Time) => slot ? time(slot.length === 13 ? slot + ':00:00Z' : slot) + ' IST' : '';
const pillars: [string, string][] = [['', 'Planned for the next slot'], ['repo', 'Repo of the day'], ['news', 'Tech news'], ['dyk', 'Did you know'], ['tip', 'Dev tip']];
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
        <div><small>Posted today</small><strong>{data.posted_today} of {data.schedule.hours_utc.length || 2}</strong></div>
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
          : <button className="action" disabled={busy} onClick={() => setPending({ title: 'Post twice a day?',
              detail: 'Posts are made ahead on your plans and go out at the daily times.',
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
