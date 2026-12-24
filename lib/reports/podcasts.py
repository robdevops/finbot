"""New episodes of a podcast feed (scheduled: podcasts FEED_URL)."""
import hashlib
import string
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from lib import answer
from lib import net
from lib import state
from lib import delivery
from lib import log

NAMESPACES = {
	"media": "http://search.yahoo.com/mrss/",
	"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"
}
NEWEST = 5 # episodes posted per run at most: the other new ones (on a first run, say) are only recorded as seen
TITLES = 'finbot_podcast_titles.json' # each feed's title by its URL, which .jobs names its jobs by
TITLE_MOST = 40 # characters of a feed's title kept for its name in .jobs

def get_seen_filename(url):
	"""The state file, in the data directory, of the episodes of this feed already seen (by each chat)."""
	return f"finbot_podcast_seen_{hashlib.md5(url.encode()).hexdigest()}.json"

def fetch_and_parse_feed(url):
	"""The feed at url, parsed as XML. Raises on an HTTP error."""
	resp = net.get(url, timeout=30)
	resp.raise_for_status()
	return ET.fromstring(resp.content)

def format_duration(duration_str):
	"""'3725' (seconds), '1:02:05' or '62:05' -> '01:02' (hours and minutes); '' for anything else."""
	try:
		parts = [int(part) for part in (duration_str or '').split(':')]
	except ValueError:
		return ""
	if len(parts) > 3:
		return ""
	total_seconds = sum(part * 60 ** i for i, part in enumerate(reversed(parts)))
	return f"{total_seconds // 3600:02d}:{total_seconds % 3600 // 60:02d}"

def published(pub_raw):
	"""An episode's publication time (UTC where the feed gives no zone), or None where it gives none or garbles it."""
	try:
		when = parsedate_to_datetime(pub_raw)
	except (TypeError, ValueError):
		return None
	return when if when.tzinfo else when.replace(tzinfo=timezone.utc)

def how_long_ago(when):
	"""'3d ago', '5h ago', '12m ago' or '40s ago'; '' without a time."""
	if when is None:
		return ""
	delta = datetime.now(timezone.utc) - when
	if delta.days > 0:
		return f"{delta.days}d ago"
	if delta.seconds > 3600:
		return f"{delta.seconds // 3600}h ago"
	if delta.seconds > 60:
		return f"{delta.seconds // 60}m ago"
	return f"{delta.seconds}s ago"

def media_link(item):
	"""An episode's media: <media:content><media:player url>, else <media:content url>, <enclosure url>, or None."""
	for element in (item.find(".//media:content/media:player", NAMESPACES), item.find("media:content", NAMESPACES),
			item.find("enclosure")):
		if element is not None and element.attrib.get("url"):
			return element.attrib["url"]
	return None

def fetch_channel(feed_url):
	"""The feed's <channel>, its title noted for .jobs (note_title). Raises where there is none."""
	channel = fetch_and_parse_feed(feed_url).find("channel")
	if channel is None:
		raise RuntimeError("No <channel> element found")
	note_title(feed_url, channel.findtext("title"))
	return channel

def note_title(feed_url, title):
	"""Keep a feed's title, its spaces collapsed and cut to TITLE_MOST characters, for .jobs to name its jobs by:
	written only where it is new or has changed; a feed without one keeps whatever was kept."""
	title = ' '.join((title or '').split())
	if len(title) > TITLE_MOST:
		title = title[:TITLE_MOST - 1].rstrip() + '…'
	if not title or state.load(TITLES, {}).get(feed_url) == title:
		return
	with state.edit(TITLES, {}) as titles:
		titles[feed_url] = title

def added(feed_url):
	"""A job of this feed was just added: read the feed now, so .jobs names the job by its title at once. A feed that
	cannot be read now is named by its hash until a run reads it."""
	try:
		fetch_channel(feed_url)
	except Exception as e:
		log.warn(f"podcasts: no title yet for {feed_url}: {e}")

def fetch_new_episodes(feed_url, seen):
	"""The feed's episodes whose guid is not in `seen`, newest first, each with its guid."""
	channel = fetch_channel(feed_url)
	podcast_name = (channel.findtext("title") or "Podcast").strip()
	episodes = []
	for item in channel.findall("item"):
		guid = item.findtext("guid") or item.findtext("link")
		media_url = media_link(item)
		if not guid or guid in seen or not media_url:
			continue
		when = published(item.findtext("pubDate"))
		episodes.append({"guid": guid, "podcast": podcast_name, "title": (item.findtext("title") or "Untitled").strip(),
			"url": media_url,
			"ago": how_long_ago(when),
			"duration": format_duration(item.findtext("itunes:duration", namespaces=NAMESPACES)),
			"published": when or datetime.min.replace(tzinfo=timezone.utc)})
	episodes.sort(key=lambda episode: episode["published"], reverse=True)
	return episodes

def run(chat, *, feed_url):
	"""Post to the job's chat the feed's newest episodes not posted to it before, then record every new one as seen by
	it. Raises answer.Nothing where there is none."""
	seen_file = get_seen_filename(feed_url)
	try:
		new = fetch_new_episodes(feed_url, set(state.load_for(chat.key, seen_file, [])))
	except Exception as e:
		raise RuntimeError(f"fetching feed {feed_url}: {e}")
	if not new:
		raise answer.Nothing("📣 No new episodes")
	delivery.deliver(chat, delivery.Report(report(chat.dialect, new[:NEWEST])))
	with state.edit_for(chat.key, seen_file, []) as recorded: # last: a failure above leaves them for next run
		recorded[:] = sorted({episode['guid'] for episode in new}.union(recorded))

def report(service, episodes):
	"""The episodes in one network's markup, each linked to its media, with its length and age."""
	payload = []
	for episode in episodes:
		podcast_name = episode['podcast']
		title = episode['title'].removeprefix(podcast_name).lstrip(string.punctuation + " ")
		duration = f" {episode['duration']}" if episode['duration'] else ""
		payload.append(f"📣 {podcast_name}: {service.link(episode['url'], title)}{duration} ({episode['ago']})")
	return payload

ARGUMENTS = 'FEED_URL' # what a scheduled run takes

def job(argv):
	"""A scheduled run's arguments: (label, run's keyword arguments); a bad one raises ValueError with the usage."""
	match argv:
		case [feed_url]:
			# the feed's title where one has been read (note_title), else the hash that names its seen file
			name = state.load(TITLES, {}).get(feed_url) or hashlib.md5(feed_url.encode()).hexdigest()[:8]
			return f'podcasts {name}', {'feed_url': feed_url}
		case _:
			raise ValueError(ARGUMENTS)
