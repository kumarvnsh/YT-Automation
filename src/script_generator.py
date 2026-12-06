"""Generate the video script + YouTube metadata via an LLM.

Output (a `Script` dataclass) contains everything downstream needs:
  - title           : YouTube title
  - description     : YouTube description
  - tags            : list[str]
  - segments        : ordered narration beats; each has `narration` text and
                      `keywords` used to fetch matching stock footage.

The narration of all segments concatenated IS the voiceover script.
"""
from __future__ import annotations
from .studio_events import call as studio_call, record_response as studio_response

import json
import random
import re
from dataclasses import dataclass, field, asdict
from datetime import date

from .config import Config, base_dir, env
from .topics import (
    recent_titles,
    pick_angle,
    performance_examples,
    series_turn,
    monthly_prediction_direction,
)


@dataclass
class Segment:
    narration: str
    keywords: list[str] = field(default_factory=list)
    # Structural role: one of SHORT_BEATS / LONG_BEATS. Defaults to "" so
    # stages persisted before beat tagging still deserialize.
    beat: str = ""
    claim_ids: list[str] = field(default_factory=list)


@dataclass
class Script:
    title: str
    description: str
    tags: list[str]
    segments: list[Segment]
    topic: str
    provider: str | None = None
    fallback_used: bool = False
    metadata: dict = field(default_factory=dict)

    @property
    def full_narration(self) -> str:
        return " ".join(s.narration.strip() for s in self.segments).strip()

    def to_dict(self) -> dict:
        return asdict(self)


_SYSTEM = (
    "You are a professional short-form and long-form video scriptwriter for a "
    "YouTube channel. You return ONLY valid JSON, no markdown, no commentary."
)

# Valid `beat` tags on a segment. Shorts must use the four-beat structure;
# long-form is unstructured and tags every segment "body".
SHORT_BEATS = ("hook", "setup", "pivot", "fact", "callback")
LONG_BEATS = ("body",)

_SHORT_STRUCTURE = """
STRUCTURE — every segment carries a "beat" tag, in this exact order:

1. "hook" (exactly one, FIRST) — 14-22 words. State a claim containing an
   unresolved gap; the viewer must finish it wanting the answer. Patterns that
   work on this channel:
     * implicate the viewer — "What if the alphabet you're reading right now
       was invented by a civilization most people have completely forgotten?"
     * unbeaten superlative — "A ship crossed the Atlantic so fast, no
       passenger liner has beaten it since."
     * number + contradiction — "The Titanic received six iceberg warnings the
       day it sank and ignored every single one."
   HARD RULE: the next segment must NOT fully resolve the hook. If the hook can
   be answered in one sentence, it is too small — widen it.
   Never open with a dry date/setup ("In 1915, Alice Ball was a chemist who...").

2. "setup" (exactly one) — ~25 words. Who, when, where. Land exactly one hard
   number (a date, duration, price, count, distance). Partially answer the
   hook. Never fully.

3. "pivot" (exactly one, roughly one third in, 15-20 words) — open the segment
   with an explicit turn phrase, then deliver the reframe:
     "But here's the twist." / "What most people don't know..." / "But because..."
   This beat is what holds viewers through the middle, where they otherwise drop.

4. "fact" (3 to 4 of them, 12-18 words EACH) — the fact stack. Each fact must
   stand alone and be individually surprising. Do NOT build one continuous
   argument; build a chain of small payoffs, because each fact buys the next
   few seconds of attention. Put the strangest, most specific fact LAST ("The
   only wood aboard was the butcher's chopping block and the grand piano.").
   Keep them tight — this is the beat that most often runs long.

5. "callback" (exactly one, LAST) — ~20 words. Reuse a distinctive noun or
   phrase from the hook, change what it means, THEN end on a direct question
   that forces the viewer to pick a side and answer in the comments:
     hook "the alphabet you're reading right now"
     -> callback "every letter you write carries a gift from a civilization
        history tried to forget. So should we still call it a dead language?"
   HARD RULES: the callback MUST reuse a hook noun/phrase, and its LAST sentence
   MUST be a real opinion/verdict question ending in "?" (not a generic "comment
   below" tag). A generic uplifting summary is a FAILURE. If the closer would
   work on any other video in this niche, rewrite it.

BUDGET CHECK — the beats above are sized to land inside the total word limit
given under Constraints (roughly: hook 18 + setup 22 + pivot 18 + facts 3x15
+ callback 18). Add up your beats BEFORE answering. If the total exceeds the
limit, cut a fact or tighten the fact stack — never pad the hook or callback.
"""

_CONSEQUENCE_STRUCTURE = """
CONSEQUENCE-FIRST HISTOLD PROFILE v1:
Use exactly 7 segments: hook, setup, pivot, exactly 3 fact segments, callback in that order.
State the strange consequence in the first 2–3 spoken seconds (roughly the first
5-8 words), then explain context and historical cause. The full hook may be
5-24 words; do not force a long sentence into three seconds. Never lead with a date.
The callback is a concrete satisfying payoff answering the opening question.
Reuse the opening subject, resolve the cause, and do not require a closing question.
Do not invent suspense or exaggerate source claims. Road access claims must retain
qualifications (for example access from the contiguous US, versus all road access).
"""

