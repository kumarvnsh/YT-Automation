"""Telegram control channel: updates to the owner's phone, approvals and allowlisted actions.

Security model (enforced here, not trusted to anyone's message):
* Only one paired Telegram account (``owner_id``) in a private chat is obeyed; everything else
  is ignored silently. Pairing needs a one-time code printed on the laptop.
* Messages never become commands or shell text. Phone buttons carry only an approval id;
  the action and its arguments were fixed by this code when the approval was created.
* Approvals are one-time and expire. Each is recorded with who decided and the result.
* Admin actions go to the separate elevated runner (admin/runner.ps1), which re-checks
  its own allowlist from an Administrators-only folder.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import time
import uuid
from html import escape
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from src import bot_findings, bot_decisions
from src import telegram_antigravity as ag

HOME = Path(os.environ.get('HISTOLD_HOME', r'D:\histold'))
CODE = Path(__file__).resolve().parent.parent
CONFIG = HOME / 'secrets' / 'telegram.json'
CONTROL = HOME / 'control'
ADMIN = HOME / 'admin-runner'
OPERATOR = HOME / 'operator'
WORKSPACE = HOME / 'bot-workspace'
DASHBOARD = 'http://127.0.0.1:8799'
SHOTSNIP = Path(os.environ.get('SHOTSNIP_HOME', r'D:\YT-Cliping-Automation'))
APPROVAL_TTL = 3600
PICK_TTL = 12 * 3600  # a Shotsnip pick can wait overnight; the clipper gives up on it after its own wait
TEXT_LIMIT = 3900
CHANNELS = ('histold', 'shotsnip', 'debugandchill')
AG_RETRY_AFTER = 900  # seconds before Antigravity is asked again about an item it could not judge
AG_MAX_CALLS = 5      # most Antigravity requests in one sync pass, so the poll loop stays responsive

# Every action the phone can trigger. Arguments are validated against these patterns.
ACTIONS = {
    'bot_decision': {'label': 'Answer a bot question', 'args': {
        'channel': '^(histold|shotsnip|debugandchill)$', 'id': '^[a-f0-9]{32}$',
        'option': '^[a-z0-9_-]{1,32}$', 'version': r'^[0-9]{1,16}(\.[0-9]{1,16})?$'}},
    'fix_problem': {'label': 'Fix this problem now', 'args': {'channel': '^(histold|shotsnip|debugandchill)$', 'key': '^[a-z0-9-]{1,60}$'}},
    'fact_post': {'label': 'Approve or skip a fact post', 'args': {'id': '^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$', 'choice': '^(approve|skip)$'}},
    'fact_post_retry': {'label': 'Retry a fact post', 'args': {'id': '^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$'}},
    'dnc_post': {'label': 'Approve or skip a Debug and Chill post', 'args': {'id': '^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$', 'choice': '^(approve|skip)$'}},
    'dnc_retry': {'label': 'Retry a Debug and Chill post', 'args': {'id': '^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$'}},
    # Shotsnip asks the owner to choose when it is not sure a clip is funny (owner, 29 Nov).
    'shotsnip_pick': {'label': 'Choose a Shotsnip clip', 'args': {'id': '^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$',
                                                               'choice': '^([1-3]|skip)$'}},
    'dismiss_problem': {'label': 'Not a problem', 'args': {'channel': '^(histold|shotsnip|debugandchill)$', 'key': '^[a-z0-9-]{1,60}$'}},
    'ag_pause': {'label': 'Pause Antigravity autopilot', 'args': {}},
    'ag_resume': {'label': 'Resume Antigravity autopilot', 'args': {}},
    'ag_run': {'label': 'Run Antigravity triage now', 'args': {}},
    'operator_run': {'label': 'Run the Operator now', 'args': {}},
    'operator_pause': {'label': 'Pause the Operator', 'args': {}},
    'operator_resume': {'label': 'Resume the Operator', 'args': {}},
    'review': {'label': 'Run an Operations review', 'args': {'channel': '^(histold|shotsnip|debugandchill)$'}},
    'restart_dashboard': {'label': 'Restart the dashboard', 'args': {}},
    'admin': {'label': 'Run an admin action', 'args': {'name': '^(ping|stop-elevated-dashboard|stop-stale-monitors|restart-tailscale)$'}},
}
ADMIN_ACTIONS = {
    'ping': 'Test that admin access works (changes nothing)',
    'stop-elevated-dashboard': 'Unstick the dashboard and restart it',
    'stop-stale-monitors': 'Stop stuck background checks',
    'restart-tailscale': 'Reconnect phone access to the dashboard',
}
# What a successful admin action means, in plain words.
ADMIN_DONE = {
    'ping': 'Admin access is working.',
    'stop-elevated-dashboard': 'The stuck dashboard was stopped.',
    'stop-stale-monitors': 'Stuck background checks were cleared.',
    'restart-tailscale': 'Phone access was reconnected.',
}
COMMANDS = [
    ('questions', 'Bot questions waiting for your answer'),
    ('today', "Today's uploads and fact posts"),
    ('posts', 'Fact posts waiting for your OK'),
    ('stats', 'Views and top videos this week'),
    ('status', 'Is everything OK? Quick health check'),
    ('problems', 'What is broken, with a Fix button'),
    ('review', 'Ask the checker to look at a channel'),
    ('auto', 'Antigravity autopilot for all 3 channels'),
    ('operator', 'Start, pause or resume the auto-fixer'),
    ('dashboard', 'Restart the dashboard if it is stuck'),
    ('admin', 'Laptop maintenance (admin rights)'),
    ('help', 'Everything I can do'),
]
DESCRIPTION = ('Histold Control, at your service.\n\n'
               'Your private assistant for the Histold, Shotsnip and Debug and Chill channels: daily uploads, '
               'fact posts for your approval, channel stats, problems with one-tap fixes, and an Antigravity '
               'autopilot that handles bot questions and problems for you. Type any question and I will answer it.\n\n'
               'I answer only to my paired owner.')
SHORT_DESCRIPTION = 'Private control desk for Histold, Shotsnip and Debug and Chill. Ask me anything.'
# The menu under the typing box; each label stands for a command.
KEYBOARD = [['📅 Today', '📈 Stats'], ['🖼 Posts', '✅ Status'], ['⚠️ Problems', '⚙️ More']]
KEYS = {label.split(' ', 1)[1].lower(): '/' + label.split(' ', 1)[1].lower() for row in KEYBOARD for label in row}
RULE = '━━━━━━━━━━━━━━'
CONTROLS = ('/auto · Antigravity autopilot for all 3 channels\n'
            '/review · ask the checker to look at a channel\n'
            '/operator · start, pause or resume the auto-fixer\n'
            '/dashboard · restart the dashboard if it is stuck\n'
            '/admin · laptop maintenance (admin rights)')
HELP = ('🏛 <b>Histold Control</b>\n<i>At your service, sir.</i>\n' + RULE + '\n\n'
        '<b>Every day</b>\n'
        '/today · uploads and fact posts today\n'
        '/posts · fact posts waiting for your OK\n'
        '/questions · answer bot strategy questions\n'
        '/stats · views and top videos this week\n\n'
        '<b>Health</b>\n'
        '/status · is everything OK?\n'
        '/problems · what is broken, with a Fix button\n\n'
        '<b>Controls</b>\n' + CONTROLS + '\n\n'
        '<b>Ask me anything</b>\n'
        'Just type a question about Histold, Shotsnip or Debug and Chill. Antigravity reads the live data and '
        'answers here. It never changes anything on its own from a chat answer; changes come as buttons you tap.\n\n'
        '<i>The menu below the typing box has the everyday ones. Each button works once and expires after an hour.</i>')
MORE = '⚙️ <b>Controls</b>\n' + RULE + '\n' + CONTROLS + '\n/help · everything I can do'
NAMES = {'histold': 'Histold (history channel)', 'shotsnip': 'Shotsnip (funny animal and baby clips)',
         'debugandchill': 'Debug and Chill (coding shorts)'}
SHORT = {'histold': '🏛 Histold', 'shotsnip': '🐾 Shotsnip', 'debugandchill': '🧑‍💻 Debug and Chill'}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def load_config(path: Path = CONFIG) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config: dict, path: Path = CONFIG) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Rewrite in place so the owner-only file permissions set by setup_telegram.ps1 are kept.
    path.write_text(json.dumps(config, indent=2), encoding='utf-8')


@contextmanager
def ipv4_only():
    """This laptop's IPv6 route to Telegram is broken: each IPv6 attempt stalls ~21 s before
    falling back, which makes Telegram expire button presses. Telegram calls use IPv4 only."""
    import socket
    import urllib3.util.connection as connection
    original = connection.allowed_gai_family
    connection.allowed_gai_family = lambda: socket.AF_INET
    try:
        yield
    finally:
        connection.allowed_gai_family = original


class Telegram:
    def __init__(self, token: str, session=requests):
        if not re.fullmatch(r'\d{5,15}:[A-Za-z0-9_-]{30,64}', token or ''):
            raise ValueError('Telegram bot token is missing or malformed')
        self.base = 'https://api.telegram.org/bot' + token + '/'
        self.session = session

    def call(self, method: str, http_timeout: float = 75, **params):
        try:
            with ipv4_only():
                response = self.session.post(self.base + method, json=params, timeout=http_timeout)
        except requests.RequestException as exc:
            # requests exceptions include the URL, which embeds the private bot token.
            raise RuntimeError(f'Telegram {method} request failed ({type(exc).__name__})') from None
        try:
            data = response.json()
        except ValueError:
            raise RuntimeError(f'Telegram {method} failed (HTTP {response.status_code})') from None
        if not data.get('ok'):
            # Never include the URL: it contains the token.
            raise RuntimeError(f"Telegram {method} failed: {str(data.get('description'))[:200]}")
        return data['result']

    def send(self, chat_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None,
             html: bool = False, keyboard: list[list[str]] | None = None, reply_to: int | None = None):
        params = {'chat_id': chat_id, 'text': text[:TEXT_LIMIT], 'disable_web_page_preview': True}
        if reply_to:  # sits right under the album it is about
            params['reply_parameters'] = {'message_id': reply_to, 'allow_sending_without_reply': True}
        if html:
            params['parse_mode'] = 'HTML'
        if buttons:
            params['reply_markup'] = {'inline_keyboard': [[{'text': t[:60], 'callback_data': d} for t, d in row] for row in buttons]}
        elif keyboard:  # the menu under the typing box
            params['reply_markup'] = {'keyboard': [[{'text': t} for t in row] for row in keyboard],
                                      'resize_keyboard': True, 'is_persistent': True}
        return self.call('sendMessage', **params)

    def send_photo(self, chat_id: int, path: Path, caption: str, buttons: list[list[tuple[str, str]]] | None = None,
                   html: bool = False):
        data = {'chat_id': chat_id, 'caption': caption[:1000]}
        if html:
            data['parse_mode'] = 'HTML'
        if buttons:
            data['reply_markup'] = json.dumps({'inline_keyboard': [[{'text': t[:60], 'callback_data': d} for t, d in row] for row in buttons]})
        with ipv4_only(), Path(path).open('rb') as handle:
            response = self.session.post(self.base + 'sendPhoto', data=data, files={'photo': handle}, timeout=120)
        result = response.json() if response.content else {}
        if not result.get('ok'):
            raise RuntimeError(f"Telegram sendPhoto failed: {str(result.get('description'))[:200]}")
        return result['result']

    def send_video(self, chat_id: int, path: Path, caption: str, html: bool = False):
        """A small preview video (Telegram bots may upload up to 50 MB)."""
        data = {'chat_id': chat_id, 'caption': caption[:1000], 'supports_streaming': 'true'}
        if html:
            data['parse_mode'] = 'HTML'
        with ipv4_only(), Path(path).open('rb') as handle:
            response = self.session.post(self.base + 'sendVideo', data=data, files={'video': handle}, timeout=300)
        result = response.json() if response.content else {}
        if not result.get('ok'):
            raise RuntimeError(f"Telegram sendVideo failed: {str(result.get('description'))[:200]}")
        return result['result']

    def send_album(self, chat_id: int, videos: list[tuple[Path, str]], html: bool = False):
        """2 to 10 videos as one swipeable album (one bubble in the chat), each with its own caption."""
        media, files = [], {}
        for n, (path, caption) in enumerate(videos):
            item = {'type': 'video', 'media': f'attach://v{n}', 'caption': caption[:1000], 'supports_streaming': True}
            if html:
                item['parse_mode'] = 'HTML'
            media.append(item)
        with ipv4_only():
            handles = [Path(path).open('rb') for path, _ in videos]
            try:
                files = {f'v{n}': h for n, h in enumerate(handles)}
                response = self.session.post(self.base + 'sendMediaGroup', timeout=300, files=files,
                                             data={'chat_id': chat_id, 'media': json.dumps(media)})
            finally:
                for h in handles:
                    h.close()
        result = response.json() if response.content else {}
        if not result.get('ok'):
            raise RuntimeError(f"Telegram sendMediaGroup failed: {str(result.get('description'))[:200]}")
        return result['result']

    def typing(self, chat_id: int):
        """Show 'typing...' while Antigravity thinks. Callers treat it as best-effort."""
        return self.call('sendChatAction', chat_id=chat_id, action='typing')

    def edit(self, chat_id: int, message_id: int, text: str):
        return self.call('editMessageText', chat_id=chat_id, message_id=message_id, text=text[:TEXT_LIMIT],
                         reply_markup={'inline_keyboard': []})

    def clear_buttons(self, chat_id: int, message_id: int):
        """Works on text and photo messages alike (editing a photo's text needs a different call)."""
        return self.call('editMessageReplyMarkup', chat_id=chat_id, message_id=message_id, reply_markup={'inline_keyboard': []})

    def setup_profile(self):
        """The command menu, the description on the bot's start screen and its short about text."""
        self.call('setMyCommands', commands=[{'command': c, 'description': d} for c, d in COMMANDS])
        self.call('setMyDescription', description=DESCRIPTION)
        self.call('setMyShortDescription', short_description=SHORT_DESCRIPTION)

    def answer(self, callback_id: str, text: str = ''):
        return self.call('answerCallbackQuery', callback_query_id=callback_id, text=text[:180])

    def updates(self, offset: int, wait: int = 50):
        """Long poll: Telegram holds the request up to ``wait`` seconds. No inbound port is needed."""
        return self.call('getUpdates', http_timeout=wait + 15, offset=offset, timeout=wait,
                         allowed_updates=['message', 'callback_query'])


class Approvals:
    """One-time, expiring approvals. The action and args are fixed when the approval is created."""

    def __init__(self, directory: Path = CONTROL):
        self.path = Path(directory) / 'approvals.sqlite'

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, action TEXT, args TEXT, summary TEXT, '
                   'created REAL, expires REAL, status TEXT, decided REAL, result TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS question_messages(chat_id INTEGER, message_id INTEGER, '
                   'decision_id TEXT, channel TEXT, version TEXT, synced TEXT NOT NULL DEFAULT \'\', '
                   'PRIMARY KEY(chat_id,message_id))')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, action: str, args: dict, summary: str, ttl: int = APPROVAL_TTL) -> str:
        validate(action, args)
        identity = uuid.uuid4().hex[:16]
        stamp = time.time()
        with self.db() as db:
            db.execute('INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?)',
                       (identity, action, json.dumps(args), summary[:500], stamp, stamp + ttl, 'pending', None, None))
        return identity

    def decide(self, identity: str, approve: bool) -> dict:
        if not re.fullmatch(r'[a-f0-9]{16}', identity or ''):
            raise ValueError('Unknown request')
        stamp = time.time()
        with self.db() as db:
            changed = db.execute("UPDATE approvals SET status=?, decided=? WHERE id=? AND status='pending' AND expires>?",
                                 ('approved' if approve else 'rejected', stamp, identity, stamp)).rowcount
            row = db.execute('SELECT * FROM approvals WHERE id=?', (identity,)).fetchone()
        if not row:
            raise ValueError('Unknown request')
        if not changed:
            raise ValueError('This button was already used' if row['status'] != 'pending' else 'This request expired')
        return {**dict(row), 'args': json.loads(row['args'])}

    def finish(self, identity: str, status: str, result: str) -> None:
        with self.db() as db:
            db.execute('UPDATE approvals SET status=?, result=? WHERE id=?', (status, result[:2000], identity))

    def remember_question(self, chat_id: int, message: dict, offers) -> None:
        question = next((args for action, args, _ in (offers or []) if action == 'bot_decision'), None)
        if not question or not isinstance(message, dict) or type(message.get('message_id')) is not int:
            return
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO question_messages(chat_id,message_id,decision_id,channel,version) '
                       'VALUES(?,?,?,?,?)', (chat_id, message['message_id'], question['id'],
                                            question['channel'], question['version']))

    def question_messages(self, chat_id: int) -> list[dict]:
        with self.db() as db:
            return [dict(row) for row in db.execute('SELECT * FROM question_messages WHERE chat_id=?', (chat_id,))]

    def question_synced(self, chat_id: int, message_id: int, state: str) -> None:
        with self.db() as db:
            db.execute('UPDATE question_messages SET synced=? WHERE chat_id=? AND message_id=?',
                       (state, chat_id, message_id))


