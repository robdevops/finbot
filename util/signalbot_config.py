#!/usr/bin/env python3
"""Print finbot's entry for Signalbot's MCP servers file (MCP_CONFIG, /etc/signalbot-mcp.json): finbot as a plain MCP
server, its commands Signalbot's direct chat commands (doc/signalbot.md).

  util/signalbot_config.py [--url http://127.0.0.1:8770/mcp] [--name finbot] [--token-env FINBOT_MCP_TOKEN]

Merge the printed object into the file's "mcpServers". Its bearer token is ${FINBOT_MCP_TOKEN} (--token-env), which
Signalbot fills in from its environment at start: set it there to one of finbot's AUTH_TOKENS (or the token finbot
keeps in DATA_DIR/finbot_mcp_token), so the token is never in the file. The entry:

  - a direct chat command per finbot command (one per tool: lib/mcp_server.py), its words the tool's "text"; /help is
    /finhelp, so Signalbot's own /help stays its; /jobs is left out, as Signalbot's /schedule runs the reports;
  - the names that say what a command does as chat commands of their own (/premarket, /dividends, /peg), the tool's
    "command" fixed, and the plain other names as aliases (/compare, /history, /profile);
  - /stock the fallback for any /word no command takes (/AAPL), /watchlist allowed to admins and mods;
  - silent answers, link texts alone on Signal in a list of links, a minute for each command, and the model offered
    followed_stocks alone;
  - the event feed (finbot://feed), followed with /stockalerts."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import config # noqa: E402
from lib import mcp_server # noqa: E402
from lib import worker # noqa: E402

RENAMED = {'help': 'finhelp'} # Signalbot has its own /help
ALIASES = {'price': ('compare', 'history', 'chart'), 'stock': ('profile',), 'holdings': ('holding',)} # same thing
AS_NAMED = {'movers': ('premarket', 'postmarket', 'session'), 'earnings': ('dividends',), 'ratio': ('pe', 'peg', 'ps'),
	'buysell': ('buy', 'sell')} # each runs the command as that name, which says what it does
FALLBACK = 'stock' # /AAPL
ALLOWED = {'watchlist': 'admins, mods'}
TIMEOUT = '1m'
FEED_COMMAND = 'stockalerts' # the chat command of finbot's event feed (another server's may be /alerts)


def help_text(slash, shown):
	"""A chat command's help, as /shown takes it: its usage lines (the first is its menu description), or what /help
	says of itself."""
	if not slash.arguments:
		return slash.description if slash.name == 'help' else f"/{shown}"
	return '\n'.join(f"/{shown} {arguments}" for arguments in slash.arguments.split(' | '))


def entry(url, name, token_env):
	"""The server's entry, {name: {...}}."""
	slashes = {slash.name: slash for slash in worker.slash_commands() if slash.name not in mcp_server.LEFT_OUT}
	commands = {}
	for tool, slash in slashes.items():
		shown = RENAMED.get(tool, tool)
		command = {'tool': tool, 'direct': True, 'arg': 'text', 'timeout': TIMEOUT, 'help': help_text(slash, shown)}
		if aliases := [alias for alias in ALIASES.get(tool, ()) if alias in mcp_server.names_of(tool)]:
			command['aliases'] = aliases
		if tool == FALLBACK:
			command['fallback'] = True
		if tool in ALLOWED or set(mcp_server.names_of(tool)) & set(config.settings.admin_only):
			command['allowed'] = ALLOWED.get(tool, 'admins, mods') # as finbot's admin_only setting has it
		commands[shown] = command
		for named in AS_NAMED.get(tool, ()):
			if named in mcp_server.names_of(tool):
				commands[named] = {'tool': tool, 'direct': True, 'arg': 'text', 'args': {'command': named},
					'timeout': TIMEOUT, 'help': f"/{tool} {named}: run as /{named}\n" + help_text(slash, tool)}
				if 'allowed' in command:
					commands[named]['allowed'] = command['allowed']
	return {name: {'url': url, 'name': name, 'headers': {'Authorization': f"Bearer ${{{token_env}}}"},
		'silent': True, 'link_texts': True, 'allowed_tools': [mcp_server.MODEL_TOOL], 'chat_commands': commands,
		'feed': {'resource': mcp_server.FEED_URI, 'command': FEED_COMMAND}}}


def main(argv=None):
	"""Print the entry as JSON."""
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n', 1)[0])
	parser.add_argument('--url', default='http://127.0.0.1:8770/mcp', help="finbot's MCP URL, as Signalbot reaches it")
	parser.add_argument('--name', default='finbot', help="the server's name in Signalbot")
	parser.add_argument('--token-env', default='FINBOT_MCP_TOKEN', help="Signalbot's variable holding the token")
	args = parser.parse_args(argv)
	print(json.dumps(entry(args.url, args.name, args.token_env), indent=2, ensure_ascii=False))


if __name__ == '__main__':
	main()