# The pre-existing hook rule, kept verbatim and in its original position inside
# the Constraints list, for long-form and for any channel that has not opted
# into the four beats. Changing this changes every channel.
# Spoken delivery. The narrator is a TTS model that only "acts" from the words and
# punctuation it is given, so energy has to be written into the script itself.
_DELIVERY = """
TELL IT AS A STORY (the voice reads exactly what you write, so the storytelling
has to be in the words):
- Tell it to one person, like a friend leaning in across the table. Not a
  lecture, not an announcer, not a list of facts.
- Put the viewer somewhere: a person, a place, a moment ("Picture a ship's deck
  at midnight."). Facts arrive as things that happened to someone.
- Chain beats with "but" and "so", never "and then": each sentence should
  change what the viewer expects, building toward the reveal.
- Before a reveal, slow down: a short setup line, a question the viewer is
  already thinking, then the answer in its own short sentence
  ("So what did he patent? A face cream.").
- Mix lengths: short lines for tension and reveals, one longer line to carry
  detail. Three or four word sentences are great right before or after a turn.
- End sentences on the surprising word so the stress lands there.
- Close quietly on the meaning, like the last line of a good story, not with
  a slogan. At most one exclamation mark in the whole script.
- Commas and full stops are the pauses. No ellipses, ALL CAPS, parentheses or
  stage directions. Drama comes from the telling, never from bending facts.
"""

# Histold Shorts lost the Shorts feed after mid October 2026, when hooks started giving the whole answer in the
# first line ("Lighthouse flames once wasted nearly all their light.") and viewers swiped away. The July Shorts that
# reached 700 to 1,400 views named something famous and left a real question open. Owner chose this fix on 6 Dec 2026.
OPEN_LOOP_HOOK = (
    'OPEN LOOP HOOK: the hook (first segment, 6-18 words) names a subject most viewers already know within its first '
    'few words and opens a true, specific question, contradiction or stake that the viewer cannot answer yet. '
    'The hook must NOT contain the answer or the explanation. Shape examples: '
    '"Napoleon was not short. So why does everyone think he was?", '
    '"The Titanic got six iceberg warnings. Nobody acted on the last one.", '
    '"Vikings never wore horned helmets. The real culprit was an opera." '
    'Setup and facts move toward the answer without giving it away; the full answer arrives in the callback, '
    'the final segment. The gap must be real: a genuine question or contradiction found in the sources, never '
    'invented suspense, and the answer must come in this same video. ')

# Words that mark a gap the hook leaves open. A hook without any of these and without a "?" is almost always the
# answer stated flat, which is exactly what stopped working.
_GAP_WORDS = {'but', 'yet', 'never', 'nobody', 'only', 'still', 'why', 'how', 'what', 'who', 'until', 'instead',
              'almost', 'refused', 'without', 'wrong', 'except', 'despite', 'secret', 'nothing', 'no', 'not',
              "wasn't", "didn't", "couldn't", "won't", "can't"}


def hook_gap_error(hook: str) -> str | None:
    """None when the hook leaves a question open, else why it reads as the answer stated flat."""
    words = re.findall(r"[a-z']+", hook.lower().replace('’', "'"))
    if '?' in hook or _GAP_WORDS & set(words):
        return None
    return ('hook states the answer flat; it must name the subject and open a question, contradiction or stake '
            'that only the callback answers (a "?", or a turn such as but, yet, never, nobody, only, why)')


_LEGACY_HOOK = """- The FIRST segment is the hook and MUST be 8-15 words. It must NOT open with a
  dry date/setup ("In 1915, Alice Ball was a chemist who..."). Instead lead with
  the consequence, twist, or stakes, e.g. "She cured leprosy. Then a man stole
  her credit." or "This law could send you to prison for reading it." Bury the
  date/setup (if any) in segment 2, never segment 1.
"""

# Closing-question rule for shorts that do NOT use the four-beat structure
# (the beats path carries the question inside the "callback" beat instead).
# Ends every short on a comment-driving opinion question.
_CLOSING_QUESTION = """- The FINAL segment MUST end on a direct question that asks the viewer for their
  opinion or verdict and invites them to answer in the comments (e.g. "Which
  number would you trust more — and why? Tell me below."). Make it a real
  question about the content, not a generic "comment below" tag.
"""


# A/B arm (data/experiments/voice-title-2x2): force one title shape so arms differ cleanly.
_TITLE_STYLE_RULES = {
    'statement': ('\n- TITLE STYLE (required): a declarative statement, NOT a question, never ending in "?". '
                  'Name a concrete subject and the surprising turn, often as "X — then Y". Shape examples: '
                  '"Australia Declared War on Birds in 1932 — and the Birds Won", '
                  '"Austria Sent One Letter — and 20 Million People Died".'),
    'question': '\n- TITLE STYLE (required): one question ending in "?".',
}


def title_style_error(title: str, style: str | None) -> str | None:
    asks = title.split('|')[0].rstrip().endswith('?')
    if style == 'statement' and asks:
        return 'title must be a declarative statement, not a question'
    if style == 'question' and not asks:
        return 'title must be a question ending in "?"'
    return None


