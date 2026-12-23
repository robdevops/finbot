# Status
- robdevops/signalbot#43 (RFC 9557 zones in `/schedule`, help examples) is merged to `main` as 4179034.
- robdevops/signalbot#44 (phase 1, the Signalbot prerequisites) is merged to `main` as a1769d4.
- robdevops/signalbot#45 (the rest of `/schedule`) is merged as ed05a50: ISO 8601 repeats (`every P3D`, `every 20 minutes`,
  `every second month`), weekdays (`every weekday`, `every tue-sat`, `every mon,wed,fri`, `every 20 minutes on weekdays`),
  `/schedule off|on N`, same-time runs in a chat 5s apart, and scheduled MCP calls that wait up to 10s for a place.
  Daily windows (`between 9am and 5pm`) were left out. Scheduled runs: the core
  marks what `Deliver` made `Message.Delivered`, and the call's `_meta` carries
  `io.github.robdevops.signalbot/scheduled`. Also in it: the `silent` key, `Caps.Text` (buttons only on one-message
  text), `help`, `aliases` (hidden from menus, still recognised) and `allowed` on chat commands (`Host.Describe`), and
  an intro line for command-only servers.
- robdevops/signalbot#46 (buttons for plain servers) is merged as 191f048: a plain answer's result `_meta` declares
  buttons (rows of `{label, data, highlight}`) and an `onPress` tool hidden from the model; a press calls it with
  `{"press": data}`, honours the command's `allowed`, and redraws the post in place; posts are kept in
  `mcp-posts.json`; data starting `rerun` or `feed=` is reserved.
- robdevops/signalbot#48 (`/rss add|list|del`, feeds checked every `RSS_INTERVAL`) is merged as 4694d62.
- robdevops/signalbot#49 (`/schedule list` grouped under a heading per command, reminders last) is merged as 4ebd12d.
- robdevops/signalbot#50 is merged as b727b15: feed alerts start off in DMs (`"dms": "on"` for the old way), `{years since YYYY-MM-DD}` in `/schedule` texts, and a server's `link_texts: true`, which on Signal shows only the link texts of an answer with more than 3 links; finbot's Signalbot entry sets it.
- robdevops/signalbot#51 is merged as 46b802b: `/schedule … pin`, which pins what a run posts (Telegram, Discord, Slack;
  not Signal) and keeps a schedule's last two pinned, unpinning older ones; and a catch-all for unknown `/words`, a
  plain server's direct chat command with `"fallback": true`, so `/AAPL 1y` runs as `/profile aapl 1y` (its call's
  `_meta` says so, and an empty answer leaves the word unknown). finbot's entry sets `fallback` on its profile command.
- robdevops/signalbot#52 is merged as d8bd5d3: MCP answers to 8,000 characters (finbot's `MOST_TEXT`); Discord's long
  replies as one message, its text then embeds below it, with `Caps.Fits`/`Net.Fits` saying exactly whether an answer
  is one message (buttons only then); a plain server's press result may carry `_meta` `…/toast` (finbot's `press`
  tool uses it); and `LINK_PREVIEWS`, off by default, for previews on Telegram, Discord and Slack.

# Buttons: why a Signalbot change, and other MCP clients
- **Signalbot's rerun buttons** are the only buttons a plain server has on `main` (ecobot's kind,
  `internal/features/mcp/rerun.go`):
  - the choices are fixed in config (`values`), and the whole typed text must be one of them;
  - only one argument varies.
- **What that covers in finbot:** period buttons on commands with no other argument. It doesn't cover periods
  that keep a ticker, pickers over changing lists, treemap groupings with a portfolio, compare ticks, or watchlist
  Edit.
- **Hence answer-declared buttons** (kept; the owner had no preference): a plain answer carries its own buttons in
  the addon format, saved like rerun posts.
