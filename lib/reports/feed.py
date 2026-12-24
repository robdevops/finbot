"""The event feed's checks (lib/feed.py): system jobs on finbot's own timers, the feed_* settings, where MCP_BIND is
set (jobs.feed_jobs). Each runs an event report (trades, rating, milestone, the threshold movers) into a FeedBot, the
MCP chat, and what it would post is one item of the feed."""
from lib import answer
from lib import feed
from lib import log
from lib import mcp_transport
from lib.reports import milestone, movers, rating, trades

# each check, by name: (the kind of its items, the report it runs, that report's keyword arguments); its setting,
# feed_<name>, holds its schedule
CHECKS = {'trades': ('trades', trades, {}), 'rating': ('ratings', rating, {}), 'milestone': ('records', milestone, {}),
	'premarket_us': ('premarket', movers, {'mode': 'premarket'}),
	**{f'midsession_{market}': ('midsession', movers, {'mode': 'midsession'}) for market in ('au', 'us')},
	**{f'close_{market}': ('close', movers, {'mode': 'close'}) for market in ('au', 'hk', 'uk', 'us')}}
ARGUMENTS = '|'.join(CHECKS)


def job(argv):
	"""A feed check's job's arguments, its name: (label, run's keyword arguments); another raises ValueError."""
	match argv:
		case [name] if name in CHECKS:
			return f'feed {name}', {'check': name}
	raise ValueError(ARGUMENTS)


def run(dest, *, check):
	"""Run a check (a name of CHECKS) into a FeedBot, and append what its report posts as one item of its kind; a report
	with nothing to show appends nothing. dest, the job's chat, is none: a feed check is the system's."""
	kind, report, kwargs = CHECKS[check]
	chat = mcp_transport.FeedBot()
	try:
		report.run(chat, **kwargs)
	except answer.Nothing:
		return
	texts = [post[1] if post[0] == 'text' else post[2] for post in chat.posts]
	charts = [post[1] for post in chat.posts if post[0] == 'chart']
	text = '\n\n'.join(filter(None, texts)).strip()
	if text:
		item = feed.append(kind, text, charts[0] if charts else None)
		log.info(f'feed: {check}: {item["id"]}')
