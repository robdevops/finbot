"""The Discord bot: interactions and messages read as the other networks' updates, the interactions endpoint and its
signatures, REST calls and their rate limits, messages with charts and buttons, slash commands from the command table,
and the gateway over a WebSocket."""
import contextlib, io, json, sys, types, unittest
from tests.common import *
from lib import catalog, discord_websocket, jobs, pull

try:
	from nacl.signing import SigningKey
except ImportError: # PyNaCl is optional: only Discord's http mode needs it
	SigningKey = None


def interaction(kind, **fields):
	"""An interaction of this type in channel 77, from Rob in a server (fields replace the defaults)."""
	return {'id': '900', 'application_id': '42', 'token': 'tok', 'type': kind, 'channel_id': '77',
		'member': {'user': {'id': '5', 'username': 'rob', 'global_name': 'Rob'}}, **fields}


COMMAND = interaction(2, data={'name': 'movers', 'options': [{'name': 'arguments', 'type': 3, 'value': '5 7d'}]})
TYPING = interaction(4, id='902', data={'name': 'movers', 'options': [{'name': 'arguments', 'type': 3, 'value': '5 7',
	'focused': True}]}) # /movers, its arguments being typed
PRESS = interaction(3, id='901', data={'custom_id': 'c|c|y|T1', 'component_type': 2}, message={'id': '333'})
MESSAGE = {'id': '700', 'channel_id': '77', 'guild_id': '1', 'author': {'id': '5', 'username': 'rob'},
	'content': '<@99> movers 7d'} # in a server's channel


class Now:
	"""threading.Thread that runs its target at start(), so that a test needs no waiting."""
	def __init__(self, target, args=(), daemon=None):
		"""The target and its arguments."""
		self.target, self.args = target, args

	def start(self):
		"""Run the target now."""
		self.target(*self.args)


class Reading(FinbotCase):
	"""An interaction reads the same however it arrives; a gateway message reads as Slack's do."""

	def setUp(self):
		"""The bot's user id is 99."""
		super().setUp()
		self.patch(discord_common.READER, 'bot_id', '99')

	def test_a_slash_command_is_the_message_it_stands_for(self):
		"""/movers with its arguments is the message '/movers 5 7d', answered through its interaction; in a DM (no
		member, no server) the person is the interaction's user, and the message says it is a DM."""
		expected = inbound.Message('discord', '77', '<@5>', '/movers 5 7d', '@99', '', '42/tok', dm=False,
			ids=('5',))
		self.assertEqual(discord_common.READER.parse(COMMAND), expected)
		dm = {k: v for k, v in COMMAND.items() if k != 'member'} | {'user': {'id': '5', 'username': 'rob'}}
		self.assertEqual(discord_common.READER.parse(dm), dataclasses.replace(expected, dm=True))
		self.assertEqual(discord_common.READER.parse({**COMMAND, 'data': {'name': 'beta'}}).text, '/beta')

	def test_a_press_is_a_press_of_its_message(self):
		"""A button pressed is a Press of its message, its custom_id the button's data."""
		self.assertEqual(discord_common.READER.parse(PRESS),
			inbound.Press('discord', '901', '77', '333', 'c|c|y|T1', '<@5>', '42/tok', ids=('5',)))

	def test_a_message_by_a_person_reads_with_its_mentions_as_slacks(self):
		"""A gateway message's mentions read as @id, so that '@bot movers 7d' calls .movers; one by a bot or a webhook
		(this bot's replies included) is not answered. One from no server is a DM."""
		message = discord_common.READER.parse(MESSAGE)
		self.assertEqual(message, inbound.Message('discord', '77', '<@5>', '@99 movers 7d', '@99', '700',
			dm=False, ids=('5',)))
		self.assertTrue(discord_common.READER.parse({k: v for k, v in MESSAGE.items() if k != 'guild_id'}).dm)
		command, args = worker.read(message.text, message.bot_name)
		self.assertEqual((command.names[0], args.days), ('movers', 7))
		for other in ({**MESSAGE, 'author': {'id': '99', 'bot': True}}, {**MESSAGE, 'webhook_id': '1'}):
			self.assertIs(discord_common.READER.parse(other), inbound.OK)

	def test_the_endpoints_check_and_other_interactions(self):
		"""A PING gets its PONG at once; an interaction of another kind is not taken."""
		self.assertEqual(json.loads(discord_common.READER.parse(interaction(1)).body), {'type': 1})
		self.assertIs(discord_common.READER.parse(interaction(5)), inbound.UNSUPPORTED)

	def test_an_interaction_is_answered_before_its_work_starts(self):
		"""A slash command is answered "thinking…" and a press with nothing to see, and the work waits in the answer
		until whoever delivers it starts it; a gateway message needs no answer, and its work starts at once."""
		taken = []
		self.patch(worker, 'process_request', taken.append)
		self.patch(worker, 'process_callback', taken.append)
		answer = bot.take(discord_common.READER, COMMAND)
		self.assertEqual(json.loads(answer.body), {'type': 5})
		self.join_workers()
		self.assertEqual(taken, [])
		answer.then()
		self.assertEqual(json.loads(bot.take(discord_common.READER, PRESS).body), {'type': 6})
		self.assertIs(bot.take(discord_common.READER, MESSAGE), inbound.OK)
		self.join_workers()
		self.assertEqual([event.text if isinstance(event, inbound.Message) else event.data for event in taken],
			['/movers 5 7d', '@99 movers 7d'])