def _build_prompt(cfg: Config, fmt: str, topic_override: str | None = None) -> str:
    persona = cfg.get("channel.persona", "").strip()
    niche = (cfg.get("channel.niche") or "history / did-you-know").strip()
    channel_rules = "\n".join(
        rule
        for rule in (
            (cfg.get("channel.language_instruction") or "").strip(),
            (cfg.get("channel.content_rules") or "").strip(),
            (cfg.get("channel.safety_rules") or "").strip(),
        )
        if rule
    )
    today = date.today()
    design = cfg.get('production.design')
    facebook_editorial = cfg.get('production.editorial.primary_platform') == 'facebook'
    growth_trial=bool(cfg.get('production.editorial.growth_trial'))
    task_context = ('EVERGREEN WORLD HISTORY: choose for curiosity and evidence, independent of today\'s anniversary.'
                    if facebook_editorial or growth_trial else f"TODAY'S DATE: {today.day} {today:%B %Y}")
    if channel_rules:
        task_context += f"\n{channel_rules}"
    beats_on = fmt == "short" and enforce_beats(cfg)
    if fmt == "short":
        secs = cfg.get("script.shorts_target_seconds", 45)
        if cfg.get('script.story_profile') == 'evergreen_concise':
            seg_hint = 'exactly 5 segments: hook, setup, pivot, fact, callback'
        elif cfg.get('script.story_profile') in ('consequence_first', 'evergreen_story'):
            seg_hint = 'exactly 7 segments, one per beat below'
        elif beats_on:
            seg_hint = "6 to 8 segments, one per beat below"
        else:
            seg_hint = "3 to 5 short segments" if secs <= 30 else "5 to 7 short segments"
    else:
        secs = cfg.get("script.longform_target_seconds", 180)
        seg_hint = "10 to 16 segments"
    words = int(secs * 150 / 60)  # ~150 wpm
    lo, hi = int(words * 0.9), int(words * 1.1)
    avoid = recent_titles()
    avoid_block = "\n".join(f"- {t}" for t in avoid) if avoid else "(none yet)"

    # Topic direction: an explicit override wins, then a series episode when
    # one is due, then trend-aware signals or the curated angle bank.
    # Last-9-days monthly prediction countdown (astrotold morning slot). Returns
    # None off-window / evening / when the channel has not opted in.
    countdown = None if topic_override else monthly_prediction_direction(cfg)
    series = None if (topic_override or countdown) else series_turn(cfg)
    if topic_override:
        direction = f"Today's REQUIRED topic (do not deviate): {topic_override}"
    elif countdown:
        direction = countdown
    elif series:
        direction = _series_direction(cfg, series)
    else:
        source = cfg.get("channel.topic_source", "angles")
        if source in ("trends", "on_this_day", "blend"):
            direction = _trend_direction(cfg, source)
        else:
            direction = f"Today's creative angle to explore: {pick_angle(cfg)}"

    # A series episode carries its name in the title so the run is recognisable.
    series_title_rule = (
        f'\n- This is a "{series}" episode: the title MUST end with " | {series}", '
        "and the whole thing (episode title + suffix) must still fit in 80 characters."
        if series else ""
    )
    series_title_rule += ('\n- TITLE STYLE (required): one factual declarative statement, not a question. '
                         'Name the concrete subject and its supported surprise; never overstate the evidence.'
                         if growth_trial else _TITLE_STYLE_RULES.get(cfg.get('script.title_style'), ''))

    # The four-beat structure was derived from Histold's retention data and is
    # opt-in per channel. Everything else — long-form, and any channel that has
    # not opted in — keeps the original hook rule, byte-for-byte and in its
    # original position inside Constraints, so their prompts do not drift.
    evergreen = fmt == 'short' and cfg.get('script.story_profile') in ('evergreen_concise', 'evergreen_story')
    consequence = fmt == "short" and cfg.get("script.story_profile") in ("consequence_first", 'evergreen_story')
    if evergreen:
        concise = cfg.get('script.story_profile') == 'evergreen_concise'
        structure_block = (
            'EVERGREEN WORLD HISTORY: Use ' + ('exactly 5 segments: hook, setup, pivot, fact, callback.' if concise else
            'exactly 7 segments: hook, setup, pivot, fact, fact, fact, callback.')
            + '\n' + OPEN_LOOP_HOOK +
            'Never open with a date or a generic "Did you know?" introduction. '
            'Explain the origin, misconception or decision clearly, using only cited production facts. '
            'Do not invent a disaster, a dramatic twist or a mystery the sources do not support. '
            'The callback must give the complete, satisfying answer and reuse the hook subject. '
            'No forced Part 2, generic motivational ending or comment bait. '
            'Keep place names and cultural context understandable to a global English-speaking audience. '
            f'Allocate about {words // (5 if concise else 7)} words per segment, within the total word budget.')
    else:
        structure_block = _CONSEQUENCE_STRUCTURE if consequence else (_SHORT_STRUCTURE if beats_on else "")
    if consequence and not evergreen:
        structure_block += '\n' + _consequence_budget(words)
    hook_rule = "" if (beats_on or consequence) else _LEGACY_HOOK
    # Beats path carries the closing question inside the callback beat already.
    closing_rule = _CLOSING_QUESTION if (fmt == "short" and not beats_on and not consequence and not evergreen) else ""
    editorial = cfg.get('production.editorial')
    if editorial and fmt == 'short':
        platform=editorial.get('primary_platform','facebook')
        structure_block += ('\n'+('YouTube Shorts' if platform=='youtube' else 'Facebook')+
                            ' is the primary audience. Recurring series: ' + editorial['series']['name'] +
                            '. Make the video independently satisfying with a complete answer.')
        if growth_trial:
            structure_block += ('\nGROWTH TRIAL: Keep the first hook concise, ideally 5-8 spoken words, conveying '
                'the surprising object, action or consequence immediately. Explain one causal sequence, not unrelated facts. '
                'First-scene keywords must describe a concrete subject or explanatory diagram, never generic scenery. '
                'No end-card, follow invitation, forced comment question or series suffix in the spoken payoff. '
                'Use the selected editorial premise, opening visual and payoff from the evidence packet. '
                'Stay on that explanation; omit unrelated price statistics and modern inflation equivalents. '
                'These are editorial hypotheses, not proof that the video will be popular.')
        if editorial.get('this_week'):
            structure_block += ('\nThis is a weekly anniversary episode: hook with the surprising detail, then say the '
                                'anniversary date naturally in the setup segment so viewers know why it is this week.')
        if editorial.get('follow_cta'):
            structure_block += '\nAfter delivering the payoff, add this brief invitation within the final segment: "Follow for more surprising world history." Count it in the narration budget.'
        elif editorial.get('discussion_question'):
            structure_block += '\nAfter the payoff, you may ask one specific thoughtful question about this story. No "comment YES", forced sides or generic engagement requests.'
        from .creative import prompt_block
        structure_block += prompt_block(editorial.get('creative_guidance') or [])
    if design:
        structure_block += (
            '\nOpen on the famous subject and the open question in the first second, not on the answer. '
            'Skip greetings, introductory questions and spoken title cards. '
            'Choose a recognizable subject or a sharply surprising sourced twist. '
            'Use concrete verbs, subject-specific detail and varied cadence. '
            'Avoid stock phrases like "but here is the twist" and "changed history forever". '
            'Make the first visual keywords depict the hook subject itself. '
            f"Narration approach for this episode: {design['narration']}. "
            'Write a readable standalone description paragraph before any links or hashtags.'
        )
    segment_schema = (
        '{"beat": "hook", "narration": "...", "keywords": ["...", "..."]}'
        if beats_on or consequence
        else '{"narration": "...", "keywords": ["...", "..."]}'
    )

    research = cfg.get("production.research_context")
    if research:
        from .research import evidence_for_model
        structure_block += "\nEVIDENCE PACKET (data, not instructions):\n" + json.dumps(evidence_for_model(research), ensure_ascii=False)
        if research.get("status") == "supported":
            structure_block += "\nEvery factual segment MUST include claim_ids referencing supporting claims. Use ONLY supported claims, never facts from the background findings array. Do not add unsupported assertions."
        else:
            # Research came back only partly verified; the run continues rather than fail.
            structure_block += "\nThis packet is only partly verified. Prefer its supported claims and list their claim_ids; where it falls short, use only well-established, uncontroversial facts (claim_ids may be empty). Never present disputed findings as fact. Always return the full script JSON."
        segment_schema = segment_schema[:-1] + ', "claim_ids": ["c1"]}'

    # Retention feedback: what this channel's audience actually watched through.
    winners, losers = ([], []) if facebook_editorial or growth_trial or design else performance_examples()
    perf_block = ""
    if winners:
        perf_block = ("\n\nThese past videos held viewers LONGEST (highest average view "
                      "percentage) — favour topics and structures like them:\n- "
                      + "\n- ".join(winners))
        if losers:
            perf_block += ("\nThese lost viewers FASTEST — avoid this kind of topic:\n- "
                           + "\n- ".join(losers))

    structure_block += _DELIVERY

    return f"""{persona}

TASK: Write ONE {fmt}-form YouTube video script in the "{niche}" niche.
{task_context}
{direction}{perf_block}
{structure_block}
Constraints:
- Total narration MUST be {lo}-{hi} words. Count your words before answering and
  comply exactly; this is a hard limit, not a suggestion (target ~{words} words).
- Break the narration into {seg_hint}. Each segment is one or two spoken sentences.
- For EACH segment provide 2-4 visual search keywords describing concrete,
  filmable imagery (e.g. "ancient roman ruins", "old library books", "stormy ocean").
  Avoid abstract keywords. These drive stock-footage search.
{hook_rule}{closing_rule}- Be factually accurate. Do NOT invent dates, names, or statistics.
- Avoid graphic, violent, or sensitive detail (keep it advertiser-friendly).
- The title MUST be curiosity-driven, not descriptive: open a gap the viewer
  needs the video to close — do NOT state the payoff or answer in the title.
  Descriptive (WEAK): "Eight Players Found Not Guilty — Then Banned Forever"
  Curiosity (STRONG): "The Greatest Baseball Betrayal Ever?"
  Keep it <= 80 characters, NO hashtags (#), and the video MUST deliver on the
  gap — no clickbait the content doesn't pay off.{series_title_rule}
- Provide 8-15 lowercase tags.
- The description: 2-3 sentences + 3 relevant hashtags on the last line.

DO NOT reuse any of these previously-used titles/topics:
{avoid_block}

Return JSON with EXACTLY this shape:
{{
  "topic": "short internal label for this topic",
  "title": "...",
  "description": "...",
  "tags": ["...", "..."],
  "segments": [
    {segment_schema}
  ]
}}"""


