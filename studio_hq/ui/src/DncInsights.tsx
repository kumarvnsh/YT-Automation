import { useMemo, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ArrowDown, ArrowUp, ArrowUpRight } from './icons';
import { ChartPanel, axis, compact, dayLabel, lastDays, median, percent, tooltipStyle, whole } from './Insights';
import type { DncData, DncPost } from './DebugAndChill';

type Time = (value: string | null) => string;
type Format = 'image' | 'carousel' | 'reel';

/* Same validated categorical order as the channel pages (dark surface #151d2b). */
const formatColor: Record<Format, string> = { image: '#3987e5', carousel: '#24a88a', reel: '#d9463f' };
const formatName: Record<Format, string> = { image: 'Image', carousel: 'Carousel', reel: 'Reel' };
const pillarName: Record<string, string> = { repo: 'Repo of the day', news: 'Tech news', dyk: 'Did you know', tip: 'Dev tip', meme: 'Meme' };
const brand = '#4fd8c4';
const facebookBlue = '#3987e5';
const instagramGreen = '#24a88a';

const day = (post: DncPost) => post.posted_at?.slice(0, 10) ?? null;
const reach = (post: DncPost) => post.stats.ig_reach;
const keeps = (post: DncPost) => (post.stats.ig_saved ?? 0) + (post.stats.ig_shares ?? 0);
const engaged = (post: DncPost) => post.stats.ig_reach ? ((post.stats.ig_likes ?? 0) + (post.stats.ig_comments ?? 0) + keeps(post)) / post.stats.ig_reach : null;
const sum = (rows: DncPost[], pick: (post: DncPost) => number | null) => rows.reduce((total, post) => total + (pick(post) ?? 0), 0);

function Kpis({ data, posted, recent, typical }: { data: DncData; posted: DncPost[]; recent: DncPost[]; typical: number | null }) {
  const tiles: { label: string; value: number | null; detail: string; color?: string; pct?: boolean }[] = [
    { label: 'Facebook · followers', value: data.accounts.facebook_followers, color: facebookBlue,
      detail: 'Reactions ' + compact.format(sum(posted, post => post.stats.fb_reactions)) + ' · shares ' + compact.format(sum(posted, post => post.stats.fb_shares)) },
    { label: 'Instagram · followers', value: data.accounts.instagram_followers, color: instagramGreen,
      detail: 'Posts on profile ' + (data.accounts.instagram_posts == null ? '—' : whole.format(data.accounts.instagram_posts)) },
    { label: 'Instagram · reach, 28 days', value: sum(recent, reach), detail: recent.length + ' posts measured' },
    { label: 'Typical reach per post', value: typical, detail: 'Median across every measured post' },
    { label: 'Saves and shares · 28 days', value: sum(recent, keeps), detail: 'Saves ' + compact.format(sum(recent, post => post.stats.ig_saved))
      + ' · shares ' + compact.format(sum(recent, post => post.stats.ig_shares)) },
    { label: 'Likes and comments · 28 days', value: sum(recent, post => (post.stats.ig_likes ?? 0) + (post.stats.ig_comments ?? 0)),
      detail: 'Likes ' + compact.format(sum(recent, post => post.stats.ig_likes)) + ' · comments ' + compact.format(sum(recent, post => post.stats.ig_comments)) },
    { label: 'Posts · last 28 days', value: recent.length, detail: 'Today ' + data.posted_today + ' · stories 24 h ' + data.live.stories_24h },
    { label: 'Waiting or failed', value: data.live.waiting_approval + data.live.failed_24h,
      detail: data.live.waiting_approval + ' waiting for your OK · ' + data.live.failed_24h + ' failed in 24 h' },
  ];
  return <section className="kpi-grid" aria-label="At a glance">
    {tiles.map(tile => <article className="kpi" key={tile.label}>
      <span className="kpi-label">{tile.color && <i style={{ background: tile.color }} aria-hidden="true" />}{tile.label}</span>
      <strong>{tile.value == null ? '—' : compact.format(tile.value)}</strong>
      <small>{tile.detail}</small>
    </article>)}
  </section>;
}