def validate(action: str, args: dict) -> None:
    spec = ACTIONS.get(action)
    if not spec or not isinstance(args, dict) or set(args) != set(spec['args']):
        raise ValueError('Action is not allowlisted')
    for name, pattern in spec['args'].items():
        if not re.fullmatch(pattern, str(args[name])):
            raise ValueError('Invalid argument for ' + action)


def offer(approvals: Approvals, action: str, args: dict, label: str) -> list[tuple[str, str]]:
    """A button row: approve (runs the fixed action once) and dismiss."""
    identity = approvals.create(action, args, label)
    return [(label, 'a:' + identity + ':y'), ('Dismiss', 'a:' + identity + ':n')]


def offer_rows(approvals: Approvals, offers) -> list[list[tuple[str, str]]]:
    """Button rows. Choices about one fact post (Post it / Skip) or one Shotsnip pick share a row with no
    Dismiss: Skip already says no, and a Dismiss per choice showed two identical buttons."""
    rows, choices = [], []
    for action, args, label in (offers or [])[:5]:
        if action == 'bot_decision':
            # Each strategy option is an answer, without an unrelated Dismiss beside it.
            rows.append([(label, 'a:' + approvals.create(action, args, label, ttl=72 * 3600) + ':y')])
        elif action == 'shotsnip_pick':  # Post 1 / Post 2 / Post 3 / Skip all, on one row
            choices.append((label, 'a:' + approvals.create(action, args, label, ttl=PICK_TTL) + ':y'))
        elif action == 'fact_post':
            choices.append((label, 'a:' + approvals.create(action, args, label) + ':y'))
        elif action == 'dnc_post':  # made up to a day ahead, so the buttons must last that long
            choices.append((label, 'a:' + approvals.create(action, args, label, ttl=36 * 3600) + ':y'))
        else:
            rows.append(offer(approvals, action, args, label))
    return ([choices] if choices else []) + rows