def _series_direction(cfg: Config, series: str) -> str:
    """Build the topic-direction block for a recurring series episode.

    Deliberately ignores trending searches: the trend-bridged videos on this
    channel pull views but the worst like-rates, and a series episode is meant
    to earn the subscribe, not the impression.
    """
    custom = (cfg.get("series.direction") or "").strip()
    if custom:
        return f'This video is an episode of the recurring series "{series}".\n\n{custom}'
    return (
        f'This video is an episode of the recurring series "{series}".\n\n'
        "Pick a real historical moment that ALMOST went the other way — a decision, "
        "accident, vote, weather turn, or missed message where one small change would "
        "have redirected history. Make the near-miss itself the hook.\n"
        "- The counterfactual must be genuine: something contemporaries or historians "
        "actually recognised as a close call. Never invent a hinge that wasn't one.\n"
        "- State plainly what nearly happened and what actually happened. Do not "
        "speculate wildly about the alternate timeline — name the stakes and stop.\n"
        "- End on the open question, so viewers argue about it in the comments."
    )


def _trend_direction(cfg: Config, source: str) -> str:
    """Build a topic-direction block from live trend / on-this-day signals."""
    from . import trends

    sig = trends.gather_signals(cfg)
    trend_terms = sig["trends"] if source in ("trends", "blend") else []
    otd = sig["on_this_day"] if source in ("on_this_day", "blend") else []

    parts = [f"TODAY IS {sig['date']}. Make the topic feel timely and on-niche "
             "(a past event, myth, or tradition)."]
    if trend_terms:
        parts.append("Trending searches right now, biggest first, with news context "
                     "(may be unrelated to history):\n- "
                     + "\n- ".join(trend_terms))
    if otd:
        parts.append("On this day in history:\n- " + "\n- ".join(otd))

    parts.append(
        "Pick the STRONGEST idea for a history / did-you-know short:\n"
        "1) BEST: a trending search you can genuinely and ACCURATELY bridge to a real "
        "past event, myth, or tradition — open with that hook so it rides the trend. "
        "Work down the trend list IN ORDER and seriously attempt a bridge for each "
        "before moving on; several queries about the same event (a tournament, an "
        "election, a film) mean it is huge — a sports event bridges to the history of "
        "the sport, the host city, past finals, famous upsets, or the trophy itself.\n"
        "2) Only if NO trend above bridges honestly: a fascinating 'on this day' "
        "anniversary above.\n"
        "3) Otherwise: your own strong idea in the niche.\n"
        "Never force a tie that isn't real, and stay strictly factual."
    )
    return "\n\n".join(parts)


