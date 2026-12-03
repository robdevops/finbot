#!/usr/bin/env python3
"""Move finbot's chats onto Signalbot (doc/signalbot.md): print, for each chat finbot has jobs for, the commands that
make the same in Signalbot, and with --apply make finbot's state ready for the cutover.

  util/migrate_signalbot.py [--apply] [--offline] [--chat KEY]

Each chat's jobs that are on, its default ones as well as those it added (as /jobs lists them), become:
  - /schedule commands, typed in your DM with the bot and naming the group: the reports on a clock (performance, the
    top movers over a period, earnings, shorts, reminders) and the commands a job runs;
  - /stockalerts, typed in the chat: the event reports (trades, rating changes, record highs, the movers premarket,
    mid-session and at the close) are finbot's event feed now, on its own timers (the feed_* settings); a kind the chat
    had off is turned off again;
  - /rss add, typed in the chat: a podcast it followed.
A group is named as Signalbot names it, asked of its network with finbot.env's tokens (<group name> where it can't be,
or with --offline). What Signalbot can't do is said in a note: a repeat within hours of a day runs all day there.

--apply (a dry run says what it would change): every chat's watchlist is merged into the MCP chat's (mcp:owner), the
one watchlist of every MCP client; and the event feed's records (mcp:feed) are seeded from every chat's, so its first
checks post nothing a chat was told already. A second run changes nothing; finbot's own chats are left as they are."""
import argparse
import copy
import datetime
import os
import sys
from pathlib import Path

if __name__ == '__main__':
	os.environ['FINBOT_CHECK_ONLY'] = '1' # read the data dir, never make it
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import catalog # noqa: E402
from lib import config # noqa: E402
from lib import jobs # noqa: E402
from lib import mcp_server # noqa: E402
from lib import mcp_transport # noqa: E402
from lib import sharesight # noqa: E402
from lib import state # noqa: E402
from lib import transports # noqa: E402
from lib import watchlist # noqa: E402
from lib import when # noqa: E402
from lib import worker # noqa: E402
from lib.reports import milestone, rating, trades # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import signalbot_config # noqa: E402

NO_NAME = '<group name>' # a group whose name can't be had: for you to fill in
OWNER = mcp_transport.McpBot().key # the MCP chat: its watchlist is every MCP client's
FEED = mcp_transport.FeedBot().key # the event feed's chat: its records, what the feed has told
# the event reports, by action (and movers' mode): the event feed's kind that stands for them now
EVENTS = {'trades': 'trades', 'rating': 'ratings', 'milestone': 'records'}
EVENT_MOVERS = {'premarket': 'premarket', 'midsession': 'midsession', 'close': 'close'}
FEED_KINDS = ('trades', 'ratings', 'records', 'premarket', 'midsession', 'close') # lib/feed.py KINDS, in order
PINNED = ('earnings',) # a report finbot pins where its network can: so is its schedule (Signalbot's pin)


def kind_of(job):
	"""The event feed's kind that a job's report is now (EVENTS), else None: a report on a clock."""
	if job.action == 'movers':
		return EVENT_MOVERS.get(job.kwargs.get('mode'))
	return EVENTS.get(job.action)


def command_of(job):
	"""What a job on a clock runs, as typed in Signalbot: ('/command words', pinned), or the text of a reminder; None
	for a job with no such form (a podcast, an event report, an action no chat command runs)."""
	if job.action == 'performance': # without a period, the past_days setting's, as its job ran
		return ' '.join(['/performance', *(job.args or [f'{config.settings.past_days}d'])]), False
	if job.action == 'movers':
		mode, days = job.kwargs.get('mode'), job.kwargs.get('days')
		if mode == 'interday':
			return '/movers', False
		if mode == 'period' and days:
			period = job.args[0] if job.args and not job.args[0].isdigit() else f'{days}d' # ytd stays ytd
			return f'/movers top {period}', False
		return None
	if job.action in ('earnings', 'shorts'):
		return f'/{job.action}', job.action in PINNED
	if job.action == 'message':
		return '\n'.join(job.args), False
	if hasattr(job.module, 'listed'): # a command of .help (worker.CommandJob), by the name it is stored under
		return command_named(job.action, job.args)
	return None


