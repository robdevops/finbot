"""finbot as an MCP server (doc/signalbot.md), for Signalbot or any MCP client: Streamable HTTP at /mcp on MCP_BIND,
under uvicorn, in a thread of its own with its own event loop (serve), each call run in a worker thread, as a chat
message is. The MCP SDK and uvicorn (requirements-optional.txt) are imported only here, inside the functions that
need them, so finbot starts without them where MCP_BIND is unset.

  - **Tools**: one per slash command (worker.slash_commands()) but /jobs, whose jobs are Signalbot's /schedule on the
    MCP path, each taking {"text": the words after the command}, and optionally {"command": one of the command's
    names}, where the name says what it does (/premarket runs /movers in premarket mode). A call runs it as a chat
    message would, through an McpBot (lib/mcp_transport.py), and answers with what it would post: its texts in
    Markdown, joined, then each chart as a PNG. A failure is the error's one line, with isError. The command tools
    are for the bot that calls them, not its model (_meta visibility ["bot"], and MCP Apps' ui.visibility ["app"]).
  - **Buttons**: an answer whose last post has buttons (a chart's periods, a picker's) declares them in its _meta
    (VENDOR "buttons", rows of {label, data, highlight}, and "onPress": PRESS_TOOL), which Signalbot shows under it.
    A press calls PRESS_TOOL with {"press": the button's data}, for the bot alone as the commands are: its answer is
    what the message pressed shows now (the press's edit, with its own buttons), which Signalbot edits it to; one that
    can't be done (a ninth ticker, too few prices for a period) is a toast (VENDOR "toast"), the message left as it
    is; a button it doesn't answer (the .jobs menu's, an old one's) does nothing.
  - **The event feed** (FEED_URI, finbot://feed, a resource): lib/feed.py's log, which Signalbot reads and posts to
    the chats that follow it (/stockalerts); an item's chart is CHART_TOOL's, for the bot alone.
  - **followed_stocks** (MODEL_TOOL), the model's one tool: the watchlist and the Sharesight holdings, as JSON, read
    only.
  - **_meta**: a call whose _meta has VENDOR "scheduled" is a schedule's (Signalbot's /schedule): a report with nothing
    to show answers nothing at all, which Signalbot posts as nothing. One with "fallback" is Signalbot's catch-all for
    a /word no command takes (/AAPL as /stock aapl): only a stock it knows is answered, anything else is nothing.
  - **HTTP** (http_app): the Host header checked against 127.0.0.1, localhost, the machine's name and
    MCP_ALLOWED_HOSTS, and each request's bearer token against AUTH_TOKENS (TokenCheck: a constant-time compare, one
    token per client), or, unset, the one finbot makes and keeps in DATA_DIR (TOKEN_FILE). One line is logged per
    request, and a refusal with why; never a token."""
import base64
import hmac
import json
import os
import secrets
import socket
import threading
import time

from lib import answer
from lib import buttons
from lib import config
from lib import delivery
from lib import feed
from lib import inbound
from lib import log
from lib import mcp_transport
from lib import state
from lib import watchlist
from lib import worker

NAME = 'finbot'
PATH = '/mcp'
VENDOR = 'io.github.robdevops.signalbot/' # Signalbot's _meta keys
SCHEDULED, FALLBACK, VISIBILITY = VENDOR + 'scheduled', VENDOR + 'fallback', VENDOR + 'visibility'
BUTTONS, ON_PRESS, TOAST = VENDOR + 'buttons', VENDOR + 'onPress', VENDOR + 'toast'
PRESS_TOOL = 'press' # a button's press, for the bot alone
MOST_BUTTONS = 5 # rows of an answer's buttons, and buttons in a row: Signalbot's limits
MOST_LABEL = 32 # characters of a button's label, as Signalbot shows one
FOR_THE_BOT = {VISIBILITY: ['bot'], 'ui': {'visibility': ['app']}} # a tool for the bot alone, never its model
MODEL_TOOL = 'followed_stocks' # the model's one tool, read only (the command /watchlist is another tool)
CHART_TOOL = 'feed_chart' # an event feed item's chart, for the bot alone (lib/feed.py)
FEED_URI = 'finbot://feed' # the event feed, as a resource
LEFT_OUT = ('jobs',) # slash commands with no tool: Signalbot's /schedule runs reports on the MCP path
TOKEN_FILE = 'finbot_mcp_token' # in DATA_DIR: the token made when AUTH_TOKENS is unset
MOST_IMAGES = 4 # charts in one answer, as Signalbot posts them
MOST_TEXT = 8000 # characters of one answer's text: Signalbot's cap, as every network's on one reply
CUT = '\n\n✂️ Cut short: the rest is too long for one answer.' # the footer of a text cut to MOST_TEXT
INSTRUCTIONS = ("finbot: stock market reports. The followed_stocks tool gives the stocks it follows (the watchlist "
	"and the Sharesight holdings); its other tools are chat commands, for the bot that calls them.")


