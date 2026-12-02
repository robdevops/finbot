"""The MCP server's chat (lib/mcp_server.py): a Transport that posts nothing, but keeps what a command, or a press of
one of its buttons, would post: its texts and its charts' PNGs, each with its buttons, for the tool's answer. One per
call; its key is the one owner's (OWNER), so every MCP client shares one watchlist."""
from lib import dialects
from lib import transports

OWNER = 'owner' # the MCP chat's id: its key is mcp:owner, whichever client calls
FEED = 'feed' # the event feed's chat: its key is mcp:feed, its record its own, its watchlist the MCP chat's


class McpBot(transports.Transport):
	"""What a command posts over MCP, kept in order (posts): ('text', text, buttons) or ('chart', png, caption,
	buttons), buttons its rows of buttons.Button ([] for none). A press's edit of the message pressed is kept as a post
	too, the press's answer: the client edits the message with it. Buttons are never changed alone, nor a period shown
	again from before (Transport.edit_buttons, reshow): every press redraws the message whole."""
	name = 'mcp'
	dialect = dialects.MARKDOWN
	shows_typing = False

	def __init__(self, where=OWNER, message=None, interaction='', pressed=False):
		"""A call's chat: nothing posted yet."""
		super().__init__(where, message, interaction, pressed)
		self.posts = []

	@property
	def dm(self):
		"""Whether the chat is a direct message: the MCP chat is one person's, the owner's."""
		return True

	def post_text(self, text, buttons=None):
		"""Keep a message's text and buttons; its number among the posts is its answer."""
		self.posts.append(('text', text, buttons or []))
		return len(self.posts)

	def post_chart(self, photo, caption, buttons=None):
		"""Keep a chart's PNG bytes, caption and buttons; its number among the posts is its answer."""
		self.posts.append(('chart', bytes(photo), caption, buttons or []))
		return len(self.posts)

	def edit_text(self, message, text, buttons=None):
		"""Keep a press's edit of the message pressed, to text and buttons, as a post (the press's answer)."""
		self.post_text(text, buttons)

	def replace_chart(self, message, photo, caption, buttons):
		"""Keep a press's edit of the chart message pressed, to a chart, as a post (the press's answer)."""
		self.post_chart(photo, caption, buttons)


class FeedBot(McpBot):
	"""The event feed's chat as a check posts to it (lib/reports/feed.py): a scheduled run (a report keeps its record,
	and posts nothing where it has nothing to show), what it posts kept (posts) for the item. Its key is its own
	(mcp:feed), so its record of what it told is its own, beside any MCP chat's /schedule of the same report; its
	watchlist is the MCP chat's (watchlist.SHARED)."""
	scheduled = True

	def __init__(self, where=FEED, message=None, interaction='', pressed=False):
		"""The feed's chat: nothing posted yet."""
		super().__init__(where, message, interaction, pressed)