@unittest.skipUnless(SigningKey, 'PyNaCl is not installed')
class Endpoint(FinbotCase):
	"""Discord's interactions endpoint: each request signed with the app's key; a bad signature gets the 401 Discord
	looks for."""

	def setUp(self):
		"""Discord in http mode, with a key of the test's own."""
		super().setUp()
		self.key = SigningKey.generate()
		self.env(DISCORD_BOT_TOKEN='x', DISCORD_OUTGOING_WEBHOOK='https://example.com/discord',
			DISCORD_PUBLIC_KEY=self.key.verify_key.encode().hex())
		self.taken = []
		self.patch(worker, 'process_request', self.taken.append)
		self.patch(worker, 'process_callback', self.taken.append)

	def post(self, update, signature=None, timestamp='1700000000'):
		"""Post an interaction to the endpoint, signed unless a signature is given: (status, answer, body object)."""
		body = json.dumps(update).encode()
		if signature is None:
			signature = self.key.sign(timestamp.encode() + body).signature.hex()
		status = []
		with contextlib.redirect_stderr(io.StringIO()):
			out = bot.main(wsgi_environ('/discord', body, HTTP_X_SIGNATURE_ED25519=signature,
				HTTP_X_SIGNATURE_TIMESTAMP=timestamp), lambda s, *a: status.append(s))
		return status[0], b''.join(out), out

	def test_a_refused_interaction_keeps_its_token_out_of_the_log(self):
		"""An interaction whose signature fails is logged without its token, which answers it for 15 minutes."""
		body = json.dumps(interaction(1, token='secret-token')).encode()
		with contextlib.redirect_stderr(io.StringIO()) as log:
			bot.main(wsgi_environ('/discord', body, HTTP_X_SIGNATURE_ED25519='00' * 64,
				HTTP_X_SIGNATURE_TIMESTAMP='1700000000'), lambda *a: None)
		self.assertEqual(('secret-token' in log.getvalue(), 'Discord signature incorrect' in log.getvalue()),
			(False, True))

	def test_a_signed_check_gets_its_pong(self):
		"""Discord's check of the URL, signed, gets its PONG."""
		status, answer, _ = self.post(interaction(1))
		self.assertEqual((status, json.loads(answer)), ('200 OK', {'type': 1}))

	def test_a_bad_or_missing_signature_gets_401(self):
		"""A request signed with another key, or with no signature, is refused with a 401 and taken no further."""
		other = SigningKey.generate().sign(b'1700000000' + json.dumps(COMMAND).encode()).signature.hex()
		self.assertEqual(self.post(COMMAND, signature=other)[0], '401 Unauthorized')
		self.assertEqual(self.post(COMMAND, signature='')[0], '401 Unauthorized')
		self.join_workers()
		self.assertEqual(self.taken, [])

	def test_arguments_being_typed_get_their_suggestions_at_once(self):
		"""While a slash command's arguments are typed, Discord asks what to suggest: the answer is the suggestions
		(type 8), at once, and no work starts."""
		status, answer, _ = self.post(TYPING)
		self.join_workers()
		self.assertEqual((status, json.loads(answer)), ('200 OK', {'type': 8, 'data': {'choices': [
			{'name': '5 7d', 'value': '5 7d'}]}}))
		self.assertEqual(self.taken, [])

	def test_the_work_starts_once_discord_has_its_answer(self):
		"""A slash command is answered "thinking…" (a press, nothing to see); the work starts only once the server has
		sent that answer, which it says by closing the body."""
		status, answer, out = self.post(COMMAND)
		self.assertEqual((status, json.loads(answer)), ('200 OK', {'type': 5}))
		self.join_workers()
		self.assertEqual(self.taken, [])
		out.close()
		self.join_workers()
		self.assertEqual([message.text for message in self.taken], ['/movers 5 7d'])
		self.assertEqual(json.loads(self.post(PRESS)[1]), {'type': 6})


