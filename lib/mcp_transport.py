"""The MCP server's chat (lib/mcp_server.py): a Transport that posts nothing, but keeps what a command would post,
its texts and its charts' PNGs, for the tool's answer. One per call; its key is the one owner's (OWNER), so every
MCP client shares one watchlist."""
from lib import dialects
from lib import transports

OWNER = 'owner' # the MCP chat's id: its key is mcp:owner, whichever client calls


class McpBot(transports.Transport):
	"""What a command posts over MCP, kept in order (posts): ('text', text) or ('chart', png, caption). Buttons are
	left out until the MCP path takes them."""
	name = 'mcp'
	dialect = dialects.MARKDOWN
	shows_typing = False
	primes = False # no buttons to press for another period, grouping or portfolio

	def __init__(self, where=OWNER, message=None, interaction='', pressed=False):
		"""A call's chat: nothing posted yet."""
		super().__init__(where, message, interaction, pressed)
		self.posts = []

	@property
	def dm(self):
		"""Whether the chat is a direct message: the MCP chat is one person's, the owner's."""
		return True

	def post_text(self, text, buttons=None):
		"""Keep a message's text; its number among the posts is its answer."""
		self.posts.append(('text', text))
		return len(self.posts)

	def post_chart(self, photo, caption, buttons=None):
		"""Keep a chart's PNG bytes and caption; its number among the posts is its answer."""
		self.posts.append(('chart', bytes(photo), caption))
		return len(self.posts)