def tools():
	"""The tools, as plain data: [(name, description, input schema, _meta, read only)]."""
	out = []
	for slash in worker.slash_commands():
		if slash.name in LEFT_OUT:
			continue
		takes = f"what follows /{slash.name}: {slash.arguments}" if slash.arguments else "nothing: leave it empty"
		names = [name for name in names_of(slash.name) if name != slash.name]
		schema = {'type': 'object', 'properties': {'text': {'type': 'string', 'description': takes}}}
		if names:
			schema['properties']['command'] = {'type': 'string', 'enum': names, 'description':
				f"the name to run /{slash.name} as, where the name says what it does (/premarket for /movers); "
				f"unset, /{slash.name}"}
		out.append((slash.name, f"/{slash.name}: {slash.description}", schema, FOR_THE_BOT, False))
	out.append((PRESS_TOOL, "A button pressed under one of finbot's answers: what the message shows now.",
		{'type': 'object', 'properties': {'press': {'type': 'string', 'description': "the button's data"}},
		'required': ['press']}, FOR_THE_BOT, False))
	out.append((CHART_TOOL, "An item's chart in finbot's event feed (finbot://feed): its PNG.",
		{'type': 'object', 'properties': {'id': {'type': 'string', 'description': "the item's id"}},
		'required': ['id']}, FOR_THE_BOT, True))
	out.append((MODEL_TOOL, "The stocks finbot follows: its watchlist, and the holdings of the Sharesight portfolios, "
		"as JSON {watchlist: [tickers], followed: [tickers]}. Read only.", {'type': 'object', 'properties': {}},
		None, True))
	return out


def names_of(name):
	"""The names a slash command's own command goes by, that a chat command may run it as (worker.SLASH_NAME)."""
	command, _ = worker.read(f"/{name}", '')
	return [n for n in command.names if worker.SLASH_NAME.fullmatch(n)] if command else []


def run(name, text='', scheduled=False, fallback=False, command_name=None):
	"""Run the command of tool `name` with `text` after it, as a chat message would, in the MCP chat, as command_name
	where given (one of its names: /premarket for /movers): (posts, failed), the posts what it would post
	(McpBot.posts). Scheduled, a report with nothing to show posts nothing; a fallback call posts nothing unless the
	command answered with its own report (not its usage, an Answer or an error)."""
	dest = mcp_transport.McpBot()
	dest.scheduled = scheduled
	if command_name and command_name not in names_of(name):
		return [('text', f"/{name} isn't run as /{command_name}: it goes by {', '.join(names_of(name))}.", [])], True
	command, args = worker.read(f"/{command_name or name} {text}".strip(), '')
	if command is None:
		return ([] if fallback else [('text', f"No command /{name}: the tools are the commands.", [])]), not fallback
	try:
		how = worker.answered(worker.Request(dest), command, args)
	except Exception as e:
		if fallback:
			log.info(f"MCP: /{name} as a fallback failed, so it answers nothing:", e)
			return [], False
		delivery.report_error(e, dest, context=f"/{name}")
		return dest.posts, True
	if fallback and how:
		return [], False
	return dest.posts, False


def press(data):
	"""A button pressed (its data), as worker.process_callback answers one, in the MCP chat: (posts, failed, toast),
	the posts what the message pressed shows now; toast, said to the presser alone where the press does nothing:
	a refusal (buttons.refusal: a ninth ticker) or an Answer (too few prices for that period). A button finbot doesn't
	answer on the MCP path (the .jobs menu's, which has no tool; data of none) does nothing. Who may press is
	Signalbot's to say (its chat command's allowed), as it is who may run the command."""
	if why := buttons.refusal(data):
		return [], False, why
	pressed = buttons.parse(data)
	if isinstance(pressed, buttons.MenuPress) or (handling := worker.pressing(pressed)) is None:
		return [], False, ''
	handler, context, _ = handling
	dest = mcp_transport.McpBot(pressed=True)
	try:
		handler(dest, inbound.Press('mcp', '', mcp_transport.OWNER, '', data), pressed)
	except answer.Answer as e:
		return [], False, ' '.join(map(str, e.lines))
	except Exception as e:
		delivery.report_error(e, dest, context=context)
		return dest.posts, True, '' # its one line, as a command's failure
	return dest.posts, False, ''


