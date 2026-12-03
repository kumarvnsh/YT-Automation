import { useState } from 'react';
import type { Send } from './Controls';

type Time = (value: string | null) => string;
type StyleTest = { id: string; instruction: string; hypothesis?: string; started?: string; posts?: number;
  decision?: string; outcome?: string; lift?: number | null; concluded?: string; variant_posts?: number; control_posts?: number };
type MixChange = { id: string; key?: string; stream: string; from: string; to: string; gap: number; value?: unknown; apply_at?: string;
  applied?: string; outcome?: string; vetoed?: boolean };
export type GrowthView = { channel: 'histold' | 'shotsnip' | 'debugandchill'; name: string; managed_by: 'lab' | 'operator';
  metric_label: string; mix_kind: 'rotation' | 'weights' | 'hours'; groups: Record<string, string>;
  paused: boolean; owner_paused: boolean; active: StyleTest | null; measuring: StyleTest[];
  learned: { id: string; instruction: string; lift?: number | null; promoted?: string }[]; history: StyleTest[];
  mix: { image_rotation?: string[][] | null; reel_rotation?: string[][] | null; weights?: Record<string, number> | null;
    hours_utc?: number[] | null; hours_reason?: string; pending?: MixChange | null; last_change?: MixChange | null };
  log: { at: string; text: string }[] };

const pts = (value?: number | null, unit = ' pts') => value == null ? '' : (value > 0 ? '+' : '') + Math.round(value * 100) + unit;
const outcome = (test: StyleTest) => test.outcome === 'stopped by owner' ? 'Stopped by you'
  : test.decision === 'promote' ? 'Won' : test.outcome === 'inconclusive' ? 'Not enough data' : 'Dropped';