def command_named(name, words):
	"""A command of .help by a name it goes by, with its words, as Signalbot's entry types it
	(util/signalbot_config.py): under a name its chat commands keep (/buy, /peg: AS_NAMED, which say what it does),
	else its tool's (/buysell for buy&sell; /finhelp for help): ('/command words', False); None for one with no tool."""
	command, _ = worker.read(f'.{name}', '')
	tool = next((slash.name for slash in worker.slash_commands() if command and command is
		worker.read(f'/{slash.name}', '')[0]), None)
	if not tool or tool in mcp_server.LEFT_OUT:
		return None
	shown = name if name in signalbot_config.AS_NAMED.get(tool, ()) else signalbot_config.RENAMED.get(tool, tool)
	return ' '.join([f'/{shown}', *words]), False


def order_note(name):
	"""What a command's other name did that Signalbot's doesn't: buy&sell's sell-first names (sellbuy, sell&buy)."""
	return 'Signalbot lists the buys first' if name.startswith('sell') and 'buy' in name else ''


def day_set(days, start=0):
	"""A set of days as Signalbot takes them: sat, tue-sat or sun-fri (a run of three or more, the week starting on
	start, a day's number), mon,wed."""
	order = sorted(days, key=lambda day: (when.DAYS.index(day) - start) % 7)
	run = [(when.DAYS.index(day) - start) % 7 for day in order]
	if len(order) >= 3 and run == list(range(run[0], run[0] + len(run))):
		return f'{order[0]}-{order[-1]}'
	return ','.join(order)


def repeat_of(schedule):
	"""(Signalbot's every …, or '' for a one-off; a note of what Signalbot can't do, or ''); None for a repeat it has
	no words for."""
	days = schedule.days
	if schedule.span or schedule.every:
		on = {'daily': '', 'weekdays': ' on weekdays'}.get(days, None) if isinstance(days, str) else None
		if schedule.span: # the days it runs on, a span past Sunday too (sun-fri)
			start, end = schedule.span
			first, last = start // when.DAY_MINUTES, end // when.DAY_MINUTES
			days_run = 7 if end <= start and first == last else (last - first) % 7 + 1 # mon 6pm to mon 8am: all week
			span = [when.DAYS[(first + i) % 7] for i in range(days_run)]
			on = f' on {day_set(span, first)}' if days_run < 7 else ''
		elif isinstance(days, tuple):
			on = f' on {day_set(days)}'
		if on is None:
			return None
		windowed = schedule.span or schedule.start is not None or schedule.end is not None
		note = 'Signalbot has no hours of a day for a repeat: this runs all day' if windowed else ''
		if when.DAY_MINUTES % schedule.every:
			note = '; '.join(filter(None, [note, f"finbot starts counting {schedule.every} minutes at each midnight;"
				" Signalbot counts on from the first run, so its times move from day to day"]))
		return f'every {schedule.every} minutes{on}', note
	if days == 'daily':
		return 'every day', ''
	if days == 'weekdays':
		return 'every weekday', ''
	if isinstance(days, tuple):
		return f'every {day_set(days)}', ''
	if 'date' in days:
		return '', ''
	months = sorted(days.get('months') or ())
	gaps = {(b - a) % 12 for a, b in zip(months, months[1:] + months[:1])}
	shortest = {2: 28, 4: 30, 6: 30, 9: 30, 11: 30} # the days a month has at least: February's 29 only in a leap year
	short = [month for month in (months or range(1, 13)) if days.get('day', 0) > shortest.get(month, 31)]
	late = f"finbot skips a month without a day {days['day']}; Signalbot runs on its last day" if short else ''
	if not months:
		return 'every month', late
	return {1: 'every year'}.get(len(months)) or {frozenset({3}): 'every quarter',
		frozenset({6}): 'every 6 months'}.get(frozenset(gaps)), late


def when_of(schedule, now):
	"""A schedule in Signalbot's words: ('YYYY-MM-DD HH:MM [Zone] every …', note), its first run the schedule's next;
	(None, why) where there is none, or no words for it."""
	repeat = repeat_of(schedule)
	if repeat is None or repeat[0] is None:
		return None, "Signalbot has no words for this schedule: make it by hand"
	first = schedule.next_after(now)
	if first is None:
		return None, 'it has run for the last time'
	local = first.astimezone(schedule.tz)
	return f"{local:%Y-%m-%d %H:%M} [{schedule.zone}]" + (f' {repeat[0]}' if repeat[0] else ''), repeat[1]