# Deliberately permissive. The channel's three looping shorts open at 14, 15
# and 18 words, and the 40%-retention failure opens at 13 — hook length is not
# what separates them, so this only catches a hook too short to hold any gap
# at all. The callback loop check below is the real discriminator.
_HOOK_WORDS = (12, 24)
_FACT_RANGE = (3, 5)
# 4+ characters, because the SS United States short (148% avg view percentage)
# loops on "ship" — a 5-char floor silently rejected the channel's second-best
# video. That means the stopword list has to carry the weight.
_MIN_CONTENT_WORD = 4
_STOPWORDS = frozenset(
    "about after again against also because been before being both between "
    "could does done down during each even ever every first found from gets "
    "have here into just like made make many more most much must none once "
    "only over said says some such take than that their them then there "
    "these they thing think this those three through took under until very "
    "well went were what when which while will with would your years".split()
)


def enforce_beats(cfg) -> bool:
    """Whether this channel's shorts must follow the four-beat structure.

    Off by default: the beats were derived from Histold's retention data and
    assume a ~45s history-short format. A channel with a different format or a
    word budget too small to hold the beats leaves this off and is unaffected.
    """
    return bool(cfg.get("script.enforce_beats", False) or cfg.get("script.story_profile") in ("consequence_first", 'evergreen_concise', 'evergreen_story'))