def notify(text: str, offers: list[tuple[str, dict, str]] | None = None, config_path: Path = CONFIG,
           control: Path = CONTROL, session=requests, html: bool = False) -> str:
    """Send an update to the paired owner, optionally with approval buttons. Never raises."""
    config = load_config(config_path)
    if not config.get('token') or not config.get('owner_id'):
        return 'not_configured'
    try:
        approvals = Approvals(control)
        rows = offer_rows(approvals, offers)
        chat = int(config['owner_id'])
        message = Telegram(config['token'], session).send(chat, text, rows or None, html=html)
        approvals.remember_question(chat, message, offers)
        return 'sent'
    except Exception as exc:  # an update must never break the caller
        return 'failed: ' + type(exc).__name__


def notify_once(text: str, logical_id: str, state_path: Path, offers=None, config_path: Path = CONFIG,
                control: Path = CONTROL, session=requests) -> str:
    """Send one update per logical ID. The attempt is recorded first, so a timeout never causes a duplicate."""
    path = Path(state_path)
    try:
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    except (OSError, ValueError):
        state = {}
    if logical_id in state:
        return state[logical_id]
    state[logical_id] = 'outcome_unknown'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    status = notify(text, offers, config_path, control, session)
    if status == 'not_configured':
        state.pop(logical_id)  # Nothing was attempted; send once the bot is paired.
    else:
        state[logical_id] = status
    path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    return status


def bot_questions(workspace: Path = WORKSPACE, *, pending_only: bool = True) -> list[dict]:
    """Read the same decision records as Studio HQ; this channel never keeps a second answer store."""
    database = Path(workspace) / 'tasks.sqlite'
    if not database.is_file():
        return []
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        where = "WHERE status='pending'" if pending_only else ''
        limit = 'LIMIT 100' if pending_only else ''
        rows = db.execute(f'SELECT * FROM decisions {where} ORDER BY updated DESC {limit}').fetchall()
    questions = []
    for row in rows:
        if row['channel'] not in CHANNELS:
            continue
        if pending_only and bot_decisions.autonomous(row['channel']):
            continue
        try:
            proposal = json.loads(row['payload'])
        except (TypeError, ValueError):
            continue
        questions.append({'id': row['id'], 'channel': row['channel'], 'status': row['status'],
                          'selected': row['selected'], 'version': repr(float(row['updated'])), 'proposal': proposal})
    return questions