def is_dm(chat, record):
	"""Whether a chat (by key) is a direct message with the bot, as its record or its id says."""
	return record.get('dm') is True or bool(jobs.is_dm(chat))


def group_name(chat, offline=False):
	"""A group's name as Signalbot names it (Telegram's title, Slack's #channel, Discord's #channel (server)), asked
	of its network with finbot.env's tokens; NO_NAME where it can't be had."""
	if offline:
		return NO_NAME
	network, where = transports.split_key(chat)
	try:
		if network == 'telegram' and config.env.TELEGRAM_BOT_TOKEN:
			from lib import telegram_common
			return (telegram_common.try_call('getChat', json={'chat_id': where}) or {}).get('title') or NO_NAME
		if network == 'slack' and config.env.SLACK_BOT_TOKEN:
			from lib import slack_common
			name = ((slack_common.try_call('conversations.info', channel=where) or {}).get('channel') or {}).get('name')
			return f'#{name}' if name else NO_NAME
		if network == 'discord' and config.env.DISCORD_BOT_TOKEN:
			from lib import discord_common
			channel = discord_common.try_call('GET', f'/channels/{where}') or {}
			if not channel.get('name'):
				return NO_NAME
			guild_id = channel.get('guild_id')
			guild = discord_common.try_call('GET', f'/guilds/{guild_id}') if guild_id else None
			return f"#{channel['name']}" + (f" ({guild['name']})" if guild and guild.get('name') else '')
	except (KeyError, TypeError, AttributeError):
		pass
	return NO_NAME


def chat_records():
	"""Each chat's record in JOBS_FILE, made current (jobs.clean) on a copy: the file is not written."""
	records = state.load(jobs.JOBS_FILE, {}) or {}
	out = {}
	for chat, record in records.items():
		if isinstance(record, dict) and not chat.startswith('mcp:'):
			record = copy.deepcopy(record)
			jobs.clean(record)
			out[chat] = record
	return out


def plan(chat, record, now, offline=False):
	"""What to type for a chat: (heading, lines in your DM with the bot, lines in the chat), each a command or a
	'# note' line."""
	items = catalog.items(config.settings.country_code, sharesight.configured())
	direct = is_dm(chat, record)
	name = '' if direct else group_name(chat, offline)
	in_dm, in_chat = [], []
	kinds = set()
	for job in jobs.chat_jobs_of(chat, record, items):
		if not job.on:
			continue
		if kind := kind_of(job):
			kinds.add(kind)
			continue
		if job.action == 'podcasts':
			in_chat.append(f'/rss add {job.args[0]}')
			continue
		command = command_of(job)
		if command is None:
			in_dm.append(f'# not carried over: {job.name} ({job.label}): Signalbot has no command for it')
			continue
		text, pinned = command
		moment, note = when_of(job.schedule, now)
		note = '; '.join(filter(None, [note, order_note(job.action)]))
		if moment is None:
			in_dm.append(f'# not carried over: {job.name}: {note}')
			continue
		in_dm.append(f'/schedule "{text}" {moment}' + (' pin' if pinned else '') + (f' {name}' if name else ''))
		if note: # a line of its own, not to be typed: on the command's line, Signalbot would take it for the group
			in_dm.append(f'# note: {note}')
	if kinds:
		in_chat[:0] = ['/stockalerts on'] + [f'/stockalerts {kind}' for kind in FEED_KINDS if kind not in kinds]
	heading = f'{chat}' + (' (a direct message)' if direct else f' "{name}"')
	return heading, in_dm, in_chat


def report(chats, now, offline=False, out=print):
	"""Print each chat's plan (plan)."""
	for chat, record in chats.items():
		heading, in_dm, in_chat = plan(chat, record, now, offline)
		if not in_dm and not in_chat:
			continue
		out(f'## {heading}')
		where = 'In that DM with the bot' if heading.endswith('(a direct message)') else 'In your DM with the bot'
		for title, lines in ((where, in_dm), ('In the chat itself', in_chat)):
			if lines:
				out(f'{title}:')
				for line in lines:
					out(f'  {line}')
		out('')