def declared(posts):
	"""The buttons of an answer's last post that has any, as Signalbot takes them (BUTTONS): rows of {label, data,
	highlight}, a label cut to MOST_LABEL, highlight on the one shown now and a toggle's tone (buttons.look); a row
	longer than MOST_BUTTONS in rows of that, and as many rows at most, as Discord's are. None for no buttons."""
	rows = next((post[-1] for post in reversed(posts) if post[-1]), [])
	rows = [row[i:i + MOST_BUTTONS] for row in rows for i in range(0, len(row), MOST_BUTTONS)][:MOST_BUTTONS]
	return [[{'label': button.label.strip()[:MOST_LABEL].strip() or '·', 'data': button.data,
		'highlight': bool(buttons.look(button))} for button in row] for row in rows] or None


def result(posts, failed, toast=''):
	"""The CallToolResult of posts: their content, the last buttons (declared) in its _meta with PRESS_TOOL to press
	them, or a toast with none."""
	import mcp_types as types
	meta = {}
	if not failed and (rows := declared(posts)):
		meta = {BUTTONS: rows, ON_PRESS: PRESS_TOOL}
	if toast:
		meta[TOAST] = toast
	return types.CallToolResult(content=content(posts), is_error=failed, _meta=meta or None)


def followed():
	"""MODEL_TOOL's answer: the MCP chat's watchlist, and what reports cover (it and the holdings)."""
	key = mcp_transport.McpBot().key
	return {'watchlist': watchlist.tickers(key), 'followed': watchlist.with_holdings(key)}


def content(posts):
	"""The posts as an answer's content: their texts joined (a chart's caption among them), cut to MOST_TEXT, then each
	chart's PNG, at most MOST_IMAGES; [] for none."""
	import mcp_types as types
	texts = [post[1] if post[0] == 'text' else post[2] for post in posts] # each ends with its buttons
	images = [post[1] for post in posts if post[0] == 'chart'][:MOST_IMAGES]
	text = '\n\n'.join(filter(None, texts))
	if len(text) > MOST_TEXT: # several posts, a long reply's parts and charts' captions, cut to one answer's
		text = text[:MOST_TEXT - len(CUT)] + CUT
	out = [types.TextContent(text=text)] if text else []
	return out + [types.ImageContent(data=base64.b64encode(png).decode('ascii'), mime_type='image/png')
		for png in images]


def server():
	"""The SDK's low-level Server, serving the tools."""
	import anyio
	import mcp_types as types
	from mcp.server.lowlevel import Server

	entries = {name: (description, schema, meta, read_only) for name, description, schema, meta, read_only in tools()}

	async def list_tools(ctx, params):
		"""Every tool."""
		return types.ListToolsResult(tools=[types.Tool(name=name, description=description, input_schema=schema,
			annotations=types.ToolAnnotations(read_only_hint=read_only, open_world_hint=True), _meta=meta)
			for name, (description, schema, meta, read_only) in entries.items()])

	async def call_tool(ctx, params):
		"""A tool's answer: a command's posts, or the watchlist's JSON."""
		if params.name not in entries:
			return types.CallToolResult(content=[types.TextContent(
				text=f"No tool {params.name!r}: the tools are {', '.join(entries)}.")], is_error=True)
		if params.name == MODEL_TOOL:
			data = await anyio.to_thread.run_sync(followed)
			return types.CallToolResult(content=[types.TextContent(text=json.dumps(data))])
		arguments = params.arguments or {}
		if params.name == CHART_TOOL:
			if not (png := await anyio.to_thread.run_sync(lambda: feed.chart(arguments.get('id')))):
				return types.CallToolResult(content=[types.TextContent(text='No such item, or no chart.')],
					is_error=True)
			return types.CallToolResult(content=[types.ImageContent(data=base64.b64encode(png).decode('ascii'),
				mime_type='image/png')])
		if params.name == PRESS_TOOL:
			if not isinstance(data := arguments.get('press'), str):
				return types.CallToolResult(content=[types.TextContent(text='"press" is the button\'s data.')],
					is_error=True)
			return result(*await anyio.to_thread.run_sync(lambda: press(data)))
		text, name = arguments.get('text', ''), arguments.get('command')
		if not isinstance(text, str) or not isinstance(name, (str, type(None))):
			why = '"text" is a string, the words after the command, and "command" one of its names.'
			return types.CallToolResult(content=[types.TextContent(text=why)], is_error=True)
		meta = dict(ctx.meta or {})
		posts, failed = await anyio.to_thread.run_sync(lambda: run(params.name, text.strip(),
			bool(meta.get(SCHEDULED)), bool(meta.get(FALLBACK)), name))
		return result(posts, failed)

	async def list_resources(ctx, params):
		"""The resources: the event feed."""
		return types.ListResourcesResult(resources=[types.Resource(name='feed', title="finbot's event feed",
			uri=FEED_URI, mime_type='application/json', description="New trades, rating changes, record highs and lows"
			" and movers, as Signalbot's feeds take them (/stockalerts).")])

	async def read_resource(ctx, params):
		"""A resource's contents: the event feed's JSON (feed.document)."""
		if str(params.uri) != FEED_URI:
			raise ValueError(f'No resource {params.uri}: the one resource is {FEED_URI}.')
		text = await anyio.to_thread.run_sync(feed.document)
		return types.ReadResourceResult(contents=[types.TextResourceContents(uri=FEED_URI, mime_type='application/json',
			text=text)])

	return Server(NAME, version=version(), title="finbot", instructions=INSTRUCTIONS,
		get_tool_input_schema=lambda name: entries[name][1] if name in entries else None,
		on_list_tools=list_tools, on_call_tool=call_tool, on_list_resources=list_resources,
		on_read_resource=read_resource)