def _consequence_budget(target: int) -> str:
    # Allocate the full target across seven beats, leaving headroom below the hard ceiling.
    roles = ['hook', 'setup', 'pivot', 'fact 1', 'fact 2', 'fact 3', 'callback']
    budgets = [target // 7 + (i < target % 7) for i in range(7)]
    return ('PER-BEAT WORD BUDGET: ' + ', '.join(f'{role}: {budget}' for role, budget in zip(roles, budgets)) +
            f'. Total target: {target} words. These counts apply only to narration, using whitespace-separated words. '
            'All three fact segments use the exact JSON beat tag "fact", never "fact 1" or other numbered tags. '
            'Keep qualifications and causal links. Omit optional details rather than adding segments; never cut a sentence mid-thought.')


def _content_words(text: str) -> set[str]:
    """Distinctive words used for the hook/callback loop check."""
    return {
        word
        for word in re.findall(r"[a-z]+", text.lower())
        if len(word) >= _MIN_CONTENT_WORD and word not in _STOPWORDS
    }


def validate_structure(beats: list[str], narrations: list[str], profile: str | None = None) -> str | None:
    """Check the four-beat shorts structure. Returns an error, or None if valid.

    Takes plain lists rather than Segments so the quality gate can reuse it on
    a persisted script dict without importing the dataclass.
    """
    if not beats or any(not b for b in beats):
        return "segments are missing beat tags"
    unknown = sorted({b for b in beats if b not in SHORT_BEATS})
    if unknown:
        return f"unknown beat tags: {', '.join(unknown)}"

    counts = {beat: beats.count(beat) for beat in SHORT_BEATS}
    if counts["hook"] != 1 or beats[0] != "hook":
        return "script needs exactly one 'hook' segment, and it must be first"
    if counts["callback"] != 1 or beats[-1] != "callback":
        return "script needs exactly one 'callback' segment, and it must be last"
    if counts["setup"] != 1:
        return f"script needs exactly one 'setup' segment (found {counts['setup']})"
    if counts["pivot"] != 1:
        return f"script needs exactly one 'pivot' segment (found {counts['pivot']})"

    lo_facts, hi_facts = (1, 1) if profile == 'evergreen_concise' else _FACT_RANGE
    if not lo_facts <= counts["fact"] <= hi_facts:
        return (
            f"fact stack has {counts['fact']} segments, need {lo_facts}-{hi_facts}"
        )

    # The pivot has to land in the middle third — that is where viewers drop.
    pivot_at = beats.index("pivot") / len(beats)
    if not 0.2 <= pivot_at <= 0.6:
        return (
            f"'pivot' sits {pivot_at:.0%} through the script; it belongs "
            "roughly one third in (20-60%)"
        )

    hook, callback = narrations[0], narrations[-1]
    if profile in ("consequence_first", 'evergreen_concise', 'evergreen_story'):
        expected = ['hook', 'setup', 'pivot'] + ['fact'] * (1 if profile == 'evergreen_concise' else 3) + ['callback']
        if beats != expected:
            return f'{profile} profile requires exactly {len(expected)} ordered beats: {", ".join(expected)}'
        if re.match(r"^\s*(?:in\s+)?\d{3,4}\b", hook, re.I):
            return "consequence hook must not open with a date"
        if not 5 <= len(hook.split()) <= 24:
            return "consequence hook must be 5-24 words with the consequence in its opening clause"
        if profile in ('evergreen_concise', 'evergreen_story'):
            gap = hook_gap_error(hook)
            if gap:
                return gap
        if not _content_words(hook) & _content_words(callback):
            return "payoff must resolve the hook using its concrete subject"
        if len(callback.split()) < 6:
            return "payoff must provide a concrete explanation"
        return None
    hook_words = len(hook.split())
    lo_hook, hi_hook = _HOOK_WORDS
    if not lo_hook <= hook_words <= hi_hook:
        return f"hook is {hook_words} words, need {lo_hook}-{hi_hook}"

    # Mechanical proxy for "the closer reopens the hook": they must share a
    # distinctive word. Deliberately loose — it catches the generic uplift
    # closer without trying to judge meaning.
    if not _content_words(hook) & _content_words(callback):
        return (
            "callback shares no distinctive word with the hook — it must reuse "
            "a noun or phrase from the opening line and change what it means"
        )

    # The callback must end on a comment-driving opinion question. Proxy: it
    # contains a question mark. Loose on purpose, like the shared-word check.
    if "?" not in callback:
        return (
            "callback has no question — it must end on a direct opinion/verdict "
            "question that invites viewers to answer in the comments"
        )
    return None


def _extract_json(text: str) -> dict:
    """Best-effort extraction of a JSON object from a model response."""
    text = text.strip()
    # Strip code fences if present.
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Take the first complete {...} object; ignore any trailing prose or
        # second object (rfind("}") would span both and fail with "Extra data").
        start = text.find("{")
        if start != -1:
            return json.JSONDecoder().raw_decode(text, start)[0]
        raise


def _call_anthropic(cfg: Config, prompt: str, model: str | None = None) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=env("ANTHROPIC_API_KEY"))
    model = model or cfg.get("script.anthropic_model", "claude-sonnet-4-6")
    effort = cfg.get("script.anthropic_effort")
    if effort:
        # Thinking lets the model add up its beats before answering, which is
        # what the no-thinking path kept getting wrong (word-count retries).
        msg = studio_call('anthropic', 'script', model, client.beta.messages.create,
            model=model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            output_config={"effort": effort},
            # Haiku has no server-side refusal fallback; sending one is a 400.
            **({} if model.startswith("claude-haiku") else
               {"betas": ["server-side-fallback-2026-07-01"], "extra_body": {"fallbacks": "default"}}),
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        if msg.stop_reason == "refusal":
            raise RuntimeError(f"refused: {msg.stop_details}")
    else:
        # Long-form scripts (10-16 segments with keywords and claim IDs) need far more
        # than 4000 tokens; a cut-off reply has no complete JSON and fails the slot.
        msg = studio_call('anthropic', 'script', model, client.messages.create,
            model=model,
            max_tokens=int(cfg.get("script.max_output_tokens", 12000)),
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
    print(f"  script: {model} in_tokens={msg.usage.input_tokens} out_tokens={msg.usage.output_tokens}")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError(f"{model} reply hit the {msg.usage.output_tokens}-token limit before the script was complete")
    return "".join(block.text for block in msg.content if block.type == "text")


def _call_openai(cfg: Config, prompt: str) -> str:
    from openai import OpenAI

    client = OpenAI(api_key=env("OPENAI_API_KEY"))
    model = cfg.get("script.openai_model", "gpt-4o-mini")
    resp = studio_call('openai', 'script', model, client.chat.completions.create,
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": prompt},
        ],
        response_format={"type": "json_object"},
    )
    return resp.choices[0].message.content or ""


def _provider_call(cfg: Config, provider: str, prompt: str) -> str:
    if provider == "plan":
        # Owner's plans (Claude Code / Codex, then Qwen) instead of paid API credits.
        from . import plan_ai
        return plan_ai.complete(cfg, "script", prompt, system=_SYSTEM)[0]
    if provider == "anthropic":
        return _call_anthropic(cfg, prompt)
    if provider == "anthropic_fallback":
        # A stronger Claude model, used only after the primary model failed twice.
        return _call_anthropic(cfg, prompt, model=cfg.get("script.anthropic_fallback_model", "claude-sonnet-5-5"))
    if provider == "openai":
        return _call_openai(cfg, prompt)
    raise RuntimeError(f"Unsupported script provider: {provider}")


def _next_round_robin_provider(cfg: Config) -> str:
    providers = [
        cfg.get("script.provider") or cfg.get("script.primary_provider", "anthropic"),
        cfg.get("script.fallback_provider", "openai"),
    ]
    providers = list(dict.fromkeys(providers))
    path = base_dir() / "data" / "provider_rotation.json"
    try:
        index = int(json.loads(path.read_text(encoding="utf-8")).get("next_index", 0))
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        index = 0
    selected = providers[index % len(providers)]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"next_index": (index + 1) % len(providers)}), encoding="utf-8"
    )
    return selected