function ReachByDay({ posts, end }: { posts: DncPost[]; end: string }) {
  const present = (['image', 'carousel', 'reel'] as const).filter(f => posts.some(p => p.format === f));
  const data = lastDays(28, end).map(date => {
    const row: Record<string, string | number> = { day: date };
    for (const f of present) row[f] = sum(posts.filter(p => p.format === f && day(p) === date), reach);
    return row;
  });
  const first = data.findIndex(row => present.some(f => Number(row[f]) > 0));
  if (first > 0) data.splice(0, Math.min(first, data.length - 7));
  return <ResponsiveContainer width="100%" height={260}>
    <BarChart data={data} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
      <CartesianGrid vertical={false} stroke="#2d394c" strokeDasharray="3 5" />
      <XAxis dataKey="day" tick={axis} tickFormatter={d => dayLabel.format(new Date(d))} interval="preserveStartEnd" minTickGap={18} axisLine={false} tickLine={false} />
      <YAxis tick={axis} tickFormatter={value => compact.format(value)} axisLine={false} tickLine={false} width={48} />
      <Tooltip cursor={{ fill: '#ffffff0d' }} contentStyle={tooltipStyle} labelFormatter={d => dayLabel.format(new Date(String(d)))}
        formatter={(value: number, name: string) => [whole.format(value), formatName[name as Format]]} />
      <Legend formatter={name => <span style={{ color: '#c7d8f1' }}>{formatName[name as Format]}</span>} iconType="square" iconSize={10} />
      {present.map((f, index) => <Bar key={f} dataKey={f} stackId="reach" fill={formatColor[f]} stroke="#151d2b" strokeWidth={1}
        radius={index === present.length - 1 ? [4, 4, 0, 0] : 0} maxBarSize={22} />)}
    </BarChart>
  </ResponsiveContainer>;
}

function PillarMedians({ posts }: { posts: DncPost[] }) {
  const data = Object.keys(pillarName).map(id => {
    const rows = posts.filter(post => post.pillar === id && reach(post) != null);
    return { id, median: median(rows.map(post => reach(post)!)) ?? 0, count: rows.length };
  }).filter(row => row.count);
  if (!data.length) return <p className="empty">No measured posts yet.</p>;
  return <ResponsiveContainer width="100%" height={Math.max(140, data.length * 48)}>
    <BarChart data={data} layout="vertical" margin={{ top: 4, right: 44, left: 8, bottom: 0 }}>
      <CartesianGrid horizontal={false} stroke="#2d394c" strokeDasharray="3 5" />
      <XAxis type="number" tick={axis} tickFormatter={value => compact.format(value)} axisLine={false} tickLine={false} />
      <YAxis type="category" dataKey="id" tick={{ ...axis, fill: '#c7d8f1' }} tickFormatter={id => pillarName[id] ?? id} axisLine={false} tickLine={false} width={120} />
      <Tooltip cursor={{ fill: '#ffffff0d' }} contentStyle={tooltipStyle} labelFormatter={id => pillarName[String(id)] ?? String(id)}
        formatter={(value: number, _name, item) => [whole.format(value) + ' reach per post', (item.payload as { count: number }).count + ' posts measured']} />
      <Bar dataKey="median" fill={brand} radius={[0, 4, 4, 0]} maxBarSize={24}
        label={{ position: 'right', fill: '#edf2fa', fontSize: 12, formatter: (value: unknown) => compact.format(Number(value)) }} />
    </BarChart>
  </ResponsiveContainer>;
}

function FormatEngagement({ posts }: { posts: DncPost[] }) {
  const data = (['image', 'carousel', 'reel'] as const).map(f => {
    const rows = posts.filter(post => post.format === f).map(engaged).filter((v): v is number => v != null);
    return { format: f, rate: median(rows) ?? 0, count: rows.length };
  }).filter(row => row.count);
  if (!data.length) return <p className="empty">No measured posts yet.</p>;
  return <ResponsiveContainer width="100%" height={Math.max(140, data.length * 56)}>
    <BarChart data={data} layout="vertical" margin={{ top: 4, right: 44, left: 8, bottom: 0 }}>
      <CartesianGrid horizontal={false} stroke="#2d394c" strokeDasharray="3 5" />
      <XAxis type="number" tick={axis} tickFormatter={value => percent.format(value)} axisLine={false} tickLine={false} />
      <YAxis type="category" dataKey="format" tick={{ ...axis, fill: '#c7d8f1' }} tickFormatter={f => formatName[f as Format]} axisLine={false} tickLine={false} width={76} />
      <Tooltip cursor={{ fill: '#ffffff0d' }} contentStyle={tooltipStyle} labelFormatter={f => formatName[f as Format]}
        formatter={(value: number, _name, item) => [percent.format(value) + ' of reach engaged', (item.payload as { count: number }).count + ' posts measured']} />
      <Bar dataKey="rate" radius={[0, 4, 4, 0]} maxBarSize={26} label={{ position: 'right', fill: '#edf2fa', fontSize: 12, formatter: (value: unknown) => percent.format(Number(value)) }}>
        {data.map(row => <Cell key={row.format} fill={formatColor[row.format]} />)}
      </Bar>
    </BarChart>
  </ResponsiveContainer>;
}