def version():
	"""finbot's version, as the server tells its clients: the checkout's commit, else ''."""
	return config.git_version() or ''


class TokenCheck:
	"""The server's TokenVerifier: a bearer token is one of the tokens, compared in constant time with every one."""

	def __init__(self, tokens):
		"""Check against these tokens."""
		self.tokens = list(dict.fromkeys(tokens))

	async def verify_token(self, token):
		"""An AccessToken for one of the tokens; None for any other."""
		from mcp.server.auth.provider import AccessToken
		sent, found = (token or '').encode(), False
		for known in self.tokens: # every one compared: the time says nothing of which matched
			found |= hmac.compare_digest(sent, known.encode())
		return AccessToken(token=token, client_id='client', scopes=[]) if found else None


def host_settings(allowed):
	"""The Host (and Origin) headers the server answers: each name with any port, unless it names one."""
	from mcp.server.transport_security import TransportSecuritySettings
	hosts, origins = [], []
	for name in allowed:
		bare = (name.startswith('[') and name.endswith(']') or ':' not in name.rsplit(']', 1)[-1]
			or name.count(':') > 1 and not name.startswith('[')) # an IPv6 address, unbracketed: no port
		names = [name, f"{name}:*"] if bare else [name]
		hosts += names
		origins += [f"{scheme}://{host}" for scheme in ('http', 'https') for host in names]
	return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def allowed_hosts():
	"""The Host names answered: 127.0.0.1, localhost, the machine's own name and MCP_ALLOWED_HOSTS."""
	extra = [name.strip() for name in config.env.MCP_ALLOWED_HOSTS.split(',') if name.strip()]
	return list(dict.fromkeys(['127.0.0.1', 'localhost', socket.gethostname(), *extra]))


def tokens():
	"""AUTH_TOKENS, else the token kept in DATA_DIR (TOKEN_FILE), made at the first start: its place is logged, never
	its value."""
	given = [token.strip() for token in config.env.AUTH_TOKENS.split(',') if token.strip()]
	if given:
		return given
	with state.edit(TOKEN_FILE, {}) as kept:
		kept.setdefault('token', secrets.token_urlsafe(32))
		token = kept['token']
	path = state.path(TOKEN_FILE)
	try:
		os.chmod(path, 0o600)
	except OSError as e:
		log.warn("MCP: couldn't keep the token's file private:", e)
	log.info(f"MCP: AUTH_TOKENS is not set: the server accepts the token kept in {path}, for its clients")
	return [token]


BODY_READ = 1 << 16 # the most of a request's body read ahead, before its token is checked, to name its method
WHY = {401: "no token, or one that isn't in AUTH_TOKENS", 421: "its Host isn't in MCP_ALLOWED_HOSTS",
	404: "nothing at this path, or the session has ended"}