class Sending(FinbotCase):
	"""DiscordBot: what each message, chart, edit and typing notice sends, and the rate limits waited out."""

	def setUp(self):
		"""The bot token set, and Discord's API answered from self.answers (else 200 and a message)."""
		super().setUp()
		self.env(DISCORD_BOT_TOKEN='x')
		self.calls, self.answers = [], []
		def request(method, url, **kwargs):
			"""Note the call, and give the next answer."""
			self.calls.append((method, url.removeprefix(discord_common.API), kwargs))
			return self.answers.pop(0) if self.answers else Resp({'id': '1'})
		self.patch(net, 'request', request)
		self.patch(transports.Transport, 'text', REAL_TEXT)
		self.patch(transports.Transport, 'chart', REAL_CHART)

	def test_a_message_has_no_previews_or_pings_and_its_buttons_in_rows_of_five(self):
		"""A message suppresses link previews and pings nobody; its buttons go in rows of five, the one shown now
		blurple, a row that fits stays a row, and past five rows they are left out."""
		row = [buttons.Button(f'B{i}', f'c|c|w|{i}', active=i == 0) for i in range(12)]
		with contextlib.redirect_stderr(io.StringIO()):
			discord_common.DiscordBot('77').text(['hello'], [row[:7], row[7:]])
		method, path, kwargs = self.calls[0]
		self.assertEqual((method, path), ('POST', '/channels/77/messages'))
		payload = kwargs['json']
		self.assertEqual((payload['content'], payload['flags'], payload['allowed_mentions']), ('hello', 4 | 4096,
			{'parse': []})) # no previews, and silent
		self.assertEqual([len(r['components']) for r in payload['components']], [5, 2, 5])
		self.assertEqual([b['style'] for b in payload['components'][0]['components']], [1, 2, 2, 2, 2])
		self.assertEqual(len(discord_common.components([[buttons.Button('x', 'y')] * 30])), 5)
		self.assertEqual([len(r['components']) for r in discord_common.components([[buttons.Button('x', 'y')] * 5,
			[buttons.Button('x', 'y')] * 2])], [5, 2])

	def test_a_chart_is_attached_to_its_report(self):
		"""A chart goes as an attachment of the message that carries the report and the buttons."""
		with contextlib.redirect_stderr(io.StringIO()):
			discord_common.DiscordBot('77').chart(io.BytesIO(b'png'), 'caption', [[buttons.Button('7D', 'c|c|w|T1')]])
		method, path, kwargs = self.calls[0]
		payload = json.loads(kwargs['data']['payload_json'])
		self.assertEqual((method, path, payload['content'], payload['attachments']), ('POST', '/channels/77/messages',
			'caption', [{'id': 0, 'filename': 'chart.png'}]))
		self.assertEqual(kwargs['files']['files[0]'], ('chart.png', b'png', 'image/png'))
		self.assertEqual(payload['components'][0]['components'][0]['custom_id'], 'c|c|w|T1')

	def test_a_slash_commands_answer_replaces_its_thinking_and_the_rest_follow_up(self):
		"""A slash command's first message replaces Discord's "thinking…", through its interaction, and the rest
		follow it up, silent (an edit can't be); there is no typing notice besides."""
		chat = discord_common.DiscordBot('77', interaction='42/tok')
		self.assertFalse(chat.shows_typing)
		with contextlib.redirect_stderr(io.StringIO()):
			chat.text(['x' * 1500, 'y' * 1500])
		self.assertEqual([(m, p) for m, p, _ in self.calls], [('PATCH', '/webhooks/42/tok/messages/@original'),
			('POST', '/webhooks/42/tok')])
		self.assertEqual([kwargs['json']['flags'] for _, _, kwargs in self.calls], [4, 4 | 4096]) # a follow-up silent
		chat.typing_done()
		self.assertEqual(len(self.calls), 2) # answered: nothing to delete

	def test_a_slash_command_that_says_nothing_has_its_thinking_deleted(self):
		"""A slash command over without a word, or one that reads as no command, has its "thinking…" deleted, or it
		would show for 15 minutes."""
		discord_common.DiscordBot('77', interaction='42/tok').typing_done()
		worker.process_request(inbound.Message('discord', '77', '<@5>', '/nothing@else', '@99', '', '42/t2'))
		self.assertEqual([(m, p) for m, p, _ in self.calls], [('DELETE', '/webhooks/42/tok/messages/@original'),
			('DELETE', '/webhooks/42/t2/messages/@original')])

	def test_a_press_edits_its_message_through_its_interaction(self):
		"""A press edits its message through its own interaction (a message that answered a slash command can be
		edited only so); a new message about it goes into the channel."""
		chat = discord_common.DiscordBot('77', interaction='42/tok', pressed=True)
		chat.edit_chart('333', io.BytesIO(b'png'), 'caption', [[buttons.Button('1Y', 'c|c|y|T1', True)]])
		chat.edit_text('333', 'list', [])
		with contextlib.redirect_stderr(io.StringIO()):
			chat.text(['Too few prices'])
		self.assertEqual([(m, p) for m, p, _ in self.calls], [('PATCH', '/webhooks/42/tok/messages/@original'),
			('PATCH', '/webhooks/42/tok/messages/@original'), ('POST', '/channels/77/messages')])
		self.assertEqual(json.loads(self.calls[0][2]['data']['payload_json'])['attachments'],
			[{'id': 0, 'filename': 'chart.png'}])
		self.assertEqual(self.calls[1][2]['json'], {'content': 'list', 'components': []})

	def test_a_press_can_change_its_buttons_alone(self):
		"""A press that changes only the buttons edits its message's components alone, through its interaction: an
		edit that names neither the text nor the chart keeps both, and nothing is uploaded. A refusal is False."""
		chat = discord_common.DiscordBot('77', interaction='42/tok', pressed=True)
		self.assertTrue(chat.edit_buttons('333', [[buttons.Button('7D', 'k|c|0|w|0|0|m0|ab12', True)]]))
		(method, path, kwargs), = self.calls
		self.assertEqual((method, path, kwargs['json']), ('PATCH', '/webhooks/42/tok/messages/@original', {'components':
			[{'type': 1, 'components': [{'type': 2, 'style': 1, 'label': '7D', 'custom_id': 'k|c|0|w|0|0|m0|ab12'}]}]}))
		self.answers.append(Resp({'message': 'Unknown Message', 'code': 10008}, 404))
		with contextlib.redirect_stderr(io.StringIO()):
			self.assertFalse(chat.edit_buttons('333', []))

	def test_a_command_in_a_message_shows_typing(self):
		"""A command in a message (the gateway's) shows "typing…" in its channel, which lasts 10 seconds (POST
		/typing): it is sent again sooner, so that it shows the whole time the command works."""
		chat = discord_common.DiscordBot('77', '700')
		self.assertTrue(chat.shows_typing)
		chat.typing()
		self.assertEqual(self.calls[0][:2], ('POST', '/channels/77/typing'))
		self.assertLess(chat.TYPING[1], 10)

	def test_an_interaction_discord_has_not_registered_yet_is_tried_again(self):
		"""An answer 'Unknown Webhook' (10015) on an interaction's webhook, as when the edit follows the interaction's
		answer too closely, is tried again after short waits, and raises when it persists; other 404s raise at once."""
		slept = []
		self.patch(discord_common.time, 'sleep', slept.append)
		path = '/webhooks/42/tok/messages/@original'
		self.answers += [Resp({'message': 'Unknown Webhook', 'code': 10015}, 404)] * 2 + [Resp({'id': '5'})]
		with contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual(discord_common.call('PATCH', path), {'id': '5'})
		self.assertEqual((slept, len(self.calls)), ([0.5, 1], 3))
		slept.clear()
		self.answers += [Resp({'message': 'Unknown Webhook', 'code': 10015}, 404)] * 4
		with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, '10015'):
			discord_common.call('PATCH', path)
		self.assertEqual(slept, [0.5, 1, 2])
		slept.clear()
		self.answers.append(Resp({'message': 'Unknown Message', 'code': 10008}, 404))
		with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, '10008'):
			discord_common.call('PATCH', path)
		self.assertEqual(slept, [])

	def test_each_request_names_finbot_as_discord_asks(self):
		"""Each request carries the bot token, and the User-Agent that Discord asks of a bot: DiscordBot, its URL and
		its version (finbot's commit)."""
		self.patch(config, 'git_version', lambda checkout=None: '0123456')
		discord_common.call('GET', '/users/@me')
		self.assertEqual(self.calls[0][2]['headers'], {'Authorization': 'Bot x',
			'User-Agent': 'DiscordBot (https://github.com/robdevops/finbot, 0123456)'})

	def test_rate_limits_are_waited_out_and_refusals_raise(self):
		"""A 429 waits as long as Discord asks (net.RATE_LIMIT_WAIT at most), then tries once more; a refusal raises
		with Discord's reason; the token in an interaction's path is never logged."""
		slept = []
		self.patch(net.time, 'sleep', slept.append)
		self.answers += [Resp({'retry_after': 0.25}, 429), Resp({'id': '5'})]
		with contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual(discord_common.call('GET', '/users/@me'), {'id': '5'})
		self.assertEqual(slept, [0.25])
		self.answers += [Resp({'retry_after': 99}, 429)] * 2
		with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(net.RateLimited, '429'):
			discord_common.call('GET', '/users/@me')
		self.assertEqual(slept, [0.25, net.RATE_LIMIT_WAIT])
		self.answers.append(Resp({'message': 'Missing Access', 'code': 50001}, 403))
		err = io.StringIO()
		with contextlib.redirect_stderr(err):
			self.assertIsNone(discord_common.try_call('PATCH', '/webhooks/42/s3cret-token/messages/@original'))
		self.assertIn('403 Missing Access (50001)', err.getvalue())
		self.assertNotIn('s3cret-token', err.getvalue())

	def test_a_jobs_reports_go_to_its_channel_with_their_buttons(self):
		"""A Discord channel's job posts there as the bot, charts and buttons and all."""
		chat = delivery.chat('discord:77', scheduled=True)
		self.assertEqual((type(chat).__name__, chat.where, chat.key), ('DiscordBot', '77', 'discord:77'))
		self.assertTrue(chat.takes_charts and chat.scheduled)