function Rhythm({ posts, end }: { posts: DncPost[]; end: string }) {
  const data = lastDays(28, end).map(date => ({ day: date, value: posts.filter(post => day(post) === date).length }));
  return <ResponsiveContainer width="100%" height={200}>
    <BarChart data={data} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
      <CartesianGrid vertical={false} stroke="#2d394c" strokeDasharray="3 5" />
      <XAxis dataKey="day" tick={axis} tickFormatter={d => dayLabel.format(new Date(d))} interval="preserveStartEnd" minTickGap={24} axisLine={false} tickLine={false} />
      <YAxis tick={axis} allowDecimals={false} axisLine={false} tickLine={false} width={40} />
      <Tooltip cursor={{ fill: '#ffffff0d' }} contentStyle={tooltipStyle} labelFormatter={d => dayLabel.format(new Date(String(d)))}
        formatter={(value: number) => [whole.format(value), 'Posts']} />
      <Bar dataKey="value" fill={brand} radius={[4, 4, 0, 0]} maxBarSize={18} />
    </BarChart>
  </ResponsiveContainer>;
}

function PostLink({ post }: { post: DncPost }) {
  return post.facebook_url ? <a className="icon-link" href={post.facebook_url} target="_blank" rel="noreferrer" aria-label={'Open ' + (post.headline ?? 'post')}>
    <ArrowUpRight size={15}/></a> : <span />;
}

function PostList({ title, note, posts, score, time }: { title: string; note: string; posts: DncPost[]; score: (post: DncPost) => number; time: Time }) {
  return <section className="panel">
    <div className="panel-head"><div><h2>{title}</h2><p>{note}</p></div></div>
    {posts.length ? <ol className="video-list">{posts.map(post => <li key={post.id}>
      <span className="platform-dot" style={{ background: formatColor[post.format] }} aria-hidden="true" />
      <span className="video-main"><strong>{post.headline ?? post.label}</strong>
        <small>{post.pillar_label} · {formatName[post.format]} · {time(post.posted_at)} IST{engaged(post) != null ? ' · ' + percent.format(engaged(post)!) + ' engaged' : ''}</small></span>
      <span className="video-score"><b>{reach(post) == null ? '—' : compact.format(reach(post)!)}</b><small>{score(post).toFixed(1)}× typical</small></span>
      <PostLink post={post} />
    </li>)}</ol> : <p className="empty">Not enough measured posts yet.</p>}
  </section>;
}

type SortKey = 'posted_at' | 'reach' | 'saves' | 'shares' | 'likes' | 'fb';
const sortValue: Record<SortKey, (post: DncPost) => number | string | null> = {
  posted_at: post => post.posted_at, reach, saves: post => post.stats.ig_saved, shares: post => post.stats.ig_shares,
  likes: post => post.stats.ig_likes, fb: post => post.stats.fb_reactions,
};