def question_card(question: dict) -> tuple[str, list]:
    p = question['proposal']
    channel = {'histold': 'Histold', 'shotsnip': 'Shotsnip', 'debugandchill': 'Debug and Chill'}[question['channel']]
    lines = [channel + ' · A question for you', '', str(p['title'])[:140], str(p.get('summary') or '')[:400]]
    offers = []
    for number, option in enumerate(p.get('options', [])[:3], 1):
        lines += ['', str(number) + '. ' + str(option['label'])[:80], str(option.get('plan') or '')[:600]]
        offers.append(('bot_decision', {'channel': question['channel'], 'id': question['id'],
                                       'option': option['id'], 'version': question['version']}, option['label']))
    lines += ['', 'Tap an answer below. It is saved to the same question in Studio HQ. '
              'A selection records your direction and queues its follow-up brief.']
    return '\n'.join(lines), offers


def question_result(question: dict) -> str:
    proposal = question['proposal']
    selected = next((o['label'] for o in proposal.get('options', [])
                     if o['id'] == question['selected']), question['selected'] or '')
    result = 'Answer saved: ' + selected if question['status'] == 'chosen' else 'Question dismissed; no change applied.'
    return str(proposal['title'])[:200] + '\n\n' + result + '\nSaved in Studio HQ.'


def notify_photo(path: Path, caption: str, offers: list[tuple[str, dict, str]] | None = None,
                 config_path: Path = CONFIG, control: Path = CONTROL, session=requests, html: bool = False) -> str:
    """Send a picture to the paired owner, optionally with approval buttons. Never raises."""
    config = load_config(config_path)
    if not config.get('token') or not config.get('owner_id'):
        return 'not_configured'
    try:
        approvals = Approvals(control)
        rows = offer_rows(approvals, offers)
        Telegram(config['token'], session).send_photo(int(config['owner_id']), path, caption, rows or None, html=html)
        return 'sent'
    except Exception as exc:  # an update must never break the caller
        return 'failed: ' + type(exc).__name__


def notify_videos(videos: list[tuple[Path, str]], text: str, offers: list[tuple[str, dict, str]] | None = None,
                  config_path: Path = CONFIG, control: Path = CONTROL, session=requests) -> str:
    """Two chat bubbles: the preview videos as one swipeable album, each captioned, then one short message with the
    choice buttons, replying to the album. Never raises.

    'sent' only when the buttons went out; the caller treats anything else as 'the owner was not asked'."""
    config = load_config(config_path)
    if not config.get('token') or not config.get('owner_id'):
        return 'not_configured'
    try:
        telegram, chat = Telegram(config['token'], session), int(config['owner_id'])
        anchor = None
        try:
            if len(videos) >= 2:
                anchor = telegram.send_album(chat, videos, html=True)[0]['message_id']
            elif videos:
                anchor = telegram.send_video(chat, *videos[0], html=True)['message_id']
        except Exception:  # an album that will not go (too big, a file missing): one video at a time instead
            for path, caption in videos:
                try:
                    telegram.send_video(chat, path, caption, html=True)
                except Exception:
                    telegram.send(chat, caption + '\n(preview could not be sent)', html=True)
        telegram.send(chat, text, offer_rows(Approvals(control), offers) or None, html=True, reply_to=anchor)
        return 'sent'
    except Exception as exc:  # an update must never break the caller
        return 'failed: ' + type(exc).__name__


def decide_shotsnip_pick(pick_id: str, choice: str, root: Path | None = None) -> tuple[bool, str]:
    """Leave the owner's choice next to the clipper's pick request. The clipper reads it on its next cycle and
    posts that clip in its normal slot, so nothing is uploaded from here."""
    folder = Path(root or SHOTSNIP) / 'work' / 'animals' / 'picks'
    request = folder / f'{pick_id}.json'
    if not request.is_file():
        return False, 'That Shotsnip pick is gone (it expired or was already handled).'
    answer = folder / f'{pick_id}.choice.json'
    if answer.exists():
        return False, 'You already chose for this one.'
    answer.write_text(json.dumps({'choice': choice, 'at': now_utc().isoformat()}), encoding='utf-8')
    if choice == 'skip':
        return True, 'Skipped. Still looking for a funnier clip.'
    return True, f'✅ {choice} goes out in the next slot (YouTube, Facebook, Instagram).'


def decide_fact_post(post_id: str, choice: str) -> tuple[bool, str]:
    from src import fact_posts
    return True, fact_posts.decide(post_id, choice)


def run(cmd: list[str], timeout: int = 180) -> tuple[int, str]:
    """Output goes to a file, not a pipe: a program the command starts (start_dashboard.ps1 starts the
    dashboard) inherits a pipe and holds it open, and waiting for that pipe hung the bot for good
    (2026-11-22, every button dead until restarted). A file never blocks the wait."""
    import tempfile
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as exc:
            return 124, type(exc).__name__ + ': ' + str(exc)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            code, note = 124, f'\nTimeoutExpired: {exc}'
        else:
            note = ''
        out.seek(0)
        return code, (out.read().decode('utf-8', 'replace') + note).strip()