class Commands(FinbotCase):
	"""The slash commands, one per .help line, from the command table, as every network registers them."""

	def test_each_help_line_is_a_slash_command_that_reads_as_its_command(self):
		"""Each .help line has a slash command, named as a slash command may be (a multi-word name is joined), and
		/help and /stock besides, and none for a command's other names (/profile, /job); each reads as its command, its
		arguments where it takes any."""
		commands = worker.slash_commands()
		names = [name for name, _, _, _ in commands]
		self.assertEqual(len(names), len(set(names)))
		for expected in ('help', 'earnings', 'buysell', 'ratio', 'stock',
				'jobs', 'price', 'movers'):
			self.assertIn(expected, names)
		gone = {'profile', 'job', 'session', 'premarket', 'pie', 'plan', 'buy', 'sell', 'dividend'}
		self.assertFalse(gone & set(names))
		for name, description, arguments, _ in commands:
			with self.subTest(name=name):
				self.assertRegex(name, r'^[a-z0-9_-]{1,32}$')
				self.assertTrue(0 < len(description) <= 100)
				command, args = worker.read(f'/{name} {arguments}'.strip(), BOT)
				self.assertIsNotNone(command)
				self.assertEqual(command.handler, (worker.COMMANDS[0] if name == 'help' else command).handler)
		arguments = dict((n, a) for n, _, a, _ in commands)
		self.assertEqual([arguments[name] for name in ('price', 'movers', 'beta')],
			['[SYMBOL ... up to 8] [period]', '[percent|top|bottom|session|premarket] [period] [all]', ''])
		self.assertNotIn('compare', arguments) # a name typed, as history is

	def test_stock_and_profile_are_the_profile_command(self):
		""".stock SYMBOL and /profile SYMBOL are .SYMBOL; without a symbol, the usage."""
		self.assertEqual(self.command('.stock T1'), self.command('.T1'))
		self.assertEqual(self.command('/profile T1'), self.command('.T1'))
		self.assertEqual(self.command('.stock'), [('text', ['Usage: /SYMBOL', 'Usage: /stock SYMBOL'])])

	def test_a_command_with_words_to_suggest_asks_for_suggestions(self):
		"""The arguments of a command with words to suggest ask Discord for suggestions as they are typed; none
		of the free-text ones, and a command without arguments has none."""
		commands = (discord_common.command(*each) for each in worker.slash_commands())
		registered = {entry['name']: entry for entry in commands}
		for name, completes in (('price', True), ('movers', True), ('stock', True), ('jobs', True),
				('performance', True), ('treemap', True)):
			with self.subTest(name=name):
				self.assertEqual(registered[name]['options'][0]['autocomplete'], completes)
		self.assertEqual(registered['beta']['options'], [])

	def test_registering_replaces_the_commands_only_when_they_differ(self):
		"""Starting puts the commands only when Discord's differ from them, and notes the bot's user id."""
		wanted = [discord_common.command('price', 'price [period]', '[period]')]
		calls = []
		def call(method, path, **kwargs):
			"""Answer as Discord would, the commands as registered now."""
			calls.append((method, path))
			return {'/applications/@me': {'id': '42'}, '/users/@me': {'id': '99'}}.get(path, registered)
		self.patch(discord_common, 'call', call)
		self.patch(discord_common.READER, 'bot_id', None)
		registered = [{**wanted[0], 'id': '1', 'version': '2', 'application_id': '42'}]
		discord_common.start([('price', 'price [period]', '[period]')])
		self.assertEqual(discord_common.READER.bot_id, '99')
		self.assertNotIn(('PUT', '/applications/42/commands'), calls)
		registered = []
		with contextlib.redirect_stderr(io.StringIO()):
			discord_common.start([('price', 'price [period]', '[period]')])
		self.assertIn(('PUT', '/applications/42/commands'), calls)

	def test_help_on_discord_lists_the_slash_commands(self):
		""".help on Discord lists each command as its slash command, which works in both modes; the messages that also
		work are given only over the gateway."""
		self.patch(discord_common.READER, 'bot_id', '99')
		sent = []
		self.patch(transports.Transport, 'text', lambda dest, lines, buttons=None: sent.append(lines) or [])
		message = inbound.Message('discord', '77', '<@5>', '/help', '@99', '', '42/tok')
		worker.process_request(message)
		self.assertIn('/ratio [SYMBOL] [forward|current|peg|sales] [top|bottom|negative|reverse] [all]', sent[0])
		self.assertIn('/stock SYMBOL', sent[0])
		self.assertIn('.price, or <@99> price', sent[0])
		self.env(DISCORD_OUTGOING_WEBHOOK='https://example.com/discord')
		worker.process_request(message)
		self.assertNotIn('.price, or <@99> price', sent[1])