def merged_watchlist():
	"""The tickers every chat watches that the MCP chat's watchlist lacks, in order, each once."""
	have, missing = set(watchlist.tickers(OWNER)), []
	for chat, tickers in sorted(state.records(watchlist.FILE).items()):
		if chat.startswith('mcp:') or not isinstance(tickers, list):
			continue
		for ticker in tickers:
			if ticker not in have:
				have.add(ticker)
				missing.append(ticker)
	return missing


def seeds():
	"""What the event feed's records lack of every chat's: (trade ids, {ticker: rating}, {ticker: record high and
	low}), each to be added to the feed's (mcp:feed)."""
	chats = {name: {chat: record for chat, record in state.records(name).items() if not chat.startswith('mcp:')}
		for name in (trades.STATE_FILE, rating.STATE_FILE, milestone.STATE_FILE)}
	told = set(state.load_for(FEED, trades.STATE_FILE, []))
	trade_ids = []
	for ids in chats[trades.STATE_FILE].values():
		for trade in ids if isinstance(ids, list) else []:
			if trade not in told:
				told.add(trade)
				trade_ids.append(trade)
	rated = state.load_for(FEED, rating.STATE_FILE, {})
	ratings = {}
	for record in chats[rating.STATE_FILE].values():
		for ticker, value in (record if isinstance(record, dict) else {}).items():
			if ticker not in rated and ticker not in ratings:
				ratings[ticker] = value
	known = state.load_for(FEED, milestone.STATE_FILE, {})
	records = {}
	for record in chats[milestone.STATE_FILE].values():
		for ticker, value in (record if isinstance(record, dict) else {}).items():
			if not isinstance(value, dict):
				continue
			best = dict(records.get(ticker) or known.get(ticker) or value)
			for key, pick in (('all_time_high', max), ('all_time_low', min)):
				values = [v for v in (best.get(key), value.get(key)) if isinstance(v, (int, float))]
				if values:
					best[key] = pick(values)
			if best != known.get(ticker):
				records[ticker] = best
	return trade_ids, ratings, records


def apply(write, out=print):
	"""Merge the watchlists into the MCP chat's and seed the feed's records (seeds), saying what changes; write: do it,
	else only say. Returns whether anything would change."""
	tickers = merged_watchlist()
	trade_ids, ratings, records = seeds()
	changes = [f'the MCP watchlist ({OWNER}) gains {len(tickers)}: {" ".join(tickers)}' if tickers else '',
		f'the event feed ({FEED}) knows {len(trade_ids)} more trades' if trade_ids else '',
		f'the event feed knows {len(ratings)} more ratings' if ratings else '',
		f'the event feed knows {len(records)} more record highs and lows' if records else '']
	changes = [change for change in changes if change]
	if not changes:
		out('Nothing to change: the MCP watchlist and the event feed know everything finbot\'s chats do.')
		return False
	for change in changes:
		out(('' if write else 'Would change: ') + change)
	if write:
		for ticker in tickers:
			watchlist.add(OWNER, ticker)
		with state.edit_for(FEED, trades.STATE_FILE, []) as ids:
			ids.extend(trade for trade in trade_ids if trade not in ids)
		with state.edit_for(FEED, rating.STATE_FILE, {}) as rated:
			rated.update({ticker: value for ticker, value in ratings.items() if ticker not in rated})
		with state.edit_for(FEED, milestone.STATE_FILE, {}) as known:
			known.update(records)
	else:
		out('Run again with --apply to make these changes.')
	return True


def main(argv=None, now=None):
	"""Print each chat's commands, then the state changes (made with --apply): the exit status."""
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n', 1)[0])
	parser.add_argument('--apply', action='store_true', help='make the state changes, not only say them')
	parser.add_argument('--offline', action='store_true', help="don't ask the networks for groups' names")
	parser.add_argument('--chat', help="one chat alone, by its key (telegram:-1001234)")
	args = parser.parse_args(argv)
	chats = chat_records()
	if args.chat:
		if args.chat not in chats:
			print(f'No jobs of {args.chat}: the chats are {", ".join(chats) or "none"}.', file=sys.stderr)
			return 2
		chats = {args.chat: chats[args.chat]}
	report(chats, now or datetime.datetime.now(datetime.timezone.utc), args.offline)
	apply(args.apply)
	return 0


if __name__ == '__main__':
	sys.exit(main())