- **Other MCP clients** (Claude Desktop and Code, MCP Inspector, ChatGPT) ignore the unknown `_meta`, so they show
  the text and chart only:
  - finbot reads `clientInfo.name` at `initialize`, and adds a typed hint line wherever buttons won't show: Signal,
    and every client that isn't Signalbot;
  - the `press` tool carries MCP Apps' `_meta.ui.visibility: ["app"]` (Signalbot reads it too), so clients that
    support MCP Apps hide it from their model. Its description says it is for button presses only;
  - MCP Apps' own HTML UI is an optional extra for desktop clients, not a replacement (chat networks can't show it).

---

# finbot as a plain MCP server for Signalbot

## Context
finbot serves Telegram, Slack and Discord itself. It is to become a **plain MCP server** (not an addon), like
ecobot. Its main client is Signalbot (robdevops/signalbot), but it should work with any MCP client. Signalbot's
branch `claude/busy-maxwell-jo5ojy` (b6091c1), now merged to `main` (#42, 2a94303), serves Signal, Telegram, Slack
and Discord from one process; this plan is written against it.

MCP becomes finbot's only path. finbot's own networks stay until the owner is happy, then are retired network by
network, and Signalbot takes over their bot tokens.

Ground rules from the owner:
- Signalbot's way, accepting small behaviour changes, each asked.
- `/command` only.
- Typed commands run direct (no model call).
- The model answers plain questions through Signalbot's Yahoo and Sharesight connectors, plus finbot's one model
  tool, `watchlist`.
- finbot keeps its own Yahoo, Sharesight, Short Man and Simply Wall St access.

## What Signalbot (b6091c1) gives a plain server today (verified)
- **Transport:** Streamable HTTP (`url` + `headers`) or stdio, MCP `2025-06-18`.
- **`chat_commands`:** `tool`, `direct`, `timeout` (15 s default, ≤ 2 min), fixed `args`, one varying `arg`
  (≤ 200 runes), `values`, `require_arg`, `example`, `resource` (`mcp.go:68-89`, `plain.go:99-119`).
- **No identity:** a call carries no chat and no sender (`plain.go:22-26`). `initialize` names the networks.
- **Answers:** ≤ 4000 runes and ≤ 4 PNGs. An empty answer posts "<title> had nothing to show.". Up to 2 direct
  calls at a time.
- **Rerun buttons:** one highlighted button per `values` entry, edited in place, kept across restarts
  (`rerun.go`). Only one argument varies.
- **Feeds:** `{identity, kinds, items}` read every 30 s. Each item is posted once per subscribed chat; chats toggle
  kinds (`/alerts`, renameable), group admins decide, DMs are auto-subscribed, posts are silent
  (`feeds.go`, `docs/FEEDS.md`).
- **`/schedule`:** runs a `/command` as if typed. It repeats hourly to yearly, in `TZ` or at a fixed offset. It is
  made in a DM by `SCHEDULE_ALLOWED_USERS` (admins and mods), owned per user.
- **Markup:** Markdown converted per network, with no escape. Signal shows link URLs raw.

## Decisions
**Product**
- **One owner watchlist** shared by every chat (ecobot's way; the server knows nothing of chats). Reports cover it
  plus the Sharesight holdings.
- **`/watchlist` is gated to admins and mods** (viewing and changing) by Signalbot. `del` takes several tickers.
- **Event reports go to finbot's feed:** trades, rating, milestone and threshold movers (midsession, premarket,
  close).
  - finbot's own timer decides when to check: Sharesight polling, market closes in their zones.
  - The timer is administered in `settings.conf`: one setting per check, in finbot's schedule English with a zone
    (e.g. `feed_trades=every 20 mins from mon 9am to sat 3pm Sydney`, `feed_movers_us=weekdays at 4:30pm New
    York`). The defaults are today's catalog times, applied on SIGHUP, read by `lib/when.py`.
  - Signalbot posts each event once to each subscribed chat. Feed DMs start off.
- **Clock reports go to `/schedule`:** performance, periodic movers, earnings, shorts and reminders, each run at
  the time a chat chooses. There are no server-declared defaults: Signalbot may run without finbot, and many chats
  aren't about finance. Converting jobs prints the `/schedule` commands to enter in each chosen group.
- **Buttons:** every finbot button is ported (periods, pickers and pages, treemap groupings, compare ticks,
  watchlist Edit) through Signalbot's existing addon button format, opened to plain servers. finbot's ≤ 64-byte
  data stays as it is. On Signal, typed forms plus a hint line.
- **Quiet and failed scheduled runs:** a quiet run posts nothing; a failed one DMs its owner. All finbot answers
  are silent where the network allows (Telegram, Discord).
- **Markup is the network's:** finbot always writes the same Markdown, links included, and each Signalbot network
  decides how to render or strip it, previews included (as finbot's own architecture leaves it to each dialect).
  On Signal, Signalbot keeps a link's URL in short replies but drops the URLs from a message with many links.
- **Finding commands:**
  - `/<command> help` shows a command's help text and its aliases. Its first line is the menu description.
  - `aliases`: compare, history, profile, dividends, premarket, session.
  - finbot's full help as `/finhelp`, and finbot's commands in Signalbot's `/help` intro.
- **Kept:**
  - the pinned monthly earnings report;
  - a general nth-birthday wish, as a Signalbot `/schedule` text placeholder `{years since YYYY-MM-DD}` (giving
    "4th"). For example, `/schedule "🎂 Happy {years since 2022-08-18} birthday, Sam!" 2027-08-18T08:30 every
    year` works in any chat. finbot's reminders, the birthday included, become `/schedule` texts;
  - podcasts **move into Signalbot** as a general RSS/Atom notifier: any feed URL a chat follows (podcasts, blogs,
    releases, news), each new item posted once, per chat; finbot's podcasts report leaves finbot:
    - its own command, not `/schedule`: `/rss add <url>`, `/rss list` (the chat's feeds numbered, each by its
      feed's title), `/rss del <number>`;
    - Signalbot polls each URL once for every chat that follows it, and a feed added now posts nothing old;
    - one poll interval for every feed, `RSS_INTERVAL` in Signalbot's config (a duration, default `15m`, at least
      `1m`): no per-feed timing and no quiet hours, an item posting when it is found, silent where the network
      allows; each fetch a conditional GET (ETag, Last-Modified), a feed that fails or answers 429 backed off;
    - `/schedule list` is split into groups under headings, as finbot's `/jobs` is: one per command it runs,
      reminders (plain texts) last (the RSS feeds as a group there: cancelled);
  - the `/AAPL` shortcut, through a Signalbot catch-all.
- **Migration:**
  - all chats' watchlists are merged into the owner list;
  - a util prints each chat's jobs, defaults and added alike, as `/schedule` commands to enter in the chosen
    group;
  - the feed's event log is seeded from the newest per-chat records, so cutover posts no old events;
  - Signalbot takes the tokens at each network's cutover.

**Technical**
- **The mcp SDK** (pinned, as ecobot), Streamable HTTP at `/mcp`, a bearer token per client (`AUTH_TOKENS`,
  generated if unset), and allowed Host headers. OAuth comes later, if remote connectors are wanted.
- **One process:**
  - `bot.py` starts the MCP server in a thread with its own asyncio loop. Handlers run finbot's threaded code via
    `anyio.to_thread`, so `cache.lock` and `state.edit` stay valid.
  - finbot runs from a venv with `--system-site-packages`: Debian's packages plus the SDK.
  - The SDK goes in `requirements-optional.txt`, imported only inside the MCP mode.

## Signalbot changes (to make after the branch merges; push access to robdevops/signalbot needed)
| Change | Where | Size |
|---|---|---|
| **Done** (robdevops/signalbot#43, merged as 4179034): RFC 9557 times (`2026-12-01T16:30[America/New_York]`), cities in brackets (`16:30 [New York]`), zone kept through DST, named in the list | `internal/features/schedule/when.go`, `parse.go`, `schedule.go` | M |
| ISO 8601 duration repeats (`every PT20M`, `every 20 minutes`), weekday sets, half-year | same | M |
| `/schedule on|off N` | `schedule.go` | S |
| `Message.Scheduled`, sent as `_meta` scheduled on plain calls; a scheduled empty result posts nothing, and a failure DMs the owner | `schedule.go`, `bot/host.go`, `mcp/plain.go` | S |
| Scheduled calls queue for a slot instead of answering busy | `mcp/direct.go`, `plain.go` | S |
| **Done** (robdevops/signalbot#46, merged as 191f048): addon buttons for plain servers: the same `…/buttons` + `…/onPress` result `_meta`, plus `highlight` on `ext.Button`. A press calls onPress with `{"press": data}`, and its result replaces the post in place (as rerun); the post is saved in `mcp-posts.json` | `mcp/buttons.go`, `rerun.go`, `plain.go`, `addon/types.go`, `schema.json` | M |
| **Done** (#50, b727b15): feed option: DMs start off (`"dms": "on"` for the old way) | `mcp/feeds.go` | S |
| Server key `silent` | `mcp.go`, `plain.go` | S |
| Per-command `allowed` policy (`/watchlist` admins and mods) | `mcp.go`, `plain.go`, `kit/allow` | S |
| `help` and `aliases` keys on `chat_commands`: `/<command> help` answers the help text plus aliases, and the first line is the menu description; command-only servers listed in the `/help` intro | `mcp.go`, `plain.go`, `bot/answer.go` | S |
| **Done** (robdevops/signalbot#48, merged as 4694d62): RSS notifier: `/rss add|list|del`; new items of any RSS or Atom feed URL a chat follows (podcasts included), posted once each, per chat, polled every `RSS_INTERVAL` (default 15m) | a new `internal/features/rss` | M |
| **Done** (#49, 4ebd12d): `/schedule list` grouped under headings (by command, reminders last; RSS feeds as a group cancelled) | `schedule.go` | S |
| **Done** (#50, b727b15): `/schedule` text placeholder `{years since YYYY-MM-DD}` (an ordinal) | `schedule.go` | S |
| **Done** (#50, b727b15): Signal: drop link URLs from a message with more than 3 links, for a server with `link_texts: true` | `internal/signal/markdown.go`, `send.go` | S |
| **Done** (#51, 46b802b), as a `/schedule` option instead: `pin`, keeping a schedule's last two posts pinned | `plain.go`, network senders | M |
| **Done** (#51, 46b802b): catch-all `fallback` chat command for unknown `/words` | `mcp.go`, `feature/command.go` | S |
| `oneMessage` checks the network's text limit (a bug for every plain server) | `rerun.go` | S |

## finbot changes
- **`lib/mcp_server.py`** (new), the SDK server:
  - auth and the host check;
  - one tool per primary command (`worker.slash_commands()`), each taking `{"text": …}`. A tool runs
    `worker.read` / `read_args` / `answered` through a collecting transport;
  - the `watchlist` model tool: read-only JSON in ecobot's description style;
  - `finbot://feed`;
  - the buttons `_meta` built from finbot's existing `Button` rows, with `onPress` the `press` tool, which runs
    `worker.process_callback`.
- **`lib/mcp_transport.py`** (new): a `Transport` registered in `delivery.REPLIES`. It gathers lines and `Chart`
  specs (drawn by `render.draw`) into text and `ImageContent`. Its `scheduled` comes from `_meta`, so
  `answer.Nothing` gives empty content on scheduled runs and its lines when typed.
- **`lib/dialects.py`:** a `Markdown` dialect (`**`, `_`, `~~`, `[t](url)`), with `escape` as `html.unescape`
  only, the same for every network.
- **`lib/watchlist.py`:** one list for every chat. On the MCP path, Signalbot's `allowed` policy is the gate;
  finbot's own networks keep today's behaviour until retired.
- **`lib/feed.py`** (new): the event log (identity, string ids, kinds, `expires`, charts) that trades, rating,
  milestone and movers append to from finbot's scheduler (podcasts leave finbot). Their records become global.
- **`lib/jobs.py`:** keeps the system jobs and the feed's timers; chat jobs go when the networks retire.
- **`bot.py`:** starts the MCP thread when `MCP_BIND` is set.
- **New commands:** `/finhelp`, and `/watchlist add|del` taking several tickers (**done**).
- **Removed on the MCP path:** `podcasts`, the birthday reminder.
- **New utils:**
  - `util/signalbot_config.py` prints the `/etc/signalbot-mcp.json` entry: `url`, `headers`, `chat_commands`
    with `help`, `timeout`, `aliases` and `allowed`, `feed`, `silent`, `fallback`, `keyboard`, `allowed_tools`,
    `keywords`;
  - `util/migrate_signalbot.py` merges the watchlists, prints the jobs and seeds the feed's records: **done** (the
    feed's records, not its log: the log starts empty, and seeded records keep its first checks from repeating).
- **Config:** each new key lands in all three places:
  - startup keys (`MCP_BIND`, `AUTH_TOKENS`, `MCP_ALLOWED_HOSTS`): `Env`, `defaults/finbot.env` and the keys
    table;
  - settings (the feed timers, `feed_*`): `Settings`, `defaults/settings.conf` and `doc/configuration.md`.
- **Docs:** `doc/signalbot.md` (new), `doc/classes.md`, the README link. Docker installs the SDK from pip and
  publishes the port: **done** (`requirements-mcp.lock`, pinned with hashes; the port on the host's loopback,
  `doc/docker.md`).

## Phases
1. **Done (#44):** **Signalbot prerequisites**, once the branch is on `main`: scheduled flag and quiet runs, silent,
   `help` / `aliases` / `allowed`, the `oneMessage` fix.
2. **finbot MCP core:** the SDK server thread, auth, tools, Markdown, images, the one watchlist, the config
   generator.
   - Milestone: `/price AAPL 1y` answers in Signal and Telegram through Signalbot, and in Claude Code as a second
     client.
3. **Buttons:** addon buttons opened to plain servers in Signalbot, emitted by finbot.
   - Milestone: period buttons, compare ticks and watchlist Edit on Telegram, Slack and Discord.
   - Done in finbot: every answer's buttons in its `_meta`, the `press` tool, priming back on; the milestone is the
     owner's test through Signalbot.
4. **Done (#43, #45): Schedules:** RFC 9557 zones, durations, weekday sets, half-year, on/off, queueing are
   Signalbot's own `/schedule` now; nothing is left to build. Turning finbot's jobs into `/schedule` commands is the
   migration util (phase 6).
   - Milestone: the printed `/schedule` commands, entered in a group, post at New York's close through daylight
     saving.
5. **Done in finbot: Feed:** event log (`lib/feed.py`, `finbot://feed`), kinds per session for movers
   (`trades ratings records premarket midsession close`), checks on the `feed_*` timers, `/stockalerts`.
   - Milestone: a new Sharesight trade is posted once to each subscribed chat.
6. **Extras:** pin, the `{years since}` placeholder, the RSS notifier in Signalbot (podcasts and any other feed),
   Signal's long-link lists, the `/AAPL` fallback, `/finhelp`, `/<command> help`.
7. **Cutover**, per network: migrate, hand the token to Signalbot, switch off finbot's listener for it. The
   network's code is retired once all three are done.

## Verification
- **Tests:** `.venv/bin/python -m unittest discover -s tests -b` stays green. A new `tests/test_mcp.py` drives the
  server offline through the SDK's in-memory client session, on the fixtures in `tests/common.py`. It covers:
  - every command's tool;
  - text and PNG blocks;
  - usage lines;
  - `Nothing`, typed and scheduled;
  - the buttons `_meta` and presses;
  - the feed's ids and expiry;
  - auth refusal;
  - a check that every `Command` is a tool or listed as left out.
- **Other networks unchanged:** `util/record_outputs.py --against <base>` shows no difference for Telegram, Slack
  and Discord until each is retired.
- **A blocked-import test** starts finbot without the SDK installed (the optional-library rule).
- **By hand:**
  - point Signalbot's `MCP_CONFIG` at the printed entry and check commands, buttons, `/schedule` with
    `[America/New_York]`, and `/alerts` kinds on each network;
  - connect Claude Code or MCP Inspector with a bearer token, as a second client.
- **CI:** green, including the docker job's import of the new modules.
