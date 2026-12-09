"""Which AI does which job (owner, 4 Dec 2026).

Every bot and the Operator run on two engines first:
  * local Qwen (Ollama on this PC, free), and
  * Antigravity's Gemini Neon High (the owner's Google AI Pro plan, no tools: text in, text out).
Claude and Codex are used only when BOTH of those are unavailable.

Research: Neon High does the work; Qwen alone if Neon is out; Claude, then Codex, if both are out.
Other jobs (Operations, Jarvis checks): Qwen drafts and Neon High checks; one engine alone if the other is out;
Claude, then Codex, if both are out.
A report made by Qwen alone carries UNVERIFIED, and nothing in it can trigger a repair, decision or test.
"""
from __future__ import annotations

import json
import os
import urllib.request

NEON = 'gemini-4-neon-high'
OLLAMA = os.environ.get('OLLAMA_HOST_URL', 'http://127.0.0.1:11434')
UNVERIFIED = 'VERIFICATION: unverified'


class Unavailable(RuntimeError):
    """The engine cannot answer right now (closed app, no quota, no model, empty reply)."""


def neon(prompt: str, timeout: int = 900) -> str:
    from . import antigravity_ai as ag
    try:
        if not ag.ready(NEON):
            raise Unavailable(NEON + ' has no quota left or the Antigravity app is closed')
        text = ag.text(prompt, NEON, timeout=timeout)
    except Unavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any Antigravity failure means "not available now"
        raise Unavailable(f'Antigravity {type(exc).__name__}: {str(exc)[:160]}') from exc
    if not str(text).strip():
        raise Unavailable('Antigravity returned an empty reply')
    return text


def qwen(prompt: str, predict: int = 1400, timeout: int = 420, ctx: int = 8192) -> str:
    from .ollama_policy import compact_local_prompt, writer_model
    try:
        model = writer_model(OLLAMA)
        body = json.dumps({'model': model, 'stream': False, 'think': False,
                           'messages': [{'role': 'user', 'content': compact_local_prompt(prompt)}],
                           'options': {'temperature': .2, 'num_ctx': ctx, 'num_predict': predict}}).encode()
        request = urllib.request.Request(OLLAMA + '/api/chat', data=body, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = json.loads(response.read().decode('utf-8')).get('message', {}).get('content', '')
    except Exception as exc:  # noqa: BLE001 - Ollama stopped, model missing or timed out
        raise Unavailable(f'Local Qwen {type(exc).__name__}: {str(exc)[:160]}') from exc
    if not str(text).strip():
        raise Unavailable('Local Qwen returned an empty reply')
    return text


def check_prompt(prompt: str, draft: str) -> str:
    """The checker sees the complete assignment and evidence, plus the draft."""
    return ('You check a report drafted by a small local model. Below are the original ASSIGNMENT WITH EVIDENCE and the '
            'DRAFT. Check every number, name and claim in the draft against the evidence. Remove anything the evidence '
            'does not support, correct wrong numbers, add any clearly missed finding, and keep the same sections. If the '
            'assignment asks for a structured findings or decisions block, return it corrected in exactly that format. '
            'Start with one line: VERDICT: approved, corrected or rejected. Then give the final report only.\n\n'
            '=== ASSIGNMENT WITH EVIDENCE ===\n' + prompt + '\n\n=== DRAFT ===\n' + str(draft)[:9000])


def _cloud(fallback, prompt: str, notes: list) -> str:
    """Claude, then Codex. If they fail too, the error names why Qwen and Neon High were skipped,
    so Studio HQ shows the real cause instead of only the cloud plan limits."""
    try:
        return fallback(prompt)
    except Exception as exc:  # noqa: BLE001 - re-raised with the local engines' reasons
        raise RuntimeError(f'{exc} [local: ' + '; '.join(str(n)[:160] for n in notes) + ']') from exc


def research(prompt: str, fallback) -> str:
    """Neon High; Qwen alone (held) if Neon is out; `fallback(prompt)` (Claude, then Codex) if both are out."""
    notes = []
    try:
        return neon(prompt) + '\n\nAnalyst provider: Antigravity ' + NEON
    except Unavailable as exc:
        notes.append(str(exc))
    try:
        return (qwen(prompt) + f'\n\n{UNVERIFIED} (Neon High unavailable: {notes[0][:160]}). Findings held.'
                '\n\nAnalyst provider: local Qwen (unchecked)')
    except Unavailable as exc:
        notes.append(str(exc))
    return _cloud(fallback, prompt, notes) + '\nRouting note: Qwen and Neon High both unavailable (' + '; '.join(notes)[:300] + ')'


def checked(prompt: str, fallback) -> str:
    """Qwen drafts and Neon High checks; one engine alone if the other is out (Qwen alone is held);
    `fallback(prompt)` (Claude, then Codex) only if both are out."""
    try:
        draft = qwen(prompt)
    except Unavailable as exc:
        try:
            return neon(prompt) + f'\n\nAnalyst provider: Antigravity {NEON} (local Qwen unavailable)'
        except Unavailable as other:
            return (_cloud(fallback, prompt, [exc, other])
                    + f'\nRouting note: Qwen and Neon High both unavailable ({exc}; {other})'[:400])
    try:
        return neon(check_prompt(prompt, draft)) + f'\n\nAnalyst provider: local Qwen draft, checked by Antigravity {NEON}'
    except Unavailable as exc:
        return (draft + f'\n\n{UNVERIFIED} (Neon High could not check it: {str(exc)[:160]}). Findings held.'
                '\n\nAnalyst provider: local Qwen (unchecked)')