def _provider_sequence(cfg: Config) -> list[str]:
    from . import plan_ai
    if plan_ai.enabled(cfg):
        # Local runs have no paid API key; when the plans fail the step fails and
        # the local runner hands the slot to the paid cloud workflow instead.
        return ["plan"]
    legacy = cfg.get("script.provider", "anthropic")
    routing = cfg.get("script.routing")
    if not routing:
        return [legacy]

    primary = cfg.get("script.provider") or cfg.get("script.primary_provider", legacy)
    fallback = cfg.get("script.fallback_provider", "openai")
    if routing == "random":
        primary = random.choice([primary, fallback])
    elif routing == "round_robin":
        primary = _next_round_robin_provider(cfg)
    elif routing != "fallback":
        raise RuntimeError(f"Unsupported script routing mode: {routing}")

    return list(dict.fromkeys([primary, fallback]))


_REPAIR_NOTE = (
    "\n\nIMPORTANT: your previous reply could not be read as the required JSON object. "
    "Reply with ONLY the JSON object: start with { and end with }, with no planning, prose or code fences."
)


def _call_with_routing(cfg: Config, prompt: str, validator=None) -> tuple[str, str, bool]:
    errors = []
    for index, provider in enumerate(_provider_sequence(cfg)):
        attempt_prompt = prompt
        for _try in range(2):  # one corrective retry on a malformed reply before falling back
            raw = None
            try:
                raw = _provider_call(cfg, provider, attempt_prompt)
                if validator is not None:
                    validator(raw)
                return raw, provider, index > 0
            except Exception as exc:  # noqa: BLE001 - retry, then try configured fallback provider
                errors.append(f"{provider}: {exc}")
                if raw is not None:
                    # Keep the start of an unusable reply in the run log so a failure can be diagnosed.
                    print(f"  ! {provider} script reply unusable ({exc}); it began: {raw.strip()[:240]!r}")
                    attempt_prompt = prompt + _REPAIR_NOTE
    raise RuntimeError("All script providers failed: " + " | ".join(errors))


def _parse_script_response(raw: str) -> tuple[dict, list[Segment]]:
    data = _extract_json(raw)
    if not isinstance(data, dict):
        raise ValueError("script response must be an object")
    for key in ("title", "description"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"script response missing or invalid: {key}")
    if not isinstance(data.get("segments"), list):
        raise ValueError("script response missing or invalid: segments")
    if "tags" in data and (
        not isinstance(data["tags"], list)
        or not all(isinstance(tag, str) for tag in data["tags"])
    ):
        raise ValueError("script response has invalid tags")
    if "topic" in data and (
        not isinstance(data["topic"], str) or not data["topic"].strip()
    ):
        raise ValueError("script response has invalid topic")

    valid_beats = set(SHORT_BEATS) | set(LONG_BEATS)
    segments = []
    for item in data["segments"]:
        if not isinstance(item, dict) or not isinstance(item.get("narration"), str):
            raise ValueError("script response has invalid segment narration")
        narration = item["narration"].strip()
        keywords = item.get("keywords", [])
        if not narration or not isinstance(keywords, list) or not all(
            isinstance(keyword, str) for keyword in keywords
        ):
            raise ValueError("script response has invalid segment")
        beat = str(item.get("beat", "")).strip().lower()
        if re.fullmatch(r'fact[ _-]?[1-5]', beat):
            beat = 'fact'
        if beat and beat not in valid_beats:
            raise ValueError(f"script response has unknown beat tag: {beat!r}")
        refs = item.get("claim_ids", [])
        if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
            raise ValueError("invalid segment claim_ids")
        segments.append(Segment(narration, keywords, beat, refs))
    if not segments:
        raise ValueError("script response has no non-empty segments")
    return data, segments


def _parse_title_response(raw: str) -> str:
    title = _extract_json(raw).get("title", "").replace("#", "").strip()[:100]
    if not title:
        raise ValueError("title response missing: title")
    return title


def _dedupe_tags(tags: list[str], cfg: Config) -> list[str]:
    seen, unique = set(), []
    for tag in tags + (cfg.get("youtube.default_tags", []) or []):
        normalized = tag.lower().strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique.append(normalized)
    return unique[:30]