function PostTable({ posts, time }: { posts: DncPost[]; time: Time }) {
  const [pillar, setPillar] = useState('all');
  const [sort, setSort] = useState<{ key: SortKey; down: boolean }>({ key: 'posted_at', down: true });
  const [limit, setLimit] = useState(15);
  const present = Object.keys(pillarName).filter(id => posts.some(post => post.pillar === id));
  const rows = posts.filter(post => pillar === 'all' || post.pillar === pillar).sort((a, b) => {
    const left = sortValue[sort.key](a), right = sortValue[sort.key](b);
    if (left == null) return 1;
    if (right == null) return -1;
    return (left < right ? -1 : left > right ? 1 : 0) * (sort.down ? -1 : 1);
  });
  const header = (key: SortKey, label: string) => <th scope="col" aria-sort={sort.key === key ? (sort.down ? 'descending' : 'ascending') : 'none'}>
    <button className="sort" onClick={() => setSort(current => ({ key, down: current.key === key ? !current.down : true }))}>
      {label}{sort.key === key && (sort.down ? <ArrowDown size={13}/> : <ArrowUp size={13}/>)}</button></th>;
  const n = (value: number | null) => value == null ? '—' : whole.format(value);
  return <section className="panel experiment-panel video-table">
    <div className="panel-head"><div><h2>All posts</h2><p>Instagram and Facebook totals from the latest sync. Tap a column to sort.</p></div></div>
    <div className="filters" role="group" aria-label="Pillar">
      <button aria-pressed={pillar === 'all'} onClick={() => { setPillar('all'); setLimit(15); }}>All pillars</button>
      {present.map(id => <button key={id} aria-pressed={pillar === id} onClick={() => { setPillar(id); setLimit(15); }}>{pillarName[id]}</button>)}
    </div>
    <div className="table-scroll"><table>
      <thead><tr><th scope="col">Post</th>{header('posted_at', 'Posted')}{header('reach', 'Reach')}{header('saves', 'Saves')}
        {header('shares', 'Shares')}{header('likes', 'Likes')}{header('fb', 'FB reactions')}</tr></thead>
      <tbody>{rows.slice(0, limit).map(post => <tr key={post.id}>
        <th scope="row"><span className="table-title"><span className="platform-dot" style={{ background: formatColor[post.format] }} aria-hidden="true" />
          {post.facebook_url ? <a href={post.facebook_url} target="_blank" rel="noreferrer">{post.headline ?? post.label}</a> : post.headline ?? post.label}</span>
          <small>{post.pillar_label} · {formatName[post.format]}</small></th>
        <td>{time(post.posted_at)}</td>
        <td>{n(reach(post))}</td><td>{n(post.stats.ig_saved)}</td><td>{n(post.stats.ig_shares)}</td>
        <td>{n(post.stats.ig_likes)}</td><td>{n(post.stats.fb_reactions)}</td></tr>)}</tbody>
    </table></div>
    {rows.length > limit && <div className="panel-foot"><button onClick={() => setLimit(count => count + 15)}>Show more posts</button></div>}
  </section>;
}

export function DncInsights({ data, time }: { data: DncData; time: Time }) {
  const posted = useMemo(() => data.posts.filter(post => post.posted_at), [data.posts]);
  const latest = posted.map(post => post.posted_at!).sort().at(-1);
  const end = (data.accounts.synced_at ?? latest ?? new Date().toISOString()).slice(0, 10);
  const cutoff = Date.parse(end) - 27 * 86400000;
  const recent = posted.filter(post => Date.parse(day(post)!) >= cutoff);
  const measured = posted.filter(post => reach(post) != null);
  const typical = median(measured.map(post => reach(post)!));
  // Rank against the typical post in the same format; reels and images reach very different audiences.
  const typicalFormat = Object.fromEntries((['image', 'carousel', 'reel'] as const).map(f =>
    [f, median(measured.filter(post => post.format === f).map(post => reach(post)!)) ?? 0]));
  const score = (post: DncPost) => typicalFormat[post.format] ? reach(post)! / typicalFormat[post.format] : 0;
  const ranked = measured.filter(post => typicalFormat[post.format]);
  const top = [...ranked].sort((a, b) => score(b) - score(a)).slice(0, 5);
  const learn = ranked.filter(post => Date.parse(end) - Date.parse(day(post)!) >= 3 * 86400000 && score(post) < 1).sort((a, b) => score(a) - score(b)).slice(0, 5);
  return <div className="page-stack insights">
    <p className="insights-updated">Accounts synced {time(data.accounts.synced_at)} IST · {measured.length} measured posts across Facebook and Instagram</p>
    {data.accounts.errors.length > 0 && <p className="analytics-info">Could not read: {data.accounts.errors.join(' · ')}</p>}
    <Kpis data={data} posted={posted} recent={recent} typical={typical} />
    <div className="chart-grid">
      <ChartPanel wide title="Instagram reach by post day" note="Reach of posts published each day, by format · last 28 days">
        <ReachByDay posts={posted} end={end} />
      </ChartPanel>
      <ChartPanel title="Typical reach by pillar" note="Median Instagram reach per post · decides the weekly mix after 3 to 4 weeks">
        <PillarMedians posts={posted} /></ChartPanel>
      <ChartPanel title="Engagement by format" note="Median share of reach that liked, commented, saved or shared">
        <FormatEngagement posts={posted} /></ChartPanel>
      <ChartPanel wide title="Publishing rhythm" note="Posts published per day · last 28 days">
        <Rhythm posts={posted} end={end} /></ChartPanel>
    </div>
    <div className="page-split even">
      <PostList title="Top performers" note="Furthest above the typical post in the same format" posts={top} score={score} time={time} />
      <PostList title="Posts to learn from" note="Furthest below typical, among posts at least 3 days old" posts={learn} score={score} time={time} />
    </div>
    {posted.length > 0 && <PostTable posts={posted} time={time} />}
  </div>;
}
