"""finbot's MCP server (lib/mcp_server.py), driven through the SDK's own client in memory, on the offline fixtures; its
HTTP app's checks (the token, the Host) through httpx's ASGI transport."""
import asyncio
import base64
import dataclasses
import datetime
import json
import os
import stat
import sys
import unittest
from unittest import mock

from tests.common import *
from lib import catalog, feed, jobs, mcp_server, mcp_transport, sharesight, state, watchlist, when, worker
from lib.reports import feed as checks, milestone, rating, trades

try:
	import mcp # noqa: F401
	SDK = True
except ImportError:
	SDK = False


class McpCase(FinbotCase):
	"""A FinbotCase whose posts reach the MCP chat as they would (the recorders taken off)."""

	def setUp(self):
		"""The offline fixtures, and the real sending put back for McpBot to keep its posts."""
		super().setUp()
		for target, name, real in REAL_SENDING:
			self.patch(target, name, real)

	def call(self, name, text='', meta=None):
		"""Call a tool through the SDK's client, in memory: the result."""
		from mcp import Client

		async def go():
			"""Connect and call."""
			async with Client(mcp_server.server()) as client:
				return await client.call_tool(name, {'text': text} if name != mcp_server.MODEL_TOOL else {}, meta=meta)
		return asyncio.run(go())


@unittest.skipUnless(SDK, 'the MCP SDK is not installed (requirements-optional.txt)')
class Buttons(McpCase):
	"""An answer's buttons in its _meta, and the press tool that answers them."""

	def press(self, data):
		"""Call the press tool with a button's data: the result."""
		from mcp import Client

		async def go():
			"""Connect and press."""
			async with Client(mcp_server.server()) as client:
				return await client.call_tool(mcp_server.PRESS_TOOL, {'press': data})
		return asyncio.run(go())

	def rows(self, result):
		"""The rows of buttons a result declares, checked against Signalbot's rules: at most 5 rows of 5, a label of 1
		to 32 characters with no space around it, data of 1 to 64 bytes, each button's its own; pressed by press."""
		rows = result.meta[mcp_server.BUTTONS]
		self.assertEqual(result.meta[mcp_server.ON_PRESS], mcp_server.PRESS_TOOL)
		self.assertLessEqual(len(rows), 5)
		every = [button for row in rows for button in row]
		for row in rows:
			self.assertTrue(0 < len(row) <= 5)
		for button in every:
			self.assertTrue(0 < len(button['label']) <= 32 and button['label'] == button['label'].strip(), button)
			self.assertTrue(0 < len(button['data'].encode()) <= 64, button)
		self.assertEqual(len({button['data'] for button in every}), len(every))
		return rows

	def by_label(self, rows, label):
		"""The button of rows labelled label."""
		return next(button for row in rows for button in row if button['label'] == label)

	def test_a_period_press_redraws_the_chart(self):
		"""/price T1's chart declares its period buttons (its picker's), the one shown highlighted; pressing 1Y answers
		the chart for that year, under the same buttons with 1Y highlighted."""
		rows = self.rows(self.call('price', 'T1'))
		self.assertEqual([button['label'] for button in rows[0] if button['highlight']], ['Max'])
		result = self.press(self.by_label(rows, '1Y')['data'])
		self.assertFalse(result.is_error)
		self.assertEqual([part.type for part in result.content], ['text', 'image'])
		self.assertIn('T1', result.content[0].text)
		self.assertTrue(self.by_label(self.rows(result), '1Y')['highlight'])
		self.assertFalse(self.by_label(self.rows(result), 'Max')['highlight'])

	def test_a_chart_period_press(self):
		"""A report's chart with period buttons (/performance's) redraws for the period pressed."""
		rows = self.rows(self.call('performance'))
		other = next(button for row in rows for button in row if not button['highlight'])
		result = self.press(other['data'])
		self.assertEqual([part.type for part in result.content], ['text', 'image'])
		self.assertTrue(self.by_label(self.rows(result), other['label'])['highlight'])

	def test_pickers_and_their_pages(self):
		"""Typed bare, /holdings and /treemap answer their first portfolio under the picker, and the ticker picker
		(price's +) a page of tickers, each within Signalbot's 5 rows of 5."""
		for name in ('holdings', 'treemap'):
			self.assertTrue(self.by_label(self.rows(self.call(name)), 'Rob')['highlight'])
		rows = self.rows(self.call('price'))
		picker = self.press(self.by_label(rows, '+')['data'])
		labels = [button['label'] for row in self.rows(picker) for button in row]
		self.assertEqual((labels[:3], labels[-2:]), (['T0', 'T1', 'T10'], ['Back', '▶'])) # 20 a page, and the next

	def test_the_watchlist_edit(self):
		"""/watchlist's Edit shows a button per ticker; one pressed is struck through and highlighted, and Delete
		deletes it."""
		for ticker in ('T1', 'T2'):
			self.call('watchlist', f'add {ticker}')
		listed = self.call('watchlist')
		self.assertTrue(listed.content[0].text.startswith("I'm currently tracking:"))
		editing = self.press(self.by_label(self.rows(listed), 'Edit')['data'])
		self.assertNotIn('red', editing.content[0].text)
		ticked = self.press(self.by_label(self.rows(editing), 'T1')['data'])
		self.assertIn('~~', ticked.content[0].text)
		self.assertTrue(self.by_label(self.rows(ticked), 'T1')['highlight'])
		self.press(self.by_label(self.rows(ticked), 'Delete')['data'])
		self.assertEqual(watchlist.tickers(mcp_transport.McpBot().key), ['T2'])

	def test_what_a_press_cant_do_is_a_toast(self):
		"""A press refused (a ninth ticker) or an Answer (too few prices for a period) answers a toast alone, the
		message left as it is; the .jobs menu's buttons and unknown data answer nothing; a failure is an error."""
		data = self.by_label(self.rows(self.call('price', 'T1')), '1Y')['data']
		self.patch(buttons, 'refusal', lambda data: 'Up to 8 tickers')
		self.assertEqual(self.press(data).meta[mcp_server.TOAST], 'Up to 8 tickers')
		self.patch(buttons, 'refusal', lambda data: None)
		self.patch(worker, 'pick_press', mock.Mock(side_effect=answer.Answer('Too few prices to draw 1Y')))
		result = self.press(data)
		self.assertEqual((result.content, result.meta[mcp_server.TOAST]), ([], 'Too few prices to draw 1Y'))
		for unanswered in (buttons.menu_button('Edit', 'edit', [0], 'a1b2').data, 'nonsense'):
			result = self.press(unanswered)
			self.assertEqual((result.content, result.is_error, result.meta.get(mcp_server.TOAST)), ([], False, None))
		self.patch(worker, 'pick_press', mock.Mock(side_effect=RuntimeError('boom')))
		self.patch(delivery, 'report_error', REAL_REPORT_ERROR)
		failed = self.press(data)
		self.assertTrue(failed.is_error)
		self.assertIn('boom', failed.content[0].text)

	def test_no_buttons_no_meta(self):
		"""An answer without buttons declares none."""
		self.assertNotIn(mcp_server.BUTTONS, self.call('stock', 'T1').meta or {})


