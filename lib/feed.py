"""finbot's event feed (doc/signalbot.md), which Signalbot reads as the MCP resource finbot://feed and posts, each item
once, to the chats that turned its kind on (/stockalerts). Its checks (lib/reports/feed.py) append to it. The log is a
state file (LOG_FILE): an identity made once, and the items, oldest first, each a chart's PNG beside it (CHARTS) while
it lasts."""
import datetime
import json
import os
import secrets

from lib import config
from lib import log
from lib import state

LOG_FILE = 'finbot_feed.json' # {'identity': token, 'items': [{id, kind, time, expires, text, chart}]}
CHARTS = 'feed' # the items' charts, <id>.png, in this directory of DATA_DIR
MOST_ITEMS = 200 # items kept, the newest
KEPT_EXPIRED = datetime.timedelta(days=7) # an item expired longer ago than this is dropped
# the kinds a chat may turn off, in the order Signalbot's menu shows them: (kind, label, other words for it)
KINDS = (('trades', 'Trades', ('trade', 'sharesight')), ('ratings', 'Rating changes', ('rating', 'analysts')),
	('records', 'Record highs and lows', ('record', 'high', 'low', 'milestone')),
	('premarket', 'Movers premarket', ('pre-market',)), ('midsession', 'Movers mid-session', ('mid-session',)),
	('close', 'Movers at the close', ('closing',)))
LASTS = {'trades': datetime.timedelta(days=1), 'ratings': datetime.timedelta(days=1),
	'records': datetime.timedelta(days=1)} # how long an item of a kind is news; a mover's, 3 hours
MOVERS_LAST = datetime.timedelta(hours=3)
def now():
	"""The time now, in UTC."""
	return datetime.datetime.now(datetime.timezone.utc)


def stamp(moment):
	"""A time as the feed gives one: RFC 3339, in UTC, to the second."""
	return moment.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def chart_path(item_id):
	"""Where an item's chart is kept."""
	return os.path.join(config.env.data_dir, CHARTS, f'{item_id}.png')


def append(kind, text, png=None):
	"""Add an item of a kind with its Markdown text, and its chart's PNG bytes where it has one, to the log: its id the
	kind, the time and a few random letters (two checks of a kind may run at once); the log trimmed (kept). Returns the
	item."""
	moment = now()
	item = {'id': f'{kind}-{stamp(moment)}-{secrets.token_hex(3)}', 'kind': kind, 'time': stamp(moment),
		'expires': stamp(moment + LASTS.get(kind, MOVERS_LAST)), 'text': text}
	if png:
		os.makedirs(os.path.dirname(chart_path(item['id'])), exist_ok=True)
		with open(chart_path(item['id']), 'wb') as f:
			f.write(png)
		item['chart'] = True
	with state.edit(LOG_FILE, {}) as data:
		data.setdefault('identity', secrets.token_hex(8))
		items = data.get('items', []) + [item]
		data['items'], dropped = kept(items, moment)
	for old in dropped:
		if old.get('chart'):
			try:
				os.remove(chart_path(old['id']))
			except OSError:
				pass
	return item


def kept(items, moment):
	"""(the items kept, those dropped): the newest MOST_ITEMS, none expired longer than KEPT_EXPIRED ago."""
	recent = [item for item in items if parse(item['expires']) + KEPT_EXPIRED > moment][-MOST_ITEMS:]
	ids = {item['id'] for item in recent}
	return recent, [item for item in items if item['id'] not in ids]


def parse(text):
	"""A time the feed gave (stamp)."""
	return datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)


def identity():
	"""The log's identity, made once: it changes only where the log starts over (its file gone)."""
	with state.edit(LOG_FILE, {}) as data:
		return data.setdefault('identity', secrets.token_hex(8))


def document():
	"""The feed as Signalbot reads it (docs/FEEDS.md in Signalbot): JSON of its identity, its kinds and its items, an
	item with a chart naming the tool that gives it (feed_chart)."""
	items = state.load(LOG_FILE, {}).get('items', [])
	return json.dumps({'identity': identity(),
		'kinds': [{'kind': kind, 'label': label, 'words': list(words)} for kind, label, words in KINDS],
		'items': [{key: value for key, value in item.items() if key != 'chart'} | ({'chart': {'tool': 'feed_chart',
			'arguments': {'id': item['id']}}} if item.get('chart') else {}) for item in items]}, ensure_ascii=False)


def chart(item_id):
	"""An item's chart, its PNG bytes; None where it has none, or none still kept."""
	if not isinstance(item_id, str) or not any(item['id'] == item_id and item.get('chart') for item in
			state.load(LOG_FILE, {}).get('items', [])):
		return None
	try:
		with open(chart_path(item_id), 'rb') as f:
			return f.read()
	except OSError:
		return None