class Suggestions(FinbotCase):
	"""What a slash command suggests while its arguments are typed (Discord's autocomplete): the command table's words,
	the chat's watchlist and the cached holdings, this chat's jobs and the reports; never a request."""

	def setUp(self):
		"""Two portfolios cached, BHP and NVDA held; MSFT watched in channel 77, TSLA in 88; any request fails."""
		super().setUp()
		cache.write(sharesight.PORTFOLIOS_CACHE, {'portfolios': [{'name': 'Rob', 'id': 1},
			{'name': 'Jo Smith', 'id': 2}]})
		held = [{'instrument': {'code': code, 'market_code': market}} for code, market in (('BHP', 'ASX'),
			('NVDA', 'NASDAQ'))]
		cache.write(sharesight.performance_cache_file(1, 0), {'report': {'holdings': held}})
		watchlist.add('discord:77', 'MSFT')
		watchlist.add('discord:88', 'TSLA')
		def no_request(*args, **kwargs):
			"""A request, which suggestions must never make."""
			raise AssertionError('a suggestion made a request')
		for module, name in ((sharesight, '_api'), (yahoo, 'fetch'), (yahoo, 'fetch_detail'), (net, 'post')):
			self.patch(module, name, no_request)

	def values(self, text, chat='discord:77'):
		"""The values suggested for the text typed so far, in a chat."""
		return [value for _, value in worker.suggest(chat, text)]

	def test_keywords_periods_portfolios_and_tickers(self):
		"""A command suggests its keywords and periods until it has one, its portfolios, and tickers: the chat's
		watchlist (not another chat's) and the holdings; the word being typed matches in any case."""
		periods = ['1d', '7d', '1m', '3m', '6m', 'ytd', '1y', '5y', '10y']
		self.assertEqual(self.values('/movers '), ['top', 'bottom', *periods])
		self.assertEqual(self.values('/movers 5 7'), ['5 7d'])
		self.assertEqual(self.values('/movers B'), ['bottom'])
		self.assertEqual(self.values('/movers 7d t'), ['7d top'])
		self.assertEqual(self.values('/movers 7d 1'), []) # a period given: none again
		self.assertEqual(self.values('/price '), [*periods, 'BHP.AX', 'MSFT', 'NVDA'])
		self.assertEqual(self.values('/price B'), ['BHP.AX'])
		self.assertEqual(self.values('/pe n'), ['negative', 'NVDA'])
		self.assertEqual(self.values('/price MSFT n'), ['MSFT NVDA'])
		self.assertEqual(self.values('/stock '), ['BHP.AX', 'MSFT', 'NVDA'])
		self.assertEqual(self.values('/stock ', chat='discord:88'), ['BHP.AX', 'NVDA', 'TSLA'])
		self.assertEqual(self.values('/performance 7d '), ['7d Rob', '7d Jo Smith'])
		self.assertEqual(self.values('/treemap '),
			['sector', 'industry', 'country', 'currency', 'market', 'Rob', 'Jo Smith'])

	def test_the_jobs_subcommands_numbers_and_reports(self):
		"""/jobs suggests its subcommands; after run or remove this chat's job numbers, each shown with its name (after
		enable, those of the jobs that are off; after disable, those on); after add, the reports a chat can schedule,
		each shown with what it takes; then what the report takes, and the words of a schedule."""
		self.patch(jobs, 'SYSTEM', ())
		self.patch(catalog, 'ITEMS', (catalog.Item('rating', 'rating', 'rating', (), catalog.at('daily')),))
		state.save(jobs.JOBS_FILE, {'discord:77': {'jobs': [
			{'action': 'trades', 'args': [], 'schedule': {'days': 'weekdays', 'every': 20, 'zone': 'UTC'}, 'on': True},
			{'action': 'shorts', 'args': [], 'schedule': {'at': '22:00', 'zone': 'UTC'}, 'on': False}]}})
		scheduler = jobs.Scheduler()
		with contextlib.redirect_stderr(io.StringIO()):
			scheduler.load()
		self.patch(jobs, 'current', scheduler)
		self.assertEqual(self.values('/jobs '), ['add', 'delete', 'enable', 'disable', 'run', 'upcoming', 'system'])
		self.assertEqual(self.values('/job E'), ['enable'])
		self.assertEqual(worker.suggest('discord:77', '/jobs run '), [('run 1: rating', 'run 1'),
			('run 2: shorts', 'run 2'), ('run 3: trades', 'run 3')])
		self.assertEqual(self.values('/jobs remove '), ['remove 1', 'remove 2', 'remove 3'])
		self.assertEqual(self.values('/jobs enable '), ['enable 2']) # shorts is off
		self.assertEqual(self.values('/jobs disable '), ['disable 1', 'disable 3'])
		self.assertEqual(self.values('/jobs run ', chat='discord:88'), [])
		reports = worker.suggest('discord:77', '/jobs add ')
		self.assertIn(('add movers midsession|interday|premarket|close|PERIOD', 'add movers'), reports)
		self.assertIn(('add message "TEXT"', 'add message'), reports)
		self.assertFalse(any(name in value for _, value in reports for name in jobs.SYSTEM_ACTIONS))
		self.assertEqual(self.values('/jobs add movers m'), ['add movers midsession', 'add movers monthly'])
		self.assertEqual(self.values('/jobs add movers weekly a'), ['add movers weekly annual', 'add movers weekly at'])
		self.assertEqual(self.values('/jobs add nothere '), [])
		self.assertEqual(self.values('/jobs add yahoo_warm '), [])

	def test_at_most_25_each_of_100_characters_and_a_failure_suggests_nothing(self):
		"""Discord takes 25 suggestions at most, each up to 100 characters; a failure suggests nothing, and is
		logged."""
		for ticker in TICKERS:
			watchlist.add('discord:77', ticker)
		self.assertEqual(len(self.values('/price ')), 25)
		self.assertEqual(self.values('/price ' + 'LONGTICKER ' * 9), [])
		self.patch(worker, 'argument_words', mock.Mock(side_effect=RuntimeError('broken')))
		with contextlib.redirect_stderr(io.StringIO()) as log:
			self.assertEqual(self.values('/price '), [])
		self.assertIn('suggest: /price ', log.getvalue())


