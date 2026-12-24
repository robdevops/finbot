# Signalbot, or any MCP client

finbot can run as an MCP server: [Signalbot](https://github.com/robdevops/signalbot) then answers finbot's commands on
Signal, Telegram, Discord and Slack, and any other MCP client (Claude Desktop or Code, MCP Inspector) can call them too.
finbot's own Telegram, Slack and Discord bots keep working beside it.

## What it serves

Streamable HTTP at `http://MCP_BIND/mcp`:

- **A tool per command:** `price`, `movers`, `performance`, `holdings`, `treemap`, `watchlist`, `stock` and the rest
  (every slash command but `/jobs`, whose reports Signalbot's `/schedule` runs). Each takes `{"text": "<the words after
  the command>"}`, and optionally `{"command": "<one of its other names>"}` where the name says what it does
  (`premarket` for `movers`). The answer is what the command would post in a chat: its text in Markdown (Signalbot
  renders it as each network does), then each chart as a PNG (at most 4). The text is at most 8,000 characters, Signalbot's cap, which each network splits into as many messages as it needs; a longer one is cut there, with a last line saying so (✂️ Cut short). Arguments it can't take answer its usage;
  a failure answers its one line, as an error. These tools are for the bot that calls them, not its model.
- **Buttons:** an answer with buttons (a chart's periods, the pickers of `/price`, `/holdings` and `/treemap` typed
  bare and their pages, the compare ticks, the watchlist's Edit) declares them in its `_meta`, and Signalbot shows them
  under it where the network has buttons (Telegram, Discord, Slack; on Signal, type the command with its argument,
  `/price aapl 1y`). A press calls the **`press`** tool, for the bot alone as the commands are, with the button's
  data, and Signalbot edits the message to its answer: the chart for that period, the next page, the ticks. What a
  press can't do (a ninth ticker, too few prices for a period) shows on the button for a moment, the message left as
  it is. Who may press is the command's `allowed` in Signalbot, so the watchlist's Edit is for a group's admins and
  mods.
- **`followed_stocks`**, the model's one tool: the watchlist and what reports cover (it and the Sharesight holdings), as
  JSON, read only.
- **Scheduled runs:** a call that Signalbot's `/schedule` makes (its `_meta` says so) of a report with nothing to show
  (no trades, nothing moved) answers nothing at all, so nothing is posted; typed, the command says there's nothing.
- **Signalbot's catch-all:** `/AAPL` reaches the `stock` tool as `/stock aapl`. Only a stock finbot can show is
  answered; any other word answers nothing, so Signalbot gives it to its model as an unknown command.
- **One watchlist:** every MCP client shares one watchlist (the chat key `mcp:owner`), which `/watchlist add|del`
  changes and every report covers with the holdings. finbot's own chats keep their own lists.

- **The event feed:** new Sharesight trades, analysts' rating changes, record highs and lows, and the movers
  premarket, mid-session and at the close, posted as finbot finds them (below).

A report that remembers what it has told a chat (trades, rating changes, record highs) remembers it once for every
MCP client, as they share one chat: a `/schedule` of `/trades` in two groups posts a new trade only in the first whose
schedule runs. Follow those with `/stockalerts` instead, which posts each to every chat that turned it on; the feed
keeps its own record, so a `/schedule` of the same report takes nothing from it.

## The event feed

finbot checks for events on its own timers, the `feed_*` settings (`doc/configuration.md`), and keeps what each check
finds as an item of the resource `finbot://feed`, which Signalbot reads every 30 seconds and posts, once each, to the
chats that turned it on (Signalbot's `docs/FEEDS.md`). In a chat, `/stockalerts on` turns it on (a group's admins and
mods), `/stockalerts` shows what is on, and a kind turns that kind off or on again: `trades`, `ratings`, `records`
(record highs and lows), `premarket`, `midsession` and `close` (the movers). A mover comes with its bars chart.

- The checks are the default jobs' times: trades every 20 minutes from Monday 9am to Saturday 3pm Sydney (only with
  Sharesight set up), rating changes and record highs Tuesday to Saturday at 9am Sydney, and the movers at the US
  premarket, the Australian and US mid-sessions, and the Australian, Hong Kong, UK and US closes. Set one to another
  schedule as `.jobs add` takes one (`feed_rating=daily at 6am Sydney`; without a zone, the `timezone` setting's), or
  `off`, and reload.
- They run only where `MCP_BIND` is set, and cover the MCP chat's watchlist and the holdings, keeping their own record
  of what they found.
- An item is news for a day (trades, ratings, records) or three hours (movers); the log keeps the newest 200, and
  `DATA_DIR/feed/` their charts.

## Setting it up

1. In Docker, the image has the SDK already: follow [Docker](docker.md#signalbot-the-mcp-server) instead of steps 1 to
   3. On a host, install the SDK where finbot runs, beside its Debian packages (it isn't packaged by Debian):

   ```
   python3 -m venv --system-site-packages /opt/finbot/venv
   /opt/finbot/venv/bin/pip install mcp==2.3.0 uvicorn==0.54.0
   ```

   and run `bot.py` with that venv's `python3`. Without the SDK, finbot logs why and carries on without the MCP server.
2. In `finbot.env`, set `MCP_BIND` (such as `127.0.0.1:8770`) and restart finbot. With `AUTH_TOKENS` unset, finbot makes
   a token at its first start and keeps it in `DATA_DIR/finbot_mcp_token` (the log names the file, never the token);
   or set `AUTH_TOKENS` to one token per client, comma-separated. Every request must carry one as
   `Authorization: Bearer <token>`.
3. The server answers only the Host names `127.0.0.1`, `localhost` and the machine's own; behind a reverse proxy (for
   TLS, to reach it from another machine), add the proxy's name with `MCP_ALLOWED_HOSTS`. Keep `MCP_BIND` on
   `127.0.0.1` unless something else guards the port.
4. Print Signalbot's entry for finbot and merge it into Signalbot's MCP servers file (`MCP_CONFIG`,
   `/etc/signalbot-mcp.json`), under `"mcpServers"`:

   ```
   util/signalbot_config.py --url http://127.0.0.1:8770/mcp
   ```

   Its token is `${FINBOT_MCP_TOKEN}`: set that in Signalbot's environment to finbot's token, so the token is never in
   the file. Restart Signalbot.

The entry makes each finbot command a Signalbot direct command (no model call): `/help` is `/finhelp`, as Signalbot has
its own `/help`; `/premarket`, `/postmarket`, `/session`, `/dividends`, `/pe`, `/peg`, `/ps`, `/buy` and `/sell` run their
command as that name; `/compare`, `/history` and `/chart` are other names of `/price`, `/profile` of `/stock`;
`/stock` is the catch-all for `/AAPL`; `/watchlist` is for a group's admins and mods (Signalbot's `allowed`); answers
are silent where the network can be, and on Signal a list of links shows their texts alone. Signalbot's model is
offered `followed_stocks` alone. `/<command> help` shows a command's usage.

Reports on a schedule are Signalbot's `/schedule`: for example
`/schedule "/movers close" 2030-01-05 16:30 [New York] every weekday`, or `/schedule "/earnings" 2030-02-01 09:00
every month pin` for a pinned monthly earnings report.

## Moving a chat to Signalbot

`util/migrate_signalbot.py` prints, for each chat finbot has jobs for, what to type in Signalbot for the same: every
job that is on, its default jobs as well as those it added.

```
util/migrate_signalbot.py            # what to type in each chat, and the state changes it would make
util/migrate_signalbot.py --apply    # make them
```

- **In your DM with the bot:** a `/schedule` line for each report on a clock (performance, the top movers over a
  period, earnings, pinned as finbot pins it, shorts, the reminders) and each command a job ran, naming the group as
  Signalbot names it (Telegram's title, Slack's `#channel`, Discord's `#channel (server)`), asked of its network with
  finbot.env's tokens; `<group name>` where it can't be had, or with `--offline`. Each first run is the job's next.
- **In the chat itself:** `/stockalerts on` where the chat had event reports on (trades, rating changes, record highs,
  the movers premarket, mid-session and at the close: the event feed now), and a kind turned off again for one it had
  off; `/rss add` for a podcast it followed.
- **Not carried over, with a note:** a schedule Signalbot has no words for, and a one-off gone by. A `# note:` line
  under a command says where Signalbot runs it otherwise: a repeat within hours of a day (`every hour from 9am to
  5pm`) runs all day, Signalbot having no hours for a repeat; a monthly job on day 29 to 31 runs on a shorter month's
  last day; a repeat of minutes that doesn't divide a day moves from day to day. Type the command line alone.
- **`--apply`:** merges every chat's watchlist into the MCP chat's, and seeds the event feed's records from every
  chat's, so its first checks post nothing a chat was told already. Run it with finbot stopped: both write the same
  state files. Where chats knew different ratings of a stock, the feed takes the first chat's, and may post a change
  some chat was told already, once. A second run has nothing to do; finbot's own
  chats keep their jobs and records until their network moves. `--chat KEY` prints one chat alone.

## The log

One line per HTTP request (`MCP 127.0.0.1: POST /mcp tools/call price -> 200 in 0.31s`), and a refusal with why (no
token or a wrong one, a Host not allowed); never a token, nor the words a tool was given.