def _asked(body):
	"""What a JSON-RPC body asks: its method, and the tool it names ("tools/call price")."""
	try:
		message = json.loads(body)
	except ValueError:
		return ''
	out = []
	for m in message if isinstance(message, list) else [message]:
		if isinstance(m, dict) and 'method' in m:
			params = m.get('params') if isinstance(m.get('params'), dict) else {}
			out.append(f"{m['method']} {params['name']}" if isinstance(params.get('name'), str) else str(m['method']))
	return ', '.join(out)


class RequestLog:
	"""ASGI middleware, outermost: one line per HTTP request, once its answer starts; a refusal with why (WHY). Never
	the token, nor the text a tool was given."""

	def __init__(self, app):
		"""Log the requests to app."""
		self.app = app

	async def __call__(self, scope, receive, send):
		"""Pass the request on, noting what it asks and how it was answered."""
		if scope['type'] != 'http':
			return await self.app(scope, receive, send)
		start, held, body = time.monotonic(), [], b''
		if scope.get('method') == 'POST': # read here to name the MCP method, then handed on as it came
			while True:
				message = await receive()
				held.append(message)
				if message['type'] != 'http.request':
					break
				body += message.get('body', b'')
				if not message.get('more_body') or len(body) >= BODY_READ: # the rest is handed on as it comes
					break

		async def replay():
			"""The request's messages as they came, then the rest."""
			return held.pop(0) if held else await receive()

		async def sending(message):
			"""Log the answer as it starts, then send it on."""
			if message['type'] == 'http.response.start':
				status, took = message['status'], time.monotonic() - start
				what = log.cut(f"{scope.get('method')} {scope.get('path')} {_asked(body)}".strip())
				client = (scope.get('client') or ('?',))[0]
				if status < 400:
					log.info(f"MCP {client}: {what} -> {status} in {took:.2f}s")
				else:
					why = f", {WHY[status]}" if status in WHY else ''
					log.warn(f"MCP {client} refused: {what} -> {status}{why}")
			await send(message)
		await self.app(scope, replay, sending)


def http_app(srv, tokens_=(), hosts=('127.0.0.1', 'localhost')):
	"""The Streamable HTTP app at PATH: the Host checked against hosts, and with tokens_ each request's bearer token."""
	from mcp.server.auth.settings import AuthSettings
	check = TokenCheck(tokens_) if tokens_ else None
	app = srv.streamable_http_app(streamable_http_path=PATH, transport_security=host_settings(hosts),
		auth=AuthSettings(issuer_url='http://127.0.0.1', resource_server_url=None) if check else None,
		token_verifier=check)
	return RequestLog(app)


def bind():
	"""MCP_BIND as (host, port); raises ValueError for one that isn't host:port."""
	host, _, port = config.env.MCP_BIND.strip().rpartition(':')
	if not host or not port.isdigit():
		raise ValueError(f"MCP_BIND={config.env.MCP_BIND!r} is not host:port, such as 127.0.0.1:8770")
	return host.strip('[]'), int(port)


def serve():
	"""Run the MCP server until the process ends: in its own event loop, in the thread that calls this (bot.py starts
	one where MCP_BIND is set). A failure to start is logged as an error, and finbot carries on without it."""
	try:
		import asyncio
		import contextlib
		import uvicorn
		host, port = bind()
		hosts = allowed_hosts()
		app = http_app(server(), tokens(), hosts)

		class Uvicorn(uvicorn.Server):
			"""uvicorn, leaving the signals to finbot: it runs in a thread, not the main one."""

			@contextlib.contextmanager
			def capture_signals(self):
				"""Nothing captured: finbot's own handlers take SIGHUP and SIGUSR1, and SIGTERM ends the process."""
				yield

		web = Uvicorn(uvicorn.Config(app, host=host, port=port, lifespan='on', log_level='warning', access_log=False,
			proxy_headers=True))
		shown = f"[{host}]" if ':' in host else host
		log.info(f"MCP: http://{shown}:{port}{PATH}, answering Host {', '.join(hosts)}")
		try:
			asyncio.run(web.serve())
		except SystemExit: # uvicorn's way to say it couldn't start: the port taken, say
			pass
		log.error(f"MCP: the server stopped, or never started: is {host}:{port} free?")
	except ImportError as e:
		log.error("MCP: MCP_BIND is set but the MCP SDK isn't installed (pip install -r requirements-optional.txt):", e)
	except Exception as e:
		log.error("MCP: the server couldn't start:", e)


def start():
	"""Start serve() in a daemon thread, where MCP_BIND is set; nothing otherwise."""
	if config.env.MCP_BIND.strip():
		threading.Thread(target=serve, name='mcp', daemon=True).start()