class FakeGatewaySocket:
	"""A gateway connection that gives the messages it was made with (a dict as its JSON, None as a wait that is over,
	an exception raised), notes the waits it is given, what is sent and its close code."""

	def __init__(self, messages, log):
		"""messages: what receive() gives in turn; log: a list to note what is sent in."""
		self.messages, self.log, self.waits = list(messages), log, []

	def receive(self, timeout):
		"""The next message; when there are none left, the socket fails."""
		self.waits.append(timeout)
		if not self.messages:
			raise ConnectionError('the test socket has no more')
		message = self.messages.pop(0)
		if isinstance(message, Exception):
			raise message
		return json.dumps(message) if isinstance(message, dict) else message

	def send(self, text):
		"""Note what is sent."""
		self.log.append(('send', json.loads(text)))

	def close(self, code=1000):
		"""Note the close code."""
		self.log.append(('close', code))


HELLO = {'op': 10, 'd': {'heartbeat_interval': 41250}}
READY = {'op': 0, 't': 'READY', 's': 1, 'd': {'session_id': 'S1', 'resume_gateway_url': 'wss://resume.example.com'}}
IDENTIFY = {'op': 2, 'd': {'token': 'x', 'intents': 1 << 9 | 1 << 12 | 1 << 15,
	'properties': {'os': sys.platform, 'browser': 'finbot', 'device': 'finbot'}}}