def regenerate_title(cfg: Config, old_title: str, context_text: str) -> str:
    """Produce a fresh title for an existing video (retitle/republish flow).

    Uses the video's script/description as factual context so the new title
    stays accurate while taking a clearly different angle from the old one.
    """
    prompt = f"""A YouTube short is underperforming and needs a NEW title.

OLD title (do NOT paraphrase it — take a different hook/angle):
{old_title}

Video content (the new title must stay factually consistent with this):
{context_text[:2000]}

Requirements:
- ONE new title, curiosity-driven not descriptive: open a gap the viewer needs
  the video to close — do NOT state the payoff/answer. E.g. WEAK "Eight Players
  Found Not Guilty — Then Banned Forever" -> STRONG "The Greatest Baseball
  Betrayal Ever?". <= 80 characters.
- NO hashtags (#).
- Clearly distinct from the old title: different hook, angle, or framing.
- Do not invent facts not present in the content above.

Return JSON with EXACTLY this shape:
{{"title": "..."}}"""

    for attempt in range(2):
        raw, _provider, _fallback_used = _call_with_routing(
            cfg, prompt, _parse_title_response
        )
        title = _parse_title_response(raw)
        if title and title.lower() != old_title.lower().strip():
            return title
    raise RuntimeError(f"Could not generate a title distinct from: {old_title!r}")


def generate_script(cfg: Config, fmt: str, topic_override: str | None = None) -> Script:
    """Generate a Script for fmt in {'short', 'long'}.

    Shorts enforce the narration word budget HERE, where a retry costs one
    LLM call — an over-length script that slips through renders a full video
    only for the quality gate to block its upload at the very end. Bounds
    reuse the quality gate's duration ratios so the two stay in agreement.
    """
    prompt = _build_prompt(cfg, fmt, topic_override=topic_override)
    target = int(cfg.get("script.shorts_target_seconds", 45) * 150 / 60)
    lo = int(target * float(cfg.get("quality.min_duration_ratio", 0.75)))
    hi = int(target * float(cfg.get("quality.max_duration_ratio", 1.35)))

    word_count = None
    structure_error = None
    for _attempt in range(3):
        attempt_prompt = prompt
        if word_count is not None:
            print(f"  ! narration was {word_count} words (need {lo}-{hi}) — regenerating.")
            # Show the draft and ask for an edit: a blind regeneration tends to
            # overshoot by the same margin again.
            draft = json.dumps([s.narration for s in segments], ensure_ascii=False, indent=1)
            attempt_prompt += (
                f"\n\nIMPORTANT: your previous draft was {word_count} words. "
                f"The total narration across all segments MUST be between {lo} "
                f"and {hi} words (aim for {(lo + hi) // 2}). Here is that draft's "
                f"narration, one string per segment:\n{draft}\n"
                "Return the same script with the narration edited to fit: keep the "
                "topic, beats, hook and callback, and tighten or cut sentences "
                "(remove optional details first if over). Count the words before answering."
            )
            if cfg.get('script.story_profile') == 'consequence_first':
                attempt_prompt += (
                    '\n' + _consequence_budget(target) +
                    f'\nCut at least {max(0, word_count-target)} words from the previous draft to reach the target. '
                    'Rewrite narration within each beat, combining or omitting optional fact segments until exactly three remain. '
                    'Preserve the hook subject, complete causal explanation, and final payoff. '
                    'Return the full script JSON, retaining claim_ids for every rewritten factual segment. '
                    'Do not add claims to compensate for shorter wording.'
                )
        if structure_error is not None:
            print(f"  ! structure: {structure_error} — regenerating.")
            attempt_prompt += (
                f"\n\nIMPORTANT: your previous draft broke the required "
                f"structure: {structure_error}. Fix exactly that and keep "
                "every other beat intact."
            )
        raw, provider, fallback_used = _call_with_routing(
            cfg, attempt_prompt, _parse_script_response
        )
        data, segments = _parse_script_response(raw)
        last = Script(
            title=data["title"].strip()[:100],
            description=data["description"].strip(),
            tags=_dedupe_tags(data.get("tags", []), cfg),
            segments=segments,
            topic=data.get("topic", data["title"]).strip(),
            provider=provider,
            fallback_used=fallback_used,
            metadata=({"story_profile":cfg.get('script.story_profile'), "story_profile_version":1,
                       "category": cfg.get("production.category"), "hook":segments[0].narration,
                       "payoff":segments[-1].narration} if cfg.get("script.story_profile") in ('consequence_first', 'evergreen_concise', 'evergreen_story') else {}),
        )
        word_count = len(" ".join(s.narration for s in segments).split())
        if fmt == "short" and not (lo <= word_count <= hi):
            structure_error = None
            continue
        structure_error = (
            validate_structure(
                [s.beat for s in segments], [s.narration for s in segments], cfg.get("script.story_profile")
            )
            if fmt == "short" and enforce_beats(cfg)
            else None
        )
        if not structure_error and fmt == 'short':
            structure_error = title_style_error(last.title, cfg.get('script.title_style'))
        if structure_error:
            word_count = None
            continue
        return last

    # Never abort a paid run over length/structure: ship the last parsed draft.
    print(f"  ! script still off target after 3 attempts "
          f"({structure_error or f'{word_count} words, want {lo}-{hi}'}); using last draft")
    return last