@unittest.skipUnless(SDK, 'the MCP SDK is not installed (requirements-optional.txt)')
class Tools(McpCase):
	"""What the server offers, and how a command's tool answers."""

	def test_a_tool_per_slash_command_but_jobs(self):
		"""Every slash command is a tool but /jobs, hidden from the model; followed_stocks is the model's, read only."""
		from mcp import Client

		async def go():
			"""List the tools."""
			async with Client(mcp_server.server()) as client:
				return (await client.list_tools()).tools
		listed = {tool.name: tool for tool in asyncio.run(go())}
		slashes = {slash.name for slash in worker.slash_commands()}
		self.assertEqual(set(listed), slashes - {'jobs'} | {mcp_server.MODEL_TOOL, mcp_server.PRESS_TOOL,
			mcp_server.CHART_TOOL})
		price = listed['price']
		self.assertEqual(price.meta[mcp_server.VISIBILITY], ['bot'])
		self.assertEqual(listed[mcp_server.PRESS_TOOL].meta[mcp_server.VISIBILITY], ['bot'])
		self.assertIn('text', price.input_schema['properties'])
		self.assertTrue(listed[mcp_server.MODEL_TOOL].annotations.read_only_hint)
		self.assertIsNone(listed[mcp_server.MODEL_TOOL].meta)

	def test_a_chart_is_its_text_then_its_png(self):
		"""/price T1 answers with its caption in Markdown, then the chart as a PNG."""
		result = self.call('price', 'T1')
		self.assertFalse(result.is_error)
		text, image = result.content
		self.assertIn('[T1](https://www.google.com/finance/quote/T1:NASDAQ', text.text)
		self.assertEqual(image.mime_type, 'image/png')
		self.assertEqual(base64.b64decode(image.data)[:8], b'\x89PNG\r\n\x1a\n')

	def test_text_and_usage(self):
		"""A command's text answer is its Markdown; arguments it can't take get its usage, which is no error."""
		result = self.call('stock', 'T1')
		self.assertTrue(result.content[0].text.startswith('**Co T1**'))
		result = self.call('price', 'a b c d e f g h i j')
		self.assertEqual(result.content[0].text, 'Usage: /price [SYMBOL ... up to 8] [period]')
		self.assertFalse(result.is_error)

	def failing(self, error):
		"""Make /stock's handler raise error."""
		def handler(request, args):
			"""Raise it."""
			raise error
		read = worker.read

		def failing_read(text, bot_name):
			"""The command read, with the failing handler."""
			command, args = read(text, bot_name)
			return dataclasses.replace(command, handler=handler), args
		self.patch(worker, 'read', failing_read)

	def test_a_failure_is_an_error(self):
		"""A command that fails answers its one line, with isError."""
		self.patch(delivery, 'report_error', REAL_REPORT_ERROR)
		self.failing(RuntimeError('boom'))
		result = self.call('stock', 'T1')
		self.assertTrue(result.is_error)
		self.assertEqual(len(result.content), 1)

	def test_scheduled_nothing_is_nothing(self):
		"""A schedule's call of a report with nothing to show answers nothing at all; typed, it says so."""
		self.patch(watchlist, 'with_holdings', lambda chat: [])
		self.patch(sharesight, 'portfolios', lambda name=None: [])
		typed = self.call('trades', '')
		scheduled = self.call('trades', '', meta={mcp_server.SCHEDULED: True})
		self.assertEqual(scheduled.content, [])
		self.assertFalse(scheduled.is_error)
		self.assertNotEqual(typed.content, [])

	def test_a_fallback_answers_only_a_report(self):
		"""Signalbot's catch-all: a stock's profile is answered, but a usage or an Answer is nothing."""
		meta = {mcp_server.FALLBACK: True}
		self.assertTrue(self.call('stock', 'T1', meta).content[0].text.startswith('**Co T1**'))
		self.assertEqual(self.call('stock', 'T1 T2 T3', meta).content, [])
		self.failing(answer.Answer('no such stock'))
		self.assertEqual(self.call('stock', 'zzzz', meta).content, [])
		self.failing(RuntimeError('boom'))
		self.assertEqual(self.call('stock', 'zzzz', meta).content, [])

	def test_run_as_another_name(self):
		"""A tool's "command" runs it as one of its names, which says what it does; another name is an error."""
		self.assertEqual(mcp_server.names_of('ratio')[:2], ['ratio', 'pe'])
		seen = []
		read = worker.read
		self.patch(worker, 'read', lambda text, bot_name: seen.append(text) or read(text, bot_name))
		result = self.call_as('movers', 'premarket')
		self.assertEqual(seen[-1], '/premarket')
		self.assertFalse(result.is_error)
		result = self.call_as('movers', 'price')
		self.assertTrue(result.is_error)
		self.assertIn("isn't run as /price", result.content[0].text)

	def call_as(self, name, command):
		"""Call a tool with its "command" set."""
		from mcp import Client

		async def go():
			"""Connect and call."""
			async with Client(mcp_server.server()) as client:
				return await client.call_tool(name, {'text': '', 'command': command})
		return asyncio.run(go())

	def test_a_fallback_for_a_stock_yahoo_doesnt_know(self):
		"""The catch-all's word that names no stock (/thanks) answers nothing, though typed /stock says so."""
		self.patch(yahoo, 'fetch_detail', lambda tickers, seconds=None: {})
		self.assertEqual(self.call('stock', 'thanks', {mcp_server.FALLBACK: True}).content, [])
		self.assertIn('I could not find', self.call('stock', 'thanks').content[0].text)

	def test_no_priming_for_buttons_never_shown(self):
		"""A chart over MCP draws no other periods ahead: no button there could show them."""
		primed = []
		self.patch(charts, 'prime_in_background', lambda *a: primed.append(a))
		self.call('price', 'T1')
		self.assertEqual(primed, [])

	def test_help_without_jobs(self):
		"""/help over MCP lists the slash commands but /jobs, and no other syntax."""
		text = self.call('help').content[0].text
		self.assertIn('/price', text)
		self.assertNotIn('/jobs', text)
		self.assertNotIn('Alternative syntax', text)

	def test_a_long_answer_is_cut(self):
		"""Texts joined past MOST_TEXT are cut to it, ending with CUT's footer, which says so."""
		most = mcp_server.MOST_TEXT
		content = mcp_server.content([('text', 'x' * (most // 2 + 10)), ('text', 'y' * most)])
		self.assertEqual(len(content[0].text), mcp_server.MOST_TEXT)
		self.assertTrue(content[0].text.endswith(mcp_server.CUT))

	def test_followed_stocks(self):
		"""The model's tool: the MCP chat's watchlist and what reports cover, as JSON."""
		watchlist.add(mcp_transport.McpBot().key, 'T3')
		data = json.loads(self.call(mcp_server.MODEL_TOOL).content[0].text)
		self.assertEqual(data['watchlist'], ['T3'])
		self.assertEqual(data['followed'], TICKERS)

	def test_one_watchlist_for_every_client(self):
		"""/watchlist over MCP is the one owner's list, whichever client calls."""
		self.call('watchlist', 'add T5')
		self.assertEqual(watchlist.tickers('mcp:owner'), ['T5'])
		self.assertEqual(watchlist.tickers(mcp_transport.McpBot().key), ['T5'])

	def test_unknown_tool(self):
		"""A tool that isn't one is an error answer."""
		self.assertTrue(self.call('nope').is_error)

	def test_most_images(self):
		"""At most MOST_IMAGES charts go in one answer, their captions all in the text."""
		posts = [('chart', b'\x89PNG' + bytes([i]), f'chart {i}') for i in range(6)]
		content = mcp_server.content(posts)
		self.assertEqual(len(content), 1 + mcp_server.MOST_IMAGES)
		self.assertEqual(content[0].text, '\n\n'.join(f'chart {i}' for i in range(6)))


class FeedLog(McpCase):
	"""The event feed's log (lib/feed.py) and its checks (lib/reports/feed.py), which run on finbot's timers."""

	def items(self):
		"""The feed's items, as Signalbot reads them."""
		return json.loads(feed.document())['items']

	def test_each_check_appends_one_item_of_its_kind(self):
		"""A check whose report finds something appends what it would post as one item of its kind, a mover's chart
		with it; one with nothing to show appends nothing; a report with a record (trades) adds nothing it told."""
		for check in ('trades', 'milestone', 'close_us', 'midsession_au', 'midsession_us'):
			checks.run(None, check=check)
		items = self.items()
		self.assertEqual([item['kind'] for item in items], ['trades', 'records', 'close', 'midsession', 'midsession'])
		self.assertEqual(len({item['id'] for item in items}), 5) # two checks of a kind at once: their own ids
		self.assertTrue(items[0]['text'].startswith('💸 Rob [bought]'))
		self.assertNotIn('chart', items[0])
		self.assertEqual(items[2]['chart'], {'tool': mcp_server.CHART_TOOL, 'arguments': {'id': items[2]['id']}})
		self.patch(rating, 'gather', lambda tickers: ({}, {}))
		checks.run(None, check='rating')
		checks.run(None, check='trades')
		self.assertEqual(len(self.items()), 5)

	def test_the_feed_keeps_its_own_record(self):
		"""The feed's checks tell a trade to the feed whatever a /schedule of /trades through the MCP tool told, and
		the other way round: each keeps its own record; the feed covers the MCP chat's watchlist."""
		watchlist.add(mcp_transport.McpBot().key, 'ZZZ')
		self.assertEqual(watchlist.tickers(mcp_transport.FeedBot().key), ['ZZZ'])
		posts, _ = mcp_server.run('trades', '', scheduled=True)
		self.assertTrue(posts)
		checks.run(None, check='trades')
		self.assertEqual([item['kind'] for item in self.items()], ['trades'])
		state.save(feed.LOG_FILE, {})
		state.save(trades.STATE_FILE, {})
		checks.run(None, check='trades')
		posts, _ = mcp_server.run('trades', '', scheduled=True)
		self.assertTrue(posts)
		self.assertEqual(len(self.items()), 1)

	def test_the_document(self):
		"""The feed's JSON: an identity that lasts, its kinds in menu order, and each item's time and expiry: a day for
		a trade, three hours for a mover."""
		feed.append('trades', 'a trade')
		feed.append('close', 'a mover')
		data = json.loads(feed.document())
		self.assertEqual(data['identity'], json.loads(feed.document())['identity'])
		self.assertEqual([kind['kind'] for kind in data['kinds']], ['trades', 'ratings', 'records', 'premarket',
			'midsession', 'close'])
		for item, hours in zip(data['items'], (24, 3)):
			self.assertEqual(feed.parse(item['expires']) - feed.parse(item['time']), datetime.timedelta(hours=hours))

	def test_the_log_is_trimmed(self):
		"""The newest MOST_ITEMS are kept, none expired more than a week ago, and a chart goes with its item."""
		old = feed.now() - datetime.timedelta(days=9)
		self.patch(feed, 'now', lambda: old)
		gone = feed.append('close', 'last week', b'png')
		self.patch(feed, 'now', lambda: old + datetime.timedelta(days=9))
		self.patch(feed, 'MOST_ITEMS', 3)
		for i in range(4):
			feed.append('trades', f'trade {i}')
		self.assertEqual([item['text'] for item in self.items()], ['trade 1', 'trade 2', 'trade 3'])
		self.assertFalse(os.path.exists(feed.chart_path(gone['id'])))

	def test_feed_jobs_follow_their_settings(self):
		"""The checks are system jobs only with MCP_BIND set, each on its feed_* setting's schedule (its default the
		default job's), none where it is off, nor trades without Sharesight; a value that is no schedule is an
		error."""
		self.assertEqual([job for job in jobs.system_jobs() if job.action == 'feed'], [])
		self.env(MCP_BIND='127.0.0.1:8770')
		found = {job.args[0]: job for job in jobs.system_jobs() if job.action == 'feed'}
		self.assertEqual(set(found), set(checks.CHECKS))
		catalog_keys = {'trades': 'trades', 'rating': 'rating', 'milestone': 'milestone',
			'premarket_us': 'price-premarket-us', **{c: 'price-' + c.replace('_', '-') for c in checks.CHECKS
			if c.startswith(('midsession', 'close'))}}
		by_key = {item.key: item for item in catalog.ITEMS}
		for check, key in catalog_keys.items():
			self.assertEqual(found[check].schedule.to_json(), by_key[key].schedule.to_json(), check)
		self.settings(timezone='Asia/Tokyo', feed_milestone='weekdays at 9am')
		found = {job.args[0]: job for job in jobs.system_jobs() if job.action == 'feed'}
		self.assertEqual(found['milestone'].schedule.to_json()['zone'], 'Asia/Tokyo') # no zone named: the setting's
		self.settings(feed_close_us='off', feed_rating='daily at 6am Sydney')
		found = {job.args[0]: job for job in jobs.system_jobs() if job.action == 'feed'}
		self.assertNotIn('close_us', found)
		self.assertEqual(found['rating'].schedule.to_json(), when.parse('daily at 6am Sydney', 'UTC').to_json())
		self.patch(sharesight, 'configured', lambda: False)
		self.assertNotIn('trades', {job.args[0] for job in jobs.system_jobs() if job.action == 'feed'})
		with self.assertRaises(config.ConfigError):
			config.setting_values({'feed_trades': 'whenever'})


@unittest.skipUnless(SDK, 'the MCP SDK is not installed (requirements-optional.txt)')
class FeedResource(McpCase):
	"""The event feed over MCP: finbot://feed, and an item's chart."""

	def session(self, work):
		"""Run work(client) in a client session, in memory: its result."""
		from mcp import Client

		async def go():
			"""Connect and work."""
			async with Client(mcp_server.server()) as client:
				return await work(client)
		return asyncio.run(go())

	def test_the_resource_and_a_chart(self):
		"""finbot://feed is listed and reads as the log's JSON; feed_chart gives an item's PNG, and an error for an
		item with none."""
		with_chart = feed.append('close', 'a mover', b'\x89PNG fake')
		plain = feed.append('trades', 'a trade')
		listed = self.session(lambda client: client.list_resources())
		self.assertEqual([str(resource.uri) for resource in listed.resources], [mcp_server.FEED_URI])
		read = self.session(lambda client: client.read_resource(mcp_server.FEED_URI))
		self.assertEqual([item['id'] for item in json.loads(read.contents[0].text)['items']],
			[with_chart['id'], plain['id']])
		got = self.session(lambda client: client.call_tool(mcp_server.CHART_TOOL, {'id': with_chart['id']}))
		self.assertEqual(base64.b64decode(got.content[0].data), b'\x89PNG fake')
		for missing in (plain['id'], '../../etc/passwd'):
			answer = self.session(lambda client: client.call_tool(mcp_server.CHART_TOOL, {'id': missing}))
			self.assertTrue(answer.is_error)


@unittest.skipUnless(SDK, 'the MCP SDK is not installed (requirements-optional.txt)')
class Http(FinbotCase):
	"""The HTTP app's checks: the bearer token and the Host."""

	def statuses(self, *requests):
		"""Pings to the app at PATH, each with its headers, through ASGI as uvicorn would make them, inside the app's
		lifespan (the SDK's session manager runs in it): the status each answer starts with."""
		app = mcp_server.http_app(mcp_server.server(), ['secret-1', 'secret-2'], ['127.0.0.1', 'localhost'])
		body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}).encode()

		async def post(headers):
			"""One request: its status."""
			sent = {'Host': '127.0.0.1', 'Accept': 'application/json, text/event-stream',
				'Content-Type': 'application/json', **headers}
			scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
				'scheme': 'http', 'path': mcp_server.PATH, 'raw_path': mcp_server.PATH.encode(), 'query_string': b'',
				'root_path': '', 'headers': [(k.lower().encode(), v.encode()) for k, v in sent.items()],
				'client': ('127.0.0.1', 5), 'server': ('127.0.0.1', 8770)}
			messages, statuses = [{'type': 'http.request', 'body': body, 'more_body': False}], []

			async def receive():
				"""The request, then a disconnect."""
				return messages.pop(0) if messages else {'type': 'http.disconnect'}

			async def send(message):
				"""Note the status."""
				if message['type'] == 'http.response.start':
					statuses.append(message['status'])
			await app(scope, receive, send)
			return statuses[0]

		async def go():
			"""Start the lifespan, send the requests, end it."""
			started, done = asyncio.Event(), asyncio.Event()
			steps = [{'type': 'lifespan.startup'}]

			async def receive():
				"""Start up, then wait for the requests to be done, then shut down."""
				if steps:
					return steps.pop(0)
				await done.wait()
				return {'type': 'lifespan.shutdown'}

			async def send(message):
				"""Note that it started."""
				if message['type'] == 'lifespan.startup.complete':
					started.set()
			life = asyncio.create_task(app({'type': 'lifespan', 'asgi': {'version': '3.0'}}, receive, send))
			await started.wait()
			out = [await post(headers) for headers in requests]
			done.set()
			await life
			return out
		return asyncio.run(go())

	def test_a_request_without_a_token_is_refused(self):
		"""No token, or a wrong one, is 401; the Host must be one allowed."""
		got = self.statuses({}, {'Authorization': 'Bearer nope'},
			{'Authorization': 'Bearer secret-2', 'Host': 'evil.example'}, {'Authorization': 'Bearer secret-1'})
		self.assertEqual(got[:3], [401, 401, 421])
		self.assertNotIn(got[3], (401, 421)) # past both checks: the SDK answers it

	def test_tokens(self):
		"""AUTH_TOKENS, comma-separated; unset, one made once and kept in DATA_DIR, private."""
		self.env(AUTH_TOKENS=' a, b ,,a ')
		self.assertEqual(mcp_server.tokens(), ['a', 'b', 'a'])
		self.env(AUTH_TOKENS='')
		first = mcp_server.tokens()
		self.assertEqual(mcp_server.tokens(), first)
		self.assertGreater(len(first[0]), 30)
		self.assertEqual(stat.S_IMODE(os.stat(state.path(mcp_server.TOKEN_FILE)).st_mode), 0o600)

	def test_ipv6_hosts(self):
		"""An unbracketed IPv6 address is a host with any port, as a bracketed one is."""
		settings = mcp_server.host_settings(['::1', '[fe80::1]', 'proxy:8443'])
		self.assertIn('::1:*', settings.allowed_hosts)
		self.assertIn('[fe80::1]:*', settings.allowed_hosts)
		self.assertNotIn('proxy:8443:*', settings.allowed_hosts)

	def test_hosts_and_bind(self):
		"""The Host names answered, and MCP_BIND read."""
		self.env(MCP_ALLOWED_HOSTS='finbot.example, ,proxy:8443', MCP_BIND='[::1]:8770')
		hosts = mcp_server.allowed_hosts()
		self.assertEqual(hosts[:2], ['127.0.0.1', 'localhost'])
		self.assertEqual(hosts[-2:], ['finbot.example', 'proxy:8443'])
		self.assertEqual(mcp_server.bind(), ('::1', 8770))
		self.env(MCP_BIND='8770')
		with self.assertRaises(ValueError):
			mcp_server.bind()


class Migrate(FinbotCase):
	"""util/migrate_signalbot.py: each chat's jobs as Signalbot's commands, and the state ready for the cutover."""
	NOW = datetime.datetime(2026, 12, 3, 1, 0, tzinfo=datetime.timezone.utc) # a Thursday

	def setUp(self):
		"""The offline fixtures, with Sharesight set up, and the tool imported from util/."""
		super().setUp()
		self.patch(sharesight, 'configured', lambda: True)
		sys.path.insert(0, os.path.join(ROOT, 'util'))
		self.addCleanup(sys.path.remove, os.path.join(ROOT, 'util'))
		import migrate_signalbot
		self.tool = migrate_signalbot

	def plan(self, chat, record, offline=True):
		"""What the tool says to type for a chat: (heading, in your DM, in the chat)."""
		return self.tool.plan(chat, record, self.NOW, offline)

	def test_a_group_with_the_defaults(self):
		"""A group's default jobs: its event reports are /stockalerts in the group, a kind it had off turned off again;
		its reports on a clock /schedule lines in your DM naming the group, each first run the job's next, earnings
		pinned, a reminder as its text."""
		closes = ['price-close-au', 'price-close-hk', 'price-close-uk', 'price-close-us']
		heading, in_dm, in_chat = self.plan('telegram:-1001234', {'off': closes})
		self.assertEqual(heading, 'telegram:-1001234 "<group name>"')
		self.assertEqual(in_chat, ['/stockalerts on', '/stockalerts close'])
		weekly = next(item for item in catalog.ITEMS if item.key == 'performance-weekly')
		first = weekly.schedule.next_after(self.NOW).astimezone(weekly.schedule.tz)
		self.assertIn(f'/schedule "/performance 1w" {first:%Y-%m-%d %H:%M} [Australia/Sydney] every sat <group name>',
			in_dm)
		self.assertIn('/schedule "/earnings" 2027-01-01 09:00 [Australia/Sydney] every month pin <group name>', in_dm)
		self.assertIn('/schedule "/movers top 90d" 2027-01-01 09:00 [Australia/Sydney] every quarter <group name>',
			in_dm)
		self.assertTrue(any(line.startswith('/schedule "🥳 Happy EOFY 🇦🇺') and 'every year' in line for line in in_dm))
		self.assertFalse(any(line.startswith(('/schedule "/trades', '/schedule "/movers close')) for line in in_dm))

	def test_each_command_runs_what_its_job_ran(self):
		"""Each job's command, read as a chat message, is the command its job ran, with the same arguments."""
		cases = {('performance', ('3m',)): ('performance', 90), ('movers', ('7',)): ('movers', 7),
			('compare', ('AAPL', 'MSFT', '1y')): ('price', 365)}
		for (action, args), (name, days) in cases.items():
			job = jobs.make_job(action, args, when.parse('weekly', 'UTC'))
			text, _ = self.tool.command_of(job)
			command, read = worker.read(text, '')
			self.assertEqual((command.names[0] if name != 'price' else 'price' if 'price' in command.names else None,
				read.days), (name, days), text)
		self.assertEqual(worker.read('/movers top 7d', '')[1].keyword, 'top')

	def test_what_a_chat_added(self):
		"""A chat's own jobs: a command's, a reminder keeping its {years since}, a repeat within hours with its note,
		a podcast followed with /rss add; one that is off is left out."""
		record = {'defaults': 'off', 'jobs': [
			{'action': 'compare', 'args': ['AAPL', '1y'], 'schedule': {'days': ['mon'], 'at': '08:00',
				'zone': 'Australia/Sydney'}, 'on': True},
			{'action': 'message', 'args': ['Coffee {years since 2020-03-01}'], 'schedule': {'days': 'weekdays',
				'every': 60, 'from': '09:00', 'to': '17:00', 'zone': 'Australia/Sydney'}, 'on': True},
			{'action': 'podcasts', 'args': ['https://example.com/feed.xml'], 'schedule': {'at': '07:00'}, 'on': True},
			{'action': 'shorts', 'args': [], 'schedule': {'at': '07:00'}, 'on': False}]}
		_, in_dm, in_chat = self.plan('telegram:-1001234', record)
		self.assertEqual(in_dm, ['/schedule "/price AAPL 1y" 2026-12-07 08:00 [Australia/Sydney] every mon'
			' <group name>', '/schedule "Coffee {years since 2020-03-01}" 2026-12-03 13:00 [Australia/Sydney] every 60'
			' minutes on weekdays <group name>',
			'# note: Signalbot has no hours of a day for a repeat: this runs all day'])
		self.assertEqual(in_chat, ['/rss add https://example.com/feed.xml'])

	def test_commands_by_the_name_that_says_what_they_do(self):
		"""A command a job ran by a name that says what it does keeps it (/buy, /peg), another name is its tool's
		(/buysell for buy&sell); a performance with no period gets the past_days setting's, movers ytd stays ytd."""
		weekly = when.parse('weekly', 'UTC')
		for action, args, text in (('buy', (), '/buy'), ('peg', (), '/peg'), ('buy&sell', (), '/buysell'),
				('compare', ('AAPL',), '/price AAPL'), ('performance', (), '/performance 28d'),
				('movers', ('ytd',), '/movers top ytd')):
			self.assertEqual(self.tool.command_of(jobs.make_job(action, args, weekly))[0], text, action)

	def test_schedules_signalbot_runs_otherwise(self):
		"""A span past Sunday keeps its days (sun-fri); a monthly job on day 31, and a repeat that doesn't divide a
		day, say how Signalbot runs them."""
		span = when.Schedule.from_json({'span': ['sun 18:00', 'fri 17:00'], 'every': 60, 'zone': 'UTC'})
		self.assertEqual(self.tool.repeat_of(span)[0], 'every 60 minutes on sun-fri')
		self.assertIn('last day', self.tool.repeat_of(when.Schedule.from_json({'days': {'day': 31}, 'at': '09:00'}))[1])
		self.assertIn('first run', self.tool.repeat_of(when.Schedule.from_json({'every': 100}))[1])
		week = when.Schedule.from_json({'span': ['mon 18:00', 'mon 08:00'], 'every': 60, 'zone': 'UTC'})
		self.assertEqual(self.tool.repeat_of(week)[0], 'every 60 minutes') # the whole week
		quarterly = when.Schedule.from_json({'days': {'day': 30, 'months': [3, 6, 9, 12]}, 'at': '09:00'})
		self.assertEqual(self.tool.repeat_of(quarterly), ('every quarter', '')) # every one of them has a 30th
		leap = when.Schedule.from_json({'days': {'day': 29, 'months': [2]}, 'at': '09:00'})
		self.assertIn('last day', self.tool.repeat_of(leap)[1])

	def test_names(self):
		"""A direct message's lines name no group; a group's name is asked of its network, <group name> where it
		can't be had."""
		record = {'defaults': 'off', 'on': ['shorts'], 'dm': True}
		heading, in_dm, _ = self.plan('telegram:555', record)
		self.assertEqual((heading, in_dm), ('telegram:555 (a direct message)',
			['/schedule "/shorts" 2026-12-05 09:00 [Australia/Sydney] every sat']))
		from lib import telegram_common
		self.env(TELEGRAM_BOT_TOKEN='1:x')
		self.patch(telegram_common, 'try_call', lambda method, **kwargs: {'title': '🏡 Family'})
		_, in_dm, _ = self.plan('telegram:-1001234', {'defaults': 'off', 'on': ['shorts']}, offline=False)
		self.assertTrue(in_dm[0].endswith(' 🏡 Family'), in_dm)
		self.patch(telegram_common, 'try_call', lambda method, **kwargs: None)
		self.assertEqual(self.tool.group_name('telegram:-1001234'), self.tool.NO_NAME)

	def test_apply(self):
		"""--apply merges every chat's watchlist into the MCP chat's and seeds the feed's records from every chat's, so
		its first check posts nothing told; a dry run changes nothing, and a second run has nothing to do."""
		for chat, tickers in (('telegram:-1', ['AAPL', 'BHP.AX']), ('slack:C1', ['TSLA', 'AAPL'])):
			for ticker in tickers:
				watchlist.add(chat, ticker)
		trades.run(mcp_transport.FeedBot('elsewhere'), days=None) # a chat told of the trades: its record
		state.save(rating.STATE_FILE, {'chats': {'telegram:-1': {'T1': ['buy', 1.5]}}})
		state.save(milestone.STATE_FILE, {'chats': {'telegram:-1': {'T1': {'all_time_high': 9, 'all_time_low': 2}},
			'slack:C1': {'T1': {'all_time_high': 12, 'all_time_low': 3}}}})
		said = []
		self.assertTrue(self.tool.apply(False, said.append))
		self.assertEqual(watchlist.tickers('mcp:owner'), [])
		self.assertTrue(self.tool.apply(True, said.append))
		self.assertEqual(watchlist.tickers('mcp:owner'), ['TSLA', 'AAPL', 'BHP.AX'])
		self.assertEqual(state.load_for('mcp:feed', rating.STATE_FILE, {}), {'T1': ['buy', 1.5]})
		self.assertEqual(state.load_for('mcp:feed', milestone.STATE_FILE, {}),
			{'T1': {'all_time_high': 12, 'all_time_low': 2}})
		checks.run(None, check='trades')
		self.assertEqual(json.loads(feed.document())['items'], [])
		self.assertFalse(self.tool.apply(True, said.append))


class SignalbotEntry(FinbotCase):
	"""util/signalbot_config.py's entry for Signalbot's MCP servers file."""

	def test_entry(self):
		"""A direct chat command per tool (but /jobs; /help as /finhelp), named commands with their tool's command
		fixed, /stock the fallback, /watchlist for admins and mods, the token from Signalbot's environment."""
		sys.path.insert(0, os.path.join(ROOT, 'util'))
		self.addCleanup(sys.path.remove, os.path.join(ROOT, 'util'))
		import signalbot_config
		server = signalbot_config.entry('http://h:1/mcp', 'finbot', 'TOKEN')['finbot']
		commands = server['chat_commands']
		tools = {name for name, *_ in mcp_server.tools()} - {mcp_server.MODEL_TOOL, mcp_server.PRESS_TOOL,
			mcp_server.CHART_TOOL}
		self.assertEqual({c['tool'] for c in commands.values()}, tools)
		self.assertNotIn('jobs', commands)
		self.assertEqual(commands['finhelp']['tool'], 'help')
		premarket = commands['premarket']
		self.assertEqual((premarket['tool'], premarket['args']), ('movers', {'command': 'premarket'}))
		self.assertTrue(commands['stock']['fallback'])
		self.assertEqual(server['feed'], {'resource': 'finbot://feed', 'command': 'stockalerts'})
		self.assertEqual((commands['ps']['tool'], commands['ps']['args']), ('ratio', {'command': 'ps'}))
		self.assertEqual(commands['stock']['aliases'], ['profile'])
		self.assertEqual(commands['watchlist']['allowed'], 'admins, mods')
		self.settings(admin_only=('ratio',))
		again = signalbot_config.entry('http://h:1/mcp', 'finbot', 'TOKEN')['finbot']['chat_commands']
		self.assertEqual((again['ratio']['allowed'], again['peg']['allowed']), ('admins, mods', 'admins, mods'))
		self.assertEqual(server['headers'], {'Authorization': 'Bearer ${TOKEN}'})
		self.assertEqual(server['allowed_tools'], [mcp_server.MODEL_TOOL])
		for name, command in commands.items():
			self.assertTrue(worker.SLASH_NAME.fullmatch(name), name)
			self.assertTrue(command['help'].startswith('/') or name == 'finhelp', name)
			for named in [command.get('args', {}).get('command'), *command.get('aliases', ())]:
				if named:
					self.assertIn(named, mcp_server.names_of(command['tool']))


class WithoutTheSdk(FinbotCase):
	"""finbot with MCP_BIND unset never starts the server; set, without the SDK, it logs why and carries on."""

	def test_start(self):
		"""start() starts no thread where MCP_BIND is unset."""
		with mock.patch('threading.Thread') as thread:
			mcp_server.start()
		thread.assert_not_called()

	@unittest.skipUnless(SDK, 'the MCP SDK is not installed (requirements-optional.txt)')
	def test_serve_on_a_port_taken(self):
		"""uvicorn's exit when it can't start is logged as an error, and serve() returns."""
		import socket
		with socket.socket() as taken:
			taken.bind(('127.0.0.1', 0))
			taken.listen()
			self.env(MCP_BIND=f"127.0.0.1:{taken.getsockname()[1]}", AUTH_TOKENS='t')
			with mock.patch.object(mcp_server.log, 'error') as error:
				mcp_server.serve()
		self.assertIn('is 127.0.0.1:', error.call_args[0][0])

	def test_serve_without_the_sdk(self):
		"""serve() with the SDK unimportable logs an error and returns."""
		self.env(MCP_BIND='127.0.0.1:0')
		with mock.patch.dict('sys.modules', {'uvicorn': None}), mock.patch.object(mcp_server.log, 'error') as error:
			mcp_server.serve()
		self.assertIn("isn't installed", error.call_args[0][0])


if __name__ == '__main__':
	unittest.main()