class Gateway(FinbotCase):
	"""The gateway over a WebSocket: Hello, IDENTIFY or RESUME, the heartbeat and its ACK, the events finbot takes read
	as the endpoint's, an interaction answered over REST, and what each way a connection ends leads to."""

	def setUp(self):
		"""Discord in pull mode, its REST calls noted (GET /gateway/bot answers a URL), threads that run at once, and no
		jitter: the first heartbeat comes half an interval in."""
		super().setUp()
		self.env(DISCORD_BOT_TOKEN='x', DISCORD_OUTGOING_WEBHOOK='')
		self.patch(discord_websocket, 'threading', types.SimpleNamespace(Thread=Now)) # the listener's threads only
		self.patch(discord_websocket.random, 'random', lambda: 0.5)
		self.patch(discord_websocket.random, 'uniform', lambda a, b: 3.0)
		self.calls, self.log, self.sockets = [], [], []
		def call(method, path, **kwargs):
			"""Note a REST call; the gateway's URL for GET /gateway/bot."""
			self.calls.append((method, path, kwargs))
			if path == '/gateway/bot':
				return {'url': 'wss://gateway.discord.gg', 'session_start_limit': {'remaining': 999,
					'reset_after': 3600000}}
		self.patch(discord_common, 'call', call)

	def gateway(self, *connections):
		"""A DiscordGateway whose connections, one a poll, give these lists of messages in turn."""
		listener = discord_websocket.DiscordGateway()
		def connect(url):
			"""The next connection, its URL noted."""
			self.log.append(('connect', url))
			self.sockets.append(FakeGatewaySocket(connections[len(self.sockets)], self.log))
			return self.sockets[-1]
		self.patch(listener, 'connect', connect)
		return listener

	def test_identified_beating_and_taking_messages_and_interactions(self):
		"""Hello's heartbeat interval sets the beat (the first after a random part of it); IDENTIFY gives the token and
		intents; READY's session is kept and ends the failures in a row; MESSAGE_CREATE and INTERACTION_CREATE go to
		take, an interaction's answer to its callback before its work starts, and the rest stays out; each beat sends
		the last sequence number; a reconnect asked for (op 7) closes the socket, keeping the session, for at once."""
		taken, order = [], []
		def take(network, update):
			"""Note the update; answer an interaction as the reader would, its work noted when started."""
			taken.append(update.get('content') or update['type'])
			if 'token' in update:
				return inbound.Response(body=b'{"type": 5}', then=lambda: order.append(('work', len(self.calls))))
			return inbound.OK
		listener = self.gateway([HELLO, READY, {'op': 0, 't': 'GUILD_CREATE', 's': 2, 'd': {}},
			{'op': 0, 't': 'MESSAGE_CREATE', 's': 3, 'd': MESSAGE}, None, {'op': 11},
			{'op': 0, 't': 'INTERACTION_CREATE', 's': 4, 'd': COMMAND}, {'op': 1}, {'op': 7}])
		listener.failures = 3
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual(listener.poll(take), 0)
		self.assertEqual(self.log, [('connect', 'wss://gateway.discord.gg/?v=10&encoding=json'), ('send', IDENTIFY),
			('send', {'op': 1, 'd': 3}), ('send', {'op': 1, 'd': 4}), ('close', 4000)])
		waits = [round(wait, 2) for wait in self.sockets[0].waits]
		self.assertEqual(waits[:3] + waits[5:6], [30, 20.62, 20.62, 41.25]) # Hello, half an interval, a whole one
		self.assertEqual((listener.failures, listener.session, listener.sequence), (0, ('S1',
			'wss://resume.example.com'), 4))
		self.assertEqual(taken, ['<@99> movers 7d', 2])
		self.assertEqual(self.calls[1:], [('POST', '/interactions/900/tok/callback', {'json': {'type': 5},
			'logged': 'debug'})])
		self.assertEqual(order, [('work', 2)])
		self.assertIn('discord: Discord asks for a reconnect, resuming', err.getvalue())

	def test_a_session_is_resumed_from_the_last_event(self):
		"""After a reconnect, or a connection lost, the next connection goes to the URL READY gave and RESUMEs the
		session from the last sequence number, so that Discord sends what was missed; RESUMED ends the failures."""
		listener = self.gateway([HELLO, READY, {'op': 0, 't': 'MESSAGE_CREATE', 's': 7, 'd': MESSAGE},
			ConnectionError('reset by peer')], [HELLO, {'op': 0, 't': 'RESUMED', 's': 8, 'd': None}, {'op': 7}])
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual([listener.poll(lambda *a: inbound.OK), listener.failures], [5, 1])
			self.assertEqual([listener.poll(lambda *a: inbound.OK), listener.failures], [0, 0])
		self.assertEqual(self.log[3:5], [('connect', 'wss://resume.example.com/?v=10&encoding=json'),
			('send', {'op': 6, 'd': {'token': 'x', 'session_id': 'S1', 'seq': 7}})])
		self.assertEqual([path for _, path, _ in self.calls], ['/gateway/bot']) # once: the resume needs no URL
		self.assertIn('discord: the gateway failed, trying again in 5 s: reset by peer', err.getvalue())

	def test_a_missed_ack_or_a_silent_start_is_a_dead_connection(self):
		"""A beat with no ACK before the next is a dead connection: closed with 4000, keeping the session to resume,
		and the back-off; no Hello in HELLO_SECONDS is one too."""
		listener = self.gateway([HELLO, READY, None, None], [None])
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 5)
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 10)
		self.assertEqual([entry for entry in self.log if entry[0] == 'close'], [('close', 4000)] * 2)
		self.assertEqual(listener.session[0], 'S1')
		self.assertIn('Discord did not acknowledge the last heartbeat', err.getvalue())
		self.assertIn('no Hello from Discord in 30 s', err.getvalue())

	def test_a_session_that_cannot_go_on_starts_another(self):
		"""Op 9 saying the session cannot be resumed drops it, and the next connection, a moment later as Discord asks,
		identifies afresh; one saying it can keeps it; close codes 4007 and 4009 drop it too."""
		listener = self.gateway([HELLO, READY, {'op': 9, 'd': True}], [HELLO, {'op': 9, 'd': False}],
			[HELLO, READY, pull.Closed(4009, 'Session timed out')], [HELLO, READY, {'op': 7}])
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 3.0)
			self.assertEqual(listener.session[0], 'S1') # resumable: kept
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 3.0)
			self.assertEqual((listener.session, listener.sequence), (None, None))
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 5)
			self.assertIsNone(listener.session)
			listener.poll(lambda *a: inbound.OK)
		sent = [entry[1]['op'] for entry in self.log if entry[0] == 'send']
		self.assertEqual(sent, [2, 6, 2, 2]) # identify, resume, then a new session each time
		self.assertIn('discord: Discord ended the session, starting another', err.getvalue())

	def test_a_refusal_waits_an_hour_and_says_what_to_mend(self):
		"""A close code that trying again cannot mend (the token refused, the Message Content intent not allowed) is
		an error in the log and an hour's wait, not the back-off: identifying 1000 times a day gets the token reset."""
		listener = self.gateway([HELLO, pull.Closed(4014, 'Disallowed intent(s).')], [HELLO, pull.Closed(4004)])
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual([listener.poll(lambda *a: inbound.OK) for _ in range(2)], [3600, 3600])
		self.assertIn('discord: the gateway refused finbot (4014: the Message Content intent is not allowed:'
			' switch it on in the Developer Portal, under Bot), trying again in an hour', err.getvalue())
		self.assertIn('(4004: the bot token was refused)', err.getvalue())

	def test_no_session_starts_while_discord_allows_few_more_today(self):
		"""With few sessions left today (GET /gateway/bot's session_start_limit), a new one waits for them to be given
		back, rather than run them out; a REST failure is the back-off."""
		listener = self.gateway()
		self.patch(discord_common, 'call', lambda method, path, **kwargs: {'url': 'wss://gateway.discord.gg',
			'session_start_limit': {'remaining': 4, 'reset_after': 7200000}})
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 7200)
		self.assertIn('discord: Discord allows 4 more sessions today: waiting 120 minutes', err.getvalue())
		self.patch(discord_common, 'call', mock.Mock(side_effect=RuntimeError('Discord GET /gateway/bot: 401')))
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual(listener.poll(lambda *a: inbound.OK), 5)
		self.assertIn('discord: connecting to the gateway failed, trying again in 5 s: Discord GET /gateway/bot: 401',
			err.getvalue())

	def test_arguments_being_typed_over_the_gateway_get_their_suggestions_through_the_callback(self):
		"""Over the gateway, the suggestions for what is being typed go to the interaction's callback."""
		listener = self.gateway([HELLO, READY, {'op': 0, 't': 'INTERACTION_CREATE', 's': 2, 'd': TYPING}, {'op': 7}])
		with contextlib.redirect_stderr(io.StringIO()):
			listener.poll(bot.take)
		self.assertEqual(self.calls[1:], [('POST', '/interactions/902/tok/callback', {'json': {'type': 8, 'data': {
			'choices': [{'name': '5 7d', 'value': '5 7d'}]}}, 'logged': 'debug'})])

	@unittest.skipUnless(SigningKey, 'PyNaCl is not installed')
	def test_a_press_over_the_gateway_is_the_press_the_endpoint_gets(self):
		"""The same press, posted to the endpoint (http mode) or sent over the gateway (pull mode), reaches the worker
		as the same Press."""
		presses = []
		self.patch(worker, 'process_callback', presses.append)
		key = SigningKey.generate()
		self.env(DISCORD_OUTGOING_WEBHOOK='https://example.com/discord',
			DISCORD_PUBLIC_KEY=key.verify_key.encode().hex())
		body = json.dumps(PRESS).encode()
		signature = key.sign(b'1700000000' + body).signature.hex()
		with contextlib.redirect_stderr(io.StringIO()):
			bot.main(wsgi_environ('/discord', body, HTTP_X_SIGNATURE_ED25519=signature,
				HTTP_X_SIGNATURE_TIMESTAMP='1700000000'), lambda *a: None).close()
			self.join_workers()
			self.patch(bot, '_updates_seen', inbound.Recent()) # a restart in the other mode
			self.env(DISCORD_OUTGOING_WEBHOOK='')
			pressed = {'op': 0, 't': 'INTERACTION_CREATE', 's': 2, 'd': PRESS}
			self.gateway([HELLO, READY, pressed, {'op': 7}]).poll(bot.take)
		self.join_workers()
		self.assertEqual(len(presses), 2)
		self.assertEqual(presses[0], presses[1])
		self.assertEqual(self.calls[1][1:], ('/interactions/901/tok/callback', {'json': {'type': 6},
			'logged': 'debug'}))

	def test_discord_is_listened_to_with_its_token_and_no_endpoint(self):
		"""The gateway is used with the bot token and no DISCORD_OUTGOING_WEBHOOK; with the URL (http mode), or without
		the token, it is not."""
		self.env(TELEGRAM_BOT_TOKEN='')
		self.assertEqual([type(listener) for listener in bot.listeners()], [discord_websocket.DiscordGateway])
		self.env(DISCORD_OUTGOING_WEBHOOK='https://example.com/discord')
		self.assertEqual(bot.listeners(), [])
		self.env(DISCORD_OUTGOING_WEBHOOK='', DISCORD_BOT_TOKEN='')
		self.assertEqual(bot.listeners(), [])


if __name__ == '__main__':
	unittest.main()
