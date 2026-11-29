import type { CommandEvent, Send } from './Controls';
import { mediaUrl } from './Media';

type Time = (value: string | null) => string;
export type PickOption = { n: number; title: string; media: string | null; funny_score: number | null;
  laughing: number | null; comments: number | null; views: number | null; punchline: string | null };
export type ShotsnipPick = { id: string; asked_at: string | null; auto_at: string | null; wait_minutes: number;
  options: PickOption[]; choice: string | null };

const views = (n: number | null) => n == null ? '?' : n >= 1e6 ? `${(n / 1e6).toFixed(1).replace(/\.0$/, '')}M`
  : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(n);

/** The clips Shotsnip was not sure are funny: the same choice as the Telegram buttons, whichever comes first wins. */
export function ShotsnipPicks({ picks, busy, send, recent, time }: { picks: ShotsnipPick[]; busy: boolean; send?: Send;
  recent?: CommandEvent; time: Time }) {
  return <section className="panel" aria-labelledby="shotsnip-picks-heading">
    <div className="panel-head"><div><h2 id="shotsnip-picks-heading">Pick a clip</h2>
      <p>Clips Shotsnip isn't sure are funny. Same choice as in Telegram; whichever you answer first counts.</p></div>
      <span className={'status ' + (picks.some(p => !p.choice) ? 'warn' : 'neutral')}>
        {picks.some(p => !p.choice) ? 'Waiting for you' : 'Nothing to pick'}</span></div>
    {picks.length === 0 && <p className="pick-empty">No clips waiting. When Shotsnip is unsure, 2 or 3 options show up here and in Telegram.</p>}
    {picks.map(pick => <div key={pick.id} className="pick-block">
      <p className="pick-note">{pick.choice
        ? (pick.choice === 'skip' ? 'You skipped these. Shotsnip keeps looking.' : `You chose ${pick.choice}. It posts in the next slot.`)
        : `Asked ${time(pick.asked_at)} IST. No answer by ${time(pick.auto_at)} IST and Shotsnip posts the funniest (score, then laughing comments, then views).`}</p>
      <div className="pick-grid">
        {pick.options.map(option => <article key={option.n} className={'pick-card' + (pick.choice === String(option.n) ? ' chosen' : '')}>
          <div className="pick-video">
            {option.media ? <video src={mediaUrl(option.media)} controls playsInline preload="metadata" />
              : <div className="fact-placeholder">Preview missing</div>}
            <span className="pick-number">{option.n}</span>
          </div>
          <div className="fact-body">
            <strong>{option.title}</strong>
            {option.punchline && <p>{option.punchline}</p>}
            <small>😂 {option.comments ? `${option.laughing ?? 0}/${option.comments} laughing` : 'comments off'} · funny {option.funny_score ?? '?'}/10 · {views(option.views)} views</small>
            {send && !pick.choice && <div className="live-buttons">
              <button className="action primary" disabled={busy}
                onClick={() => send({ action: 'shotsnip_pick', channel: 'shotsnip', id: pick.id, choice: String(option.n) })}>✅ Post {option.n}</button>
            </div>}
          </div>
        </article>)}
      </div>
      {send && !pick.choice && <div className="live-buttons">
        <button className="action" disabled={busy}
          onClick={() => send({ action: 'shotsnip_pick', channel: 'shotsnip', id: pick.id, choice: 'skip' })}>⏭ Skip all</button>
      </div>}
    </div>)}
    {recent && <p className="analytics-info" role="status">{recent.message} · {time(recent.at)} IST</p>}
  </section>;
}