const istHour = (utc: number) => { const m = (utc * 60 + 330) % 1440; const h = Math.floor(m / 60);
  return `${(h % 12) || 12}:${String(m % 60).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };

function describe(data: GrowthView, change: MixChange) {
  const name = (id: string) => data.groups[id] ?? id;
  if (data.mix_kind === 'rotation') return <>In {change.stream}s, one <b>{name(change.from)}</b> slot becomes <b>{name(change.to)}</b></>;
  return <>More <b>{name(change.to)}</b>, less <b>{name(change.from)}</b></>;
}

function MixCard({ data, time, busy, act }: { data: GrowthView; time: Time; busy: boolean; act?: (a: string) => void }) {
  const { pending, last_change: last, weights, hours_utc } = data.mix;
  if (data.mix_kind === 'hours') return <div className="growth-card">
    <small>Posting hours (moved by the Histold growth plan toward the hours that perform best)</small>
    <p>{hours_utc?.length ? hours_utc.map(istHour).join(' · ') + ' IST' : 'Default hours from config.yaml'}</p>
    {data.mix.hours_reason && <small>{data.mix.hours_reason}</small>}
  </div>;
  const label = data.mix_kind === 'weights' ? 'Search mix' : 'Pillar mix';
  return <div className="growth-card">
    <small>{label}{weights ? ' · now ' + Object.entries(weights).map(([g, w]) => (data.groups[g] ?? g) + ' ' + w).join(' : ') : ''}</small>
    {pending ? <>
      <p>{describe(data, pending)} at {time(pending.apply_at ?? null)} IST.</p>
      <small>{data.groups[pending.to] ?? pending.to} ranks {Math.round(pending.gap * 100)} points higher on {data.metric_label}. Undone automatically if it drops 40% the week after.</small>
      {act && <div className="control-actions"><button className="action primary" disabled={busy} onClick={() => act('veto')}>Veto this change</button></div>}
    </> : last ? <p>Last change: {describe(data, last)}{last.applied ? ' on ' + time(last.applied) + ' IST' : ''}{last.outcome ? ' · ' + last.outcome : ''}.</p>
      : <p className="trace-muted">No change yet. The mix moves one step only after enough measured posts per group and a clear gap, at most once a week.</p>}
  </div>;
}

/** One channel's growth tests, with the owner's stop buttons where the lab runs them. */
export function GrowthLab({ data, time, busy, send }: { data: GrowthView; time: Time; busy: boolean; send?: Send }) {
  const lab = data.managed_by === 'lab';
  const act = lab && send ? (growth_action: string) => send({ action: 'bot_action', bot_action: 'growth', channel: data.channel, growth_action }) : undefined;
  return <section className="panel growth-lab" aria-label={'Growth lab · ' + data.name}>
    <div className="panel-head"><div><h2>Growth lab · {data.name}</h2>
      <p>{lab ? 'Bots test one style change on alternate posts and move the mix toward what earns more ' + data.metric_label
        + '. Winners are kept, losers undone. Every normal check still runs.'
        : 'Run by the Operator: one style test on alternate Shorts, judged on ' + data.metric_label + ', plus posting hours from the growth plan.'}</p></div>
      <span className={'status ' + (data.paused ? 'neutral' : 'good')}><span aria-hidden="true" />{data.paused ? 'Paused' : 'Running'}</span></div>
    <div className="growth-body">
      <div className="growth-card">
        <small>Style test collecting posts</small>
        {data.active ? <>
          <p className="growth-quote">“{data.active.instruction}”</p>
          {data.active.hypothesis && <small>Why: {data.active.hypothesis}</small>}
          <small>Started {time(data.active.started ?? null)} IST · {data.active.posts ?? 16} posts, alternating with normal ones · judged on {data.metric_label} at 2 days old</small>
          {act && <div className="control-actions"><button className="action" disabled={busy} onClick={() => act('stop_test')}>Stop this test</button></div>}
        </> : <p className="trace-muted">{data.paused ? 'Paused, so no new test starts.' : 'The next test starts soon.'}</p>}
        {data.measuring.length > 0 && <small>Waiting for results: {data.measuring.map(test => '“' + test.instruction.slice(0, 60) + '…”').join(' · ')}</small>}
      </div>
      <MixCard data={data} time={time} busy={busy} act={act} />
      <div className="growth-card">
        <small>Learned and used on every post</small>
        {data.learned.length ? <ul className="growth-list">{data.learned.map(item => <li key={item.id}>“{item.instruction}” <em>{pts(item.lift)}</em></li>)}</ul>
          : <p className="trace-muted">Nothing yet. A style is kept only when it clearly beats normal posts.</p>}
      </div>
      {data.history.length > 0 && <details className="growth-card"><summary>Finished tests ({data.history.length})</summary>
        <ul className="growth-list">{data.history.map(test => <li key={test.id}>
          <span className={'status ' + (test.decision === 'promote' ? 'good' : 'neutral')}>{outcome(test)}</span> “{test.instruction}”
          <em>{pts(test.lift)}{test.variant_posts != null ? ` · ${test.variant_posts} vs ${test.control_posts} posts` : ''}</em></li>)}</ul></details>}
      {data.log.length > 0 && <details className="growth-card"><summary>Lab log</summary>
        <ul className="office-events">{data.log.map((row, i) => <li key={i}><time>{time(row.at)}</time>{row.text}</li>)}</ul></details>}
      {act && <div className="control-actions">
        {data.owner_paused ? <button className="action primary" disabled={busy} onClick={() => act('resume')}>Resume the lab</button>
          : <button className="action" disabled={busy} onClick={() => act('pause')}>Pause the lab</button>}
        {data.paused && !data.owner_paused && <small className="trace-muted">Paused by the Operator’s PAUSE file.</small>}
      </div>}
      {!lab && <small className="trace-muted">To stop it, create the Operator’s PAUSE file (D:\histold\operator\PAUSE).</small>}
    </div>
  </section>;
}

/** All channels' labs on the Office page, one at a time. */
export function GrowthLabs({ labs, time, busy, send }: { labs: GrowthView[]; time: Time; busy: boolean; send?: Send }) {
  const [pick, setPick] = useState(labs[0]?.channel);
  const shown = labs.find(item => item.channel === pick) ?? labs[0];
  if (!shown) return null;
  return <div className="page-stack">
    <div className="filters" role="group" aria-label="Growth lab channel">
      {labs.map(item => <button key={item.channel} aria-pressed={item.channel === shown.channel} onClick={() => setPick(item.channel)}>
        <i className={'swatch ' + item.channel} />{item.name}{item.active ? ' · testing' : ''}{item.mix.pending ? ' · change planned' : ''}</button>)}
    </div>
    <GrowthLab data={shown} time={time} busy={busy} send={send} />
  </div>;
}