class Controller:
    """Handles Telegram updates. I/O helpers are attributes so tests can replace them."""

    def __init__(self, telegram: Telegram, config: dict, config_path: Path = CONFIG, control: Path = CONTROL,
                 admin: Path = ADMIN, operator: Path = OPERATOR, workspace: Path = WORKSPACE):
        self.telegram, self.config, self.config_path = telegram, config, config_path
        self.approvals = Approvals(control)
        self.admin, self.operator, self.workspace = Path(admin), Path(operator), Path(workspace)
        self.run = run
        self.dashboard_post = self._dashboard_post
        self.sleep = time.sleep
        self.ag_ask = None  # tests inject a fake Antigravity here; None means the real local app

    # ------------------------------------------------------------ entry point
    def handle(self, update: dict) -> None:
        if 'callback_query' in update:
            return self.on_button(update['callback_query'])
        message = update.get('message') or {}
        chat, sender = message.get('chat') or {}, message.get('from') or {}
        text = str(message.get('text') or '').strip()
        if chat.get('type') != 'private' or not text:
            return
        if not self.config.get('owner_id'):
            return self.pair(chat, sender, text)
        if sender.get('id') != int(self.config['owner_id']) or chat.get('id') != int(self.config['owner_id']):
            return  # not the owner: ignore silently
        command = text.split()[0].split('@')[0].lower()
        if not command.startswith('/'):  # a tap on the menu under the typing box
            command = KEYS.get(text.split(' ', 1)[-1].strip().lower(), command)
        handlers = {'/start': self.help, '/help': self.help, '/status': self.status, '/problems': self.problems,
                    '/questions': self.questions,
                    '/today': self.today, '/stats': self.stats, '/posts': self.posts, '/more': self.more,
                    '/review': self.review_menu, '/operator': self.operator_menu, '/dashboard': self.dashboard_menu,
                    '/admin': self.admin_menu, '/auto': self.auto_menu,
                    '/ask': lambda: self.ask_antigravity(text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else '')}
        handler = handlers.get(command)
        if handler is None:  # plain words are a question for Antigravity; unknown /commands show the help
            handler = self.help if text.startswith('/') else (lambda: self.ask_antigravity(text))
        handler()

    def pair(self, chat: dict, sender: dict, text: str) -> None:
        code, expires = self.config.get('pair_code'), self.config.get('pair_expires', 0)
        parts = text.split()
        if not code or time.time() > expires or len(parts) != 2 or parts[0].lower() != '/pair':
            return
        if not secrets.compare_digest(parts[1], str(code)):
            return
        self.config.update(owner_id=int(sender['id']))
        self.config.pop('pair_code', None)
        self.config.pop('pair_expires', None)
        save_config(self.config, self.config_path)
        self.send('🔐 <b>Connected.</b> From now on I only take orders from this Telegram account.\n\n' + HELP,
                  chat_id=chat['id'], keyboard=KEYBOARD)

    def send(self, text: str, buttons=None, chat_id: int | None = None, keyboard=None):
        """Bot replies are Telegram HTML: anything that came from data must go through escape()."""
        return self.telegram.send(chat_id or int(self.config['owner_id']), text, buttons, html=True, keyboard=keyboard)

    # ------------------------------------------------------------ commands
    def help(self):
        self.send(HELP, keyboard=KEYBOARD)

    def more(self):
        self.send(MORE)

    # ------------------------------------------------------------ Antigravity autopilot and Q&A
    def auto_menu(self):
        control = self.approvals.path.parent
        paused = ag.is_paused(control, self.operator)
        rows = [offer(self.approvals, 'ag_run', {}, '▶️ Run triage now')[:1],
                offer(self.approvals, 'ag_resume' if paused else 'ag_pause', {},
                      '✅ Resume autopilot' if paused else '⏸️ Pause autopilot')[:1]]
        self.send(ag.status_summary(control, self.operator), rows)

    def ask_antigravity(self, question_text: str):
        question_text = (question_text or '').strip()
        if not question_text:
            return self.send('Just type any question about Histold, Shotsnip, or Debug and Chill.')
        chat = int(self.config['owner_id'])
        try:  # cosmetic 'typing...'; a fake or failing Telegram must never stop the answer
            self.telegram.typing(chat)
        except Exception:
            pass
        try:
            reply, offers = ag.answer_chat(question_text[:2000], self.workspace, self.operator,
                                           self.approvals.path.parent, ask_fn=self.ag_ask)
        except Exception as exc:
            logging.getLogger(__name__).warning('Antigravity chat failed (%s)', type(exc).__name__)
            return self.send('😴 Antigravity could not answer right now. Try again in a minute.')
        valid = []
        for item in offers or []:
            try:
                action, args, label = item
                validate(action, args)
            except (TypeError, ValueError):
                continue  # an offer the allowlist does not accept is dropped silently
            valid.append((action, args, str(label)[:60]))
        buttons = offer_rows(self.approvals, valid) if valid else None
        message = self.send(escape(str(reply or '').strip() or 'I have nothing to add.'), buttons or None)
        self.approvals.remember_question(chat, message, valid)

    def _problem_card(self, channel: str, p: dict, note: str = '') -> None:
        buttons = []
        if p['fix']['state'] not in ('deployed', 'verified'):
            buttons.append(offer(self.approvals, 'fix_problem', {'channel': channel, 'key': p['key']}, '🔧 Fix it now')[:1])
        buttons.append(offer(self.approvals, 'dismiss_problem', {'channel': channel, 'key': p['key']}, '🙅 Not a problem')[:1])
        self.send(f"⚠️ <b>{SHORT[channel]} problem</b>\n{RULE}\n{escape(p.get('plain') or p['title'])}\n\n"
                  f"<b>Status</b> · {escape(p['fix']['label'])}"
                  + (f"\n\n🤖 <b>Antigravity</b> · {escape(note)}" if note else ''), buttons)

    def _ag_retry_path(self) -> Path:
        return self.approvals.path.parent / 'telegram-ag-retry.json'

    def _ag_cooling(self, key: str) -> bool:
        try:
            until = float(json.loads(self._ag_retry_path().read_text(encoding='utf-8')).get(key) or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            return False
        return until > time.time()

    def _ag_cool(self, key: str) -> None:
        """Remember (on disk: the bot builds a new Controller every poll) that this item got no usable
        verdict, so an offline or confused Antigravity is not asked again on every poll."""
        path, now = self._ag_retry_path(), time.time()
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            data = {k: v for k, v in data.items() if float(v) > now}
        except (OSError, ValueError, TypeError, AttributeError):
            data = {}
        data[key] = now + AG_RETRY_AFTER
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
        temp.write_text(json.dumps(data), encoding='utf-8')
        os.replace(temp, path)

    def sync_antigravity(self, force: bool = False) -> dict:
        """Let Antigravity answer waiting bot questions and triage open problems on all 3 channels.

        Everything it does goes through execute(), so the same allowlist and validation apply as for a button
        tap. Anything it is unsure about, or cannot judge, stays with the owner as the normal buttons."""
        counts = {'questions': 0, 'problems': 0, 'escalated': 0, 'skipped': False}
        control = self.approvals.path.parent
        # 'Run now' (force) may override Antigravity's own pause, never the Operator's PAUSE kill switch.
        if (not self.config.get('owner_id') or (self.operator / 'PAUSE').exists()
                or (not force and ag.is_paused(control, self.operator))):
            counts['skipped'] = True
            return counts
        store = ag.StateStore(control)
        calls, unavailable = 0, False  # unavailable: no usable verdict this pass, stop asking until the next poll
        for q in bot_questions(self.workspace)[:10]:
            key = 'decision:' + q['id'] + ':' + q['version']
            if store.has(key) or (not force and self._ag_cooling(key)):
                continue
            if unavailable or calls >= AG_MAX_CALLS:
                break
            calls += 1
            verdict = ag.decide_question(q, self.workspace, self.operator, ask_fn=self.ag_ask)
            if verdict.get('model') is None:
                self._ag_cool(key)
                unavailable = True
                continue
            title = escape(str(q['proposal'].get('title') or '')[:140])
            reason = str(verdict.get('reason') or '')
            if verdict.get('action') == 'choose' and verdict.get('option_id'):
                try:
                    ok, result = self.execute('bot_decision', {'channel': q['channel'], 'id': q['id'],
                                                               'option': verdict['option_id'], 'version': q['version']})
                except Exception as exc:
                    ok, result = False, type(exc).__name__
                if ok:
                    store.mark(key, 'chosen', reason, q['channel'])
                    counts['questions'] += 1
                    label = next((o['label'] for o in q['proposal'].get('options', [])
                                  if o.get('id') == verdict['option_id']), verdict['option_id'])
                    self.send(f"🤖 <b>Antigravity answered</b> · {SHORT[q['channel']]}\n{title}\n\n"
                              f"✅ {escape(str(label)[:80])}\n<i>{escape(reason[:300])}</i>")
                else:  # could not apply: the owner gets the normal card instead of a retry loop
                    store.mark(key, 'escalated', 'Could not apply: ' + result[:200], q['channel'])
                    counts['escalated'] += 1
            elif verdict.get('model') is not None:
                store.mark(key, 'escalated', reason, q['channel'])
                counts['escalated'] += 1
                self.send(f"🤖 <b>Antigravity needs you</b> · {SHORT[q['channel']]}\n{title}\n\n"
                          f"<i>{escape(reason[:300])}</i>\nThe question card follows.")
            # model is None: Antigravity is offline. Not marked, so it retries later while the card still goes out.
        for channel in CHANNELS:
            for p in bot_findings.problems(self.workspace, self.operator, channel):
                if p['fix']['state'] in ('queued', 'deployed', 'verified', 'recovery_pending', 'escalated'):
                    continue
                key = f"problem:{channel}:{p['key']}:{p.get('last_seen', '')}"
                if store.has(key) or (not force and self._ag_cooling(key)):
                    continue
                if unavailable or calls >= AG_MAX_CALLS:
                    break
                calls += 1
                verdict = ag.triage_problem(channel, p, self.workspace, self.operator, ask_fn=self.ag_ask)
                if verdict.get('model') is None:
                    self._ag_cool(key)
                    unavailable = True
                    continue
                reason = str(verdict.get('reason') or '')
                plain = escape((p.get('plain') or p['title'])[:150])
                if verdict.get('action') == 'fix':
                    try:
                        ok, result = self.execute('fix_problem', {'channel': channel, 'key': p['key']})
                    except Exception as exc:
                        ok, result = False, type(exc).__name__
                    if ok:
                        store.mark(key, 'fixed', reason, channel)
                        counts['problems'] += 1
                        self.send(f"🤖 <b>Antigravity is fixing</b> · {SHORT[channel]}\n{plain}\n\n<i>{escape(reason[:300])}</i>")
                    else:
                        store.mark(key, 'escalated', 'Could not start the fix: ' + result[:200], channel)
                        counts['escalated'] += 1
                        self._problem_card(channel, p, reason + ' (the fix could not start: ' + result[:150] + ')')
                elif verdict.get('action') == 'dismiss':
                    bot_findings.settle(self.workspace, channel, p['key'], 'Antigravity: ' + reason, 'antigravity')
                    store.mark(key, 'dismissed', reason, channel)
                    counts['problems'] += 1
                    self.send(f"🤖 <b>Antigravity dismissed</b> · {SHORT[channel]}\n{plain}\n\n<i>{escape(reason[:300])}</i>")
                elif verdict.get('model') is not None:
                    store.mark(key, 'escalated', reason, channel)
                    counts['escalated'] += 1
                    self._problem_card(channel, p, reason)
        return counts

    def questions(self):
        questions = bot_questions(self.workspace)
        if not questions:
            return self.send('No bot questions are waiting for your answer.')
        for question in questions[:10]:
            text, offers = question_card(question)
            chat = int(self.config['owner_id'])
            message = self.telegram.send(chat, text, offer_rows(self.approvals, offers))
            self.approvals.remember_question(chat, message, offers)

    def sync_questions(self):
        """Push each new/revised pending question once, also after a bot-process restart."""
        if not self.config.get('owner_id'):
            return
        self.sync_question_answers()
        for question in bot_questions(self.workspace)[:10]:
            text, offers = question_card(question)
            notify_once(text, 'decision:' + question['id'] + ':' + question['version'],
                        self.approvals.path.parent / 'telegram-questions.json', offers=offers,
                        config_path=self.config_path, control=self.approvals.path.parent,
                        session=getattr(self.telegram, 'session', requests))

    def sync_question_answers(self):
        """Edit every tracked copy, including /questions copies, after an HQ answer or revision."""
        chat = int(self.config['owner_id'])
        questions = {(q['channel'], q['id']): q for q in bot_questions(self.workspace, pending_only=False)}
        messages = self.approvals.question_messages(chat)
        for message in messages:
            question = questions.get((message['channel'], message['decision_id']))
            if not question:
                continue
            if question['status'] == 'pending' and question['version'] == message['version']:
                continue
            state = ':'.join((question['version'], question['status'], question['selected'] or ''))
            if message['synced'] == state:
                continue
            text = (question_result(question) if question['status'] != 'pending' else
                    str(question['proposal']['title'])[:200] + '\n\nThis question has changed. '
                    'Send /questions to see its current options.')
            try:
                self.telegram.edit(chat, message['message_id'], text)
            except Exception as exc:
                if 'message is not modified' not in str(exc).lower():
                    logging.getLogger(__name__).warning('Question message sync failed (%s)', type(exc).__name__)
                    continue  # Leave unacknowledged so the next poll retries this edit.
            self.approvals.question_synced(chat, message['message_id'], state)

        # Before message tracking existed, only notification IDs were stored. Telegram
        # cannot retrieve those sent message IDs; send one answer confirmation instead.
        state_path = self.approvals.path.parent / 'telegram-questions.json'
        try:
            sent = json.loads(state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            sent = {}
        tracked = {(m['channel'], m['decision_id']) for m in messages}
        for key, question in questions.items():
            if key in tracked or question['status'] == 'pending':
                continue
            if not any(k.startswith('decision:' + question['id'] + ':') for k in sent):
                continue
            notify_once(question_result(question), 'decision-resolved:' + question['id'] + ':' + question['version'],
                        state_path, config_path=self.config_path, control=self.approvals.path.parent,
                        session=getattr(self.telegram, 'session', requests))

    def today(self):
        from src import telegram_views
        self.send(telegram_views.today())

    def stats(self):
        from src import telegram_views
        self.send(telegram_views.stats())

    def posts(self):
        from src import telegram_views
        waiting = telegram_views.waiting_posts()
        if not waiting:
            return self.send('🖼 <b>Fact posts</b>\n' + RULE + '\n✅ Nothing is waiting for you, sir.')
        for entry in waiting[:3]:
            buttons = offer_rows(self.approvals, [
                ('fact_post', {'id': entry['id'], 'choice': 'approve'}, '✅ Post it'),
                ('fact_post', {'id': entry['id'], 'choice': 'skip'}, '⏭ Skip')])
            try:
                self.telegram.send_photo(int(self.config['owner_id']), Path(entry['card']),
                                         telegram_views.post_caption(entry), buttons, html=True)
            except Exception:  # card missing: the words alone still let the owner decide
                self.send(telegram_views.post_caption(entry), buttons)

    def status(self):
        lines, trouble = ['🩺 <b>Health check</b>', RULE], False
        for channel in CHANNELS:
            open_problems = bot_findings.problems(self.workspace, self.operator, channel)
            if not open_problems:
                lines.append(f'✅ <b>{SHORT[channel]}</b> · all good')
                continue
            trouble = True
            lines.append(f'⚠️ <b>{SHORT[channel]}</b> · {len(open_problems)} problem{"s" if len(open_problems) != 1 else ""}')
            lines += [f"   • {escape((p.get('plain') or p['title'])[:120])}\n     <i>{escape(p['fix']['label'])}</i>"
                      for p in open_problems[:4]]
        paused = (self.operator / 'PAUSE').exists()
        code, _ = self.run(['curl.exe', '-s', '-o', 'NUL', '-w', '%{http_code}', DASHBOARD + '/login'], timeout=15)
        lines += ['', '<b>Systems</b>',
                  '🔧 Auto-fixer · ' + ('⏸ <b>paused</b>, fixing nothing (/operator)' if paused else 'on'),
                  '🖥 Dashboard · ' + ('working' if code == 0 else '❌ not responding (/dashboard)')]
        if not (self.admin / 'runner.ps1').exists():
            lines.append('🔒 Admin helper · not set up')
        from src import telegram_views
        lines += [''] + telegram_views.plans()
        if trouble:
            lines.append('\n<i>Tap /problems to see each one with a Fix button.</i>')
        self.send('\n'.join(lines))

    def problems(self):
        found = False
        for channel in CHANNELS:
            for p in bot_findings.problems(self.workspace, self.operator, channel):
                found = True
                buttons = []
                if p['fix']['state'] not in ('deployed', 'verified'):
                    buttons.append(offer(self.approvals, 'fix_problem', {'channel': channel, 'key': p['key']}, '🔧 Fix it now')[:1])
                buttons.append(offer(self.approvals, 'dismiss_problem', {'channel': channel, 'key': p['key']}, '🙅 Not a problem')[:1])
                self.send(f"⚠️ <b>{SHORT[channel]} problem</b>\n{RULE}\n{escape(p.get('plain') or p['title'])}\n\n"
                          f"<b>Status</b> · {escape(p['fix']['label'])}"
                          + (f"\n<i>{escape(p['fix']['detail'])}</i>" if p['fix'].get('detail') else ''), buttons)
        if not found:
            self.send('✅ <b>Nothing is broken right now.</b>')

    def review_menu(self):
        self.send('🔎 <b>Channel check</b>\n' + RULE + '\nWhich channel should the checker look at now? '
                  'It takes a few minutes and reports back here.',
                  [offer(self.approvals, 'review', {'channel': c}, 'Check ' + SHORT[c])[:1] for c in CHANNELS])

    def operator_menu(self):
        paused = (self.operator / 'PAUSE').exists()
        rows = [offer(self.approvals, 'operator_run', {}, '▶️ Fix problems now')[:1],
                offer(self.approvals, 'operator_resume' if paused else 'operator_pause', {},
                      '✅ Turn auto-fixing back on' if paused else '⏸️ Pause auto-fixing')[:1]]
        self.send('🔧 <b>Auto-fixer</b>\n' + RULE + '\nIt finds broken things and repairs them by itself.\n\n'
                  'Right now it is ' + ('⏸ <b>paused</b>.' if paused else '✅ <b>on</b>.'), rows)

    def dashboard_menu(self):
        self.send('🖥 <b>Dashboard</b>\n' + RULE + '\nRestart it if the page is stuck or not loading.',
                  [offer(self.approvals, 'restart_dashboard', {}, '🔄 Restart dashboard')])

    def admin_menu(self):
        if not (self.admin / 'runner.ps1').exists():
            return self.send('🔒 The admin helper is not set up on the laptop yet.')
        self.send('🔒 <b>Laptop maintenance</b>\n' + RULE + '\nThese need admin rights. Tap one:',
                  [offer(self.approvals, 'admin', {'name': n}, d[:58])[:1] for n, d in ADMIN_ACTIONS.items()])

    # ------------------------------------------------------------ buttons
    def on_button(self, query: dict) -> None:
        sender = (query.get('from') or {}).get('id')
        message = query.get('message') or {}
        if not self.config.get('owner_id') or sender != int(self.config['owner_id']):
            return  # not the owner: no answer, no action
        match = re.fullmatch(r'a:([a-f0-9]{16}):([yn])', str(query.get('data') or ''))
        try:
            approval = self.approvals.decide(match.group(1), match.group(2) == 'y') if match else None
            note = 'Unknown button' if not match else ('OK, ignored' if match.group(2) == 'n' else 'On it, sir...')
        except ValueError as exc:
            approval, note = None, str(exc)
        # Stop the button spinner right away. This is cosmetic: a late or failed answer must
        # never stop an approved action from running.
        try:
            self.telegram.answer(query['id'], note)
        except Exception:
            pass
        if not approval:
            if match and note != 'Unknown button':
                self.send(escape(note) + '.')
            return
        if approval['action'] == 'bot_decision' and (message.get('chat') or {}).get('id') == int(self.config['owner_id']):
            self.approvals.remember_question(int(self.config['owner_id']), message,
                                            [('bot_decision', approval['args'], approval['summary'])])
        self._settle(message)
        if match.group(2) == 'n':
            return self.send('👌 Dismissed.')
        try:
            ok, result = self.execute(approval['action'], approval['args'])
        except Exception as exc:
            ok, result = False, 'Something went wrong: ' + str(exc)[:300]
        self.approvals.finish(approval['id'], 'done' if ok else 'failed', result)
        if approval['action'] == 'bot_decision':
            try:
                self.telegram.edit(message['chat']['id'], message['message_id'], result)
                return
            except Exception:
                pass
        if approval['action'] == 'shotsnip_pick' and self._answer_in_place(message, ok, result):
            return  # the pick message itself now says what happened; no extra bubble
        self.send(('✅ <b>Done.</b> ' if ok else '❌ <b>That did not work.</b> ') + escape(result))

    def _answer_in_place(self, message: dict, ok: bool, result: str) -> bool:
        """Replace a Shotsnip pick's text with the outcome, so the chat keeps one tidy bubble per pick."""
        try:
            self.telegram.edit(message['chat']['id'], message['message_id'],
                               ('🐾 Shotsnip pick · ' if ok else '🐾 Shotsnip pick · ❌ ') + result)
            return True
        except Exception:
            return False

    def _settle(self, message: dict) -> None:
        """Take the buttons off the message once one is used, so it cannot be tapped again."""
        try:
            self.telegram.clear_buttons(message['chat']['id'], message['message_id'])
        except Exception:
            pass  # cosmetic

    # ------------------------------------------------------------ actions
    def execute(self, action: str, args: dict) -> tuple[bool, str]:
        validate(action, args)
        if action == 'bot_decision':
            question = next((q for q in bot_questions(self.workspace, pending_only=False)
                             if q['id'] == args['id'] and q['channel'] == args['channel']), None)
            if not question:
                return False, 'This question is no longer available. Send /questions to see current questions.'
            if question['status'] != 'pending':
                selected = next((o['label'] for o in question['proposal'].get('options', [])
                                 if o['id'] == question['selected']), question['status'])
                return True, 'This question was already answered: ' + selected
            if question['version'] != args['version']:
                return False, 'This question changed. Send /questions to review its current options.'
            option = next((o for o in question['proposal'].get('options', []) if o['id'] == args['option']), None)
            if not option:
                return False, 'That answer is no longer available. Send /questions for current options.'
            reply = self.dashboard_post('/api/bots/action', {'action': 'choose_decision', 'channel': args['channel'],
                                       'id': args['id'], 'option': args['option'], 'version': float(args['version'])})
            return True, 'Answer saved: ' + option['label'] + '\n' + str(reply.get('message') or 'Saved in Studio HQ.')
        if action == 'fix_problem':
            item = bot_findings.approve(self.workspace, args['channel'], args['key'])
            ok, out = self.start_operator()
            return ok, f"Fixing: {(item.get('plain') or item['title'])[:150]}\n\n" + out
        if action == 'fact_post':
            return decide_fact_post(args['id'], args['choice'])
        if action == 'fact_post_retry':
            from src import fact_posts
            return True, fact_posts.retry(args['id'])
        if action == 'dnc_post':
            from src import debugandchill
            return True, debugandchill.decide(args['id'], args['choice'])
        if action == 'dnc_retry':
            from src import debugandchill
            return True, debugandchill.retry(args['id'])
        if action == 'shotsnip_pick':
            return decide_shotsnip_pick(args['id'], args['choice'])
        if action == 'dismiss_problem':
            bot_findings.settle(self.workspace, args['channel'], args['key'], 'The owner marked this as not a problem.', 'owner')
            return True, ('Removed from your problems. Repeat reports of it are ignored for '
                          + str(bot_findings.SETTLED_TTL.days) + ' days.')
        if action == 'ag_pause':
            ag.set_paused(self.approvals.path.parent, True)
            return True, 'Antigravity autopilot is paused. It will not answer questions or fix problems until you resume it.'
        if action == 'ag_resume':
            ag.set_paused(self.approvals.path.parent, False)
            if (self.operator / 'PAUSE').exists():
                return True, 'Antigravity autopilot is on, but the auto-fixer is paused too (/operator), which also pauses it.'
            return True, 'Antigravity autopilot is back on.'
        if action == 'ag_run':
            counts = self.sync_antigravity(force=True)
            if counts['skipped']:
                return False, ('Antigravity triage did not run: the auto-fixer is paused. Turn it back on with /operator first.'
                               if (self.operator / 'PAUSE').exists() else
                               'Antigravity triage could not run (the bot is not paired yet).')
            return True, (f"Antigravity triage finished: {counts['questions']} question(s) answered, "
                          f"{counts['problems']} problem(s) handled, {counts['escalated']} left for you.")
        if action == 'operator_run':
            return self.start_operator()
        if action == 'operator_pause':
            self.operator.mkdir(parents=True, exist_ok=True)
            (self.operator / 'PAUSE').write_text('Paused from Telegram ' + now_utc().isoformat(), encoding='utf-8')
            return True, 'Auto-fixing is paused. Nothing will be changed until you turn it back on.'
        if action == 'operator_resume':
            (self.operator / 'PAUSE').unlink(missing_ok=True)
            return True, 'Auto-fixing is back on.'
        if action == 'review':
            body = {'action': 'assign', 'bot': 'operations', 'channel': args['channel'], 'engine': 'superbot',
                    'instruction': 'Review current pipeline health, recent upload outcomes and data freshness. Separate '
                                   'active failures from historical errors. Recommend the next recovery check and explain '
                                   'whether publishing is progressing. Do not execute changes.'}
            self.dashboard_post('/api/bots/action', body)
            return True, 'The checker is looking now. If it finds anything, I will tell you here within a few minutes.'
        if action == 'restart_dashboard':
            return self.restart_dashboard()
        if action == 'admin':
            ok, out = self.admin_request(args['name'])
            if ok and args['name'] == 'stop-elevated-dashboard':
                ok2, out2 = self.restart_dashboard(allow_admin=False)
                return ok2, ADMIN_DONE[args['name']] + ' ' + out2
            return ok, ADMIN_DONE[args['name']] if ok else out
        raise ValueError('Action is not allowlisted')

    def start_operator(self) -> tuple[bool, str]:
        if (self.operator / 'PAUSE').exists():
            return False, 'Auto-fixing is paused. Turn it back on first with /operator.'
        code, out = self.run(['schtasks', '/Run', '/TN', 'Histold Operator'], timeout=30)
        return code == 0, ('The auto-fixer has started. I will message you when it is fixed, or if it needs your help.'
                           if code == 0 else 'The auto-fixer could not start (' + out[-150:] + ').')

    def restart_dashboard(self, allow_admin: bool = True) -> tuple[bool, str]:
        script = str(CODE / 'scripts' / 'start_dashboard.ps1')
        command = ['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script]
        code, out = self.run(command, timeout=180)
        # Either message means the dashboard runs with admin rights: unstick it with the admin helper, then start again.
        if code != 0 and ('unmanaged process' in out or 'could not be stopped' in out) and allow_admin:
            ok, admin_out = self.admin_request('stop-elevated-dashboard')
            if not ok:
                return False, 'The dashboard is stuck and the admin helper could not unstick it (' + admin_out[-150:] + ').'
            code, out = self.run(command, timeout=180)
        return code == 0, ('The dashboard is running again.' if code == 0 else
                           'The dashboard did not restart (' + (out.splitlines() or ['no details'])[-1][:200] + ').')

    def admin_request(self, name: str) -> tuple[bool, str]:
        if name not in ADMIN_ACTIONS:
            raise ValueError('Admin action is not allowlisted')
        requests_dir, results_dir = self.admin / 'requests', self.admin / 'results'
        if not (self.admin / 'runner.ps1').exists() or not requests_dir.is_dir():
            return False, 'The admin helper is not set up on the laptop yet.'
        identity = uuid.uuid4().hex
        temp = requests_dir / (identity + '.tmp')
        temp.write_text(json.dumps({'id': identity, 'action': name, 'created': now_utc().isoformat()}), encoding='utf-8')
        os.replace(temp, requests_dir / (identity + '.json'))
        self.run(['schtasks', '/Run', '/TN', 'Histold Admin Runner'], timeout=30)  # it also polls every minute
        result_path = results_dir / (identity + '.json')
        for _ in range(60):
            if result_path.exists():
                try:
                    result = json.loads(result_path.read_text(encoding='utf-8-sig'))
                except ValueError:
                    self.sleep(1)
                    continue
                return result.get('status') == 'ok', str(result.get('output') or '')[-1500:]
            self.sleep(3)
        return False, 'The admin helper did not answer within 3 minutes. It will still do it shortly.'

    def _dashboard_post(self, path: str, body: dict) -> dict:
        key = (HOME / 'dashboard_key.txt').read_text(encoding='utf-8').strip()
        response = requests.post(DASHBOARD + path, json=body, timeout=30, allow_redirects=False,
                                 headers={'Cookie': 'hk=' + key, 'X-Histold': '1'})
        if response.status_code != 200:
            raise RuntimeError(f'Dashboard request failed (HTTP {response.status_code})')
        return response.json()
