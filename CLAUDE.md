# finbot: how to work in this repo

## Iterating (auto mode)
The owner chats back and forth; every message that asks for a change gets a change.
1. Make the change, run the tests (`.venv/bin/python -m unittest discover -s tests -b`), fix what breaks.
2. Commit (with the attribution trailer) and **push to the work branch** (`git push -u origin <branch>`). Do this every iteration, so the branch always holds the latest working state. If a PR from the work branch is open, update its title and description in the same iteration (see below).
3. Reply briefly: what changed, test result, and the pushed commit's short hash.

## The work branch is the dev branch
The work branch named in the session instructions (`claude/...`) is the persistent dev branch. The owner's test environment pulls it and restarts the service, so:
- **Never rewrite the work branch's history, and never reset the branch after a merge**: no reset to `main`, no rebase, no amend of pushed commits, no force-push. A force-push breaks `git pull` on the test environment. After a merge, leave the branch as it is.
- If the owner wants a fixed name such as `dev`, they will say so; only push to another branch with their explicit permission.

## Pull requests from the work branch
An open PR takes in every commit pushed to its branch, so a PR opened for one small change can merge far more under its old title (#35 was titled as a CI tweak and merged 14 review fixes). The merge commit on `main` keeps that title for good.
- Before each push, check for an open PR from the work branch. If there is one, update its title and description so they cover every commit it now holds, not only the change it was opened for.
- Never make such a PR mergeable (resolve its conflict, merge `main` into it, enable auto-merge) while its title or description is out of date.
- To merge: `main` takes only a branch that is up to date with it and green on every CI job. Merge `origin/main` into the work branch (a merge commit, never a rebase), run the tests, push, wait for CI on that head, then merge the PR with a merge commit.

## Facts
- Python 3.13.5; tests are offline and need no network (`tests/`). CI runs them on the latest 3.x and 3.13.5, and
  its `docker` job builds the image (`Dockerfile`, Debian's packages), imports every module in it, draws a chart in
  it and starts it as `compose.yaml` does; all except for pull requests that change only README.md, CLAUDE.md, `doc/*.md` or `img/*.png`
  (install, compile, tests and the build are skipped; the allowlist in `.github/workflows/ci.yml` must never include a
  path a test reads). This cloud environment cannot reach `deb.debian.org`, so only CI builds the image.
- Production runs the Debian system packages; `requirements.txt` is for pip/uv users and CI. The MCP server's SDK and
  uvicorn are in no Debian package: the Docker image installs them from pip, every library pinned with its hash in
  `requirements-mcp.lock` (its mcp and uvicorn at `requirements-optional.txt`'s versions: a test checks). The libraries in `requirements-optional.txt` are each imported only
  inside the code of the mode that needs it, never at module load (a test starts finbot with them all blocked).
- A new setting goes in three places: a `Settings` field with its default (`lib/config.py`; its type says how it is
  read), `defaults/settings.conf` (commented out at its default, `#key=value`: the template sets nothing, and finbot
  never reads it), and the settings table of `doc/configuration.md`. The tests catch a key
  missing from the template or a default that differs, but not the docs (no test may read README.md or `doc/*.md`: CI
  skips the tests for a change to the docs alone). A new startup key is likewise an `Env` field with its default
  (`STARTUP_KEYS` comes from them), a line of `defaults/finbot.env`, and a row of the keys table.
- If Yahoo and Sharesight are unreachable (the cloud environment's network policy can block them), check behaviour
  against the offline fixtures in `tests/common.py`.
- For a refactor, `util/record_outputs.py` (or `--against COMMIT`) records what every command, button and scheduled
  report posts, for this tree and for HEAD in the same run, and prints the steps that differ (exit status 1 when any
  do). A change to how the tests capture output goes in `tests/common.py`'s `REAL_SENDING`, which the tool puts back to
  record real requests.

## Code map (open the one file you need)
- `bot.py`, which puts the networks together: the WSGI entry (`route()` by path to a network's `WEBHOOK`, verify, parse,
  then a thread of `lib/worker.py` per message or button press), served by waitress only when some network's webhook is
  set; the pull listeners that finbot.env asks for (`listeners()`), a thread each; each network registered at start
  (Telegram's webhook set or deleted, and its menu; Discord's slash commands); plain threads, no gevent; SIGHUP reload
  (settings.conf, then the jobs, which follow its `country_code`) and SIGUSR1 cache flush, each in a thread. `bot.take(network, update)` takes an update however it arrived, and is the
  one place a press is acknowledged (the worker never does); the same button pressed again on the same message within a
  minute is acknowledged without a toast and dropped (`worker.repeated`, an `inbound.Recent` as the repeated updates
  and messages are; a press that failed is forgotten,
  `worker.forget`), and a press refused goes no further, its refusal told to the presser alone (`acknowledge` with
  alert: Telegram's alert, Slack's `chat.postEphemeral`, Discord's ephemeral answer): a ninth tick (`buttons.refusal`)
  or a button of an `admin_only` command by someone the `admins` setting does not name (`worker.refused_press`; a
  message calling one gets a refusal in `process_request`; closed as
  finbot ships: `.jobs`; the `admins` setting, or the chat's own administrators, asked of the network by
  `Transport.administers` and kept five minutes, asked once more where its connection fails (`net.twice`), a failure
  never kept as a no: the last answer stands; a Telegram DM by the groups' own answers; `inbound.Message.ids` is who a
  sender is, never their name). An answer the
  network must have before any reply (Discord's deferred interaction) carries the work in its `then`: started once the
  HTTP answer is sent (`bot.Sent`) or, over the gateway, posted to its callback.
- Each network in three modules, flat in `lib/`. `<network>_common.py`, what both ways in share: the API calls (`call`,
  `try_call`; each waits out a rate limit once, `net.patiently`: Telegram's and Slack's answers read by
  `net.ok_answer`), the reader of its updates (`READER`: a `Message`, a `Press`, a `Suggest` or a `Response` given
  straight back; `acknowledge(event, text, alert)` where the network waits for that: Telegram's toast, Discord's
  interaction answer; `bot.take` works out a press's text) and its bot (`TelegramBot`, `SlackBot`, `DiscordBot`).
  `<network>_webhook.py`, the HTTP mode: the finbot.env key of its URL (`URL`, whose path `path()` gives), its secret
  headers and fields (redacted in the log) and how a request proves itself (`WEBHOOK`; `secured()` says finbot.env has the
  token, signing secret or public key for that: without it the network is turned off, `bot.unsecured()`, its URL served
  by nobody and its network not started). The pull mode's persistent
  client, handing its updates to `bot.take`, wanted where finbot.env has its keys (`TOKENS`) and no webhook URL
  (`WEBHOOK_URL`): `telegram_longpolling.py` (`TelegramPoll`: getUpdates), `slack_websocket.py` (`SlackSocket`:
  Socket Mode), `discord_websocket.py` (`DiscordGateway`: Hello, IDENTIFY or RESUME, the heartbeat and its ACK; a close
  code that trying again cannot mend waits an hour, as 1000 identifies in a day get the token reset). bot.py calls each
  network's `start(commands)` as it starts, in both modes, from `worker.slash_commands()`: `telegram_common.start`
  sets the webhook or deletes it, notes the bot's name and makes the menu; `discord_common.start` registers the slash
  commands and notes the bot's id. What no network owns: `lib/inbound.py` (`Message`, `Press`, `Suggest`,
  `Response`; the `Network` and `Webhook` bases), `lib/pull.py` (the `Listener` base, which waits longer after each
  failure in a row: `backoff`; `SocketListener`, a connection a round, and `WebSocket`, over websocket-client, for
  Slack and Discord), `lib/transports.py` (the `Transport` base, below).
- `lib/worker.py`: `COMMANDS`, a table of `Command(names, handler, usage, section, buttons, percent, period,
  keywords, words, takes, job)`, which also makes `.help`, the commands a job may run (`job_commands()`, each a
  `CommandJob`: every one but those that change something, `job=False`, and those a report runs, `REPORTED`; stored
  under its `key`, `.price`'s as compare, `STORED`), the Telegram command keyboard (`KEYBOARD`, which
  `telegram_common.keep_keyboard` gives each DM after a command where it has another or none, and after /start and
  /help again, as a keyboard a person cleared comes back no other way), and
  `slash_commands()`, which every network gets (Telegram's menu, Slack's manifest from `util/slack_manifest.py`,
  Discord's registered commands); `suggest(chat, text)` completes a slash command's arguments as they are typed
  (Discord's autocomplete), from the cache alone, offering what a command `takes` (tickers or portfolios). `read()`
  finds the command by its whole name, the longest that matches (any other first word that may be a ticker is
  `.SYMBOL`, that word its one word), and `read_args()` its `Args`: a percent, a period, a keyword and an option (`.ratio`'s
  ratio, `.pe` and `.peg` its names) from either end, the words between. `answered()` runs a message's command and a job's alike: more or fewer words than its `words`
  (`Command.fits`), or a handler's `Usage`, get its usage; an Answer is the reply (Nothing never in a job's run); a
  handler gets a ticker with `ticker(args)`. `Request(dest, user, bot_name)` (`request.reply(lines, chart,
  buttons)`); each command gets the typing notice while it works. `process_request(message)` answers a message
  (`delivery.answering` is where), and `process_callback(press)` a press, by its handler (`pressing()`: `menu_press`,
  `pick_press`, `watchlist_press`, `chart_press`), its Answer a plain reply and any other failure reported once.
- `lib/mcp_server.py`: finbot as an MCP server (doc/signalbot.md), for Signalbot or any MCP client, where `MCP_BIND`
  is set (`start`, from bot.py: `serve` in a daemon thread, its own event loop, uvicorn): a tool per slash command
  but /jobs, `{"text", "command"}`, run by `run` as a chat message would be through an `McpBot`
  (`lib/mcp_transport.py`, the chat `mcp:owner`, one watchlist for every client; the `Markdown` dialect, named `mcp`),
  its posts the answer (`content`: the texts, then the charts' PNGs), the last post's buttons in its `_meta`
  (`declared`, pressed through the `press` tool: `press`, a handler of `worker.pressing` on an `McpBot`, whose edits
  are kept as posts; what it can't do a toast); the model's `followed_stocks`; `_meta`'s
  scheduled (nothing to show answers nothing) and fallback (Signalbot's /AAPL: only a report is answered); the bearer
  token (`AUTH_TOKENS`, or `TOKEN_FILE` in DATA_DIR) and the Host (`MCP_ALLOWED_HOSTS`). The SDK and uvicorn are
  imported inside its functions only. `util/signalbot_config.py` prints Signalbot's entry for it, and
  `util/migrate_signalbot.py` each chat's jobs as Signalbot's commands (from `jobs.chat_jobs_of`, a chat's jobs as the
  scheduler builds them), with `--apply` the watchlists merged into `mcp:owner` and the feed's records seeded. The event feed:
  `lib/feed.py`, a log (`finbot_feed.json`, its charts in `DATA_DIR/feed`) served as the resource `finbot://feed`, its
  charts by the `feed_chart` tool; its checks, `lib/reports/feed.py`, system jobs where `MCP_BIND` is set
  (`jobs.feed_jobs`, each on its `feed_*` setting), run an event report into a `FeedBot` (`lib/mcp_transport.py`, the chat `mcp:feed`: its own record, the
  MCP chat's watchlist, `watchlist.SHARED`) and append what it posts as one item.
- `lib/reports/`: what finbot says. Scheduled (each has `run(chat, **kwargs)`, which posts to the chat, a command's or
  a job's (a system job's takes none); one whose job takes arguments has `job(argv)`, their parser, and `ARGUMENTS`,
  what `.jobs add` lists, and one without takes none (`jobs.job_args`, `jobs.takes`; `reports.optional_days` for a
  number of days); one with period buttons returns what they carry, `(kind, args, shown)`, which the worker primes): `movers
  performance trades shorts earnings rating milestone message podcasts cleanup sharesight_warm yahoo_warm` (`jobs.RENAMED`:
  a job stored under an old name runs under the new, as `price` does as `movers`, and `cal` with its earnings or
  ex-dividend argument as `earnings`, which posts both; `jobs.OLD_KEYS` for a default job's old keys in a chat's record;
  both rewritten in JOBS_FILE once, as it is read and changed: `jobs.clean`). trades, rating,
  milestone and podcasts keep a record per chat of what they told it (`state.load_for`, `state.edit_for`), added to only
  by a scheduled run (`delivery.interactive(chat)` is false). A report with nothing to show raises `answer.Nothing`,
  which its runner (`worker.answered`, `Scheduler.execute`) posts only to a command or a button
  (`delivery.interactive(dest)`); a job's run, on schedule, Run now or `.jobs run`, posts nothing. Chat-only
  (`prepare_*`): `about` (.help, and the .jobs menu's screens:
  `jobs_screen`, `add_screen`, `next_screen`), `history` (.price, also called .compare and .history: one stock's line, or
  two to eight rebased), `holdings` (.holdings .who .treemap .watchlist), `profile` (.SYMBOL), `rankings` (.marketcap .ratio
  .beta .buy .sell).
- `lib/delivery.py`: `Report(lines, chart, buttons)`, the destinations (the chat that asked, or a chat by its key with
  `chat(key)`, as its network's bot), `deliver(dest, report)` (a chart refused goes again with its heading alone as the
  caption, the lines as text after it), the one-line error report (to its chat; one that belongs to no chat only
  logged). A caption is cut to fit as the network counts it (`Dialect.visible`: Telegram's in UTF-16 code units).
  `lib/transports.py`: `Transport`, the base of each network's bot, every one taking charts and buttons: splitting
  (`CHUNK_GAP` between messages, the network's), captions, charts, buttons, edits (`edit_lines` splits an edit too
  long for one message; `edit_chart` cuts the caption and hands each bot's `replace_chart` the PNG), whether a chat
  is a direct message (`dm`), the chat's key (`chat_key`, `split_key`), and the typing notice (`start_typing`: after
  half a second; Slack's ⏳ on the message), which `text()` and `chart()` stop before posting. Each bot's `post_text`
  and `post_chart` (the PNG's bytes) raise when they fail, `MaybeSent` where a chart's post timed out, and
  `Transport.sent` logs it and gives the answer, `MAYBE_SENT` or None, after sending once more a request the server reset (`net.was_reset`: an idle connection; `net.fresh` drops a host's idle for 20 s before a request); `edit_buttons` changes a message's buttons
  alone where the network can (Telegram, Discord). `DiscordBot`: a slash command's first message replaces its "thinking…" through
  its `interaction` (application id/token), and a pressed message is edited through the press's. A chart the network
  has already (the same PNG) goes by its id, not uploaded again: Telegram's file id (`telegram_common.with_photo`, a
  cache file by chart and bot), Slack's upload of the last 30 minutes (`SlackBot.showing`); a period pressed again
  within 30 minutes of being shown in the chat is not even built (`reshow`, by chat and period: Telegram, Slack). The
  other periods and portfolios that priming draws go ahead to a private chat where `telegram_preload_chat` or
  `slack_preload_chat` names one (each bot's `PRELOAD_CHAT`; `delivery.Preloader`, handed each chart as it is drawn:
  `Transport.preload`, the same on both networks, `PRELOAD_PARALLEL` uploads at a time (`preload_slots`), each
  starting `preload_gap` after the last began).
- `lib/reports/pick.py` and `PickPress` (`lib/buttons.py`, `pick_button`): the buttons of `.treemap .holdings
  .price` typed bare, or so run by a job, their usage bracketing what they are about (`worker.picker`,
  `pick_press`): the first answer at once (the first portfolio, or price's biggest holding: `sharesight.largest()`, read from
  what each holdings report noted in US dollars, `LARGEST`, summed over portfolios, else the first ticker; price's `+`, ending its period
  row, opens the ticker picker, and `OK` draws the ticks), the buttons kept under it and every press re-editing the answer from
  `shown` (an item's number plus one; compare's tickers, `pick.pack`), but a tick or a page of tickers its buttons alone
  (what a press asks for is its act, a letter of `buttons.ACTS`: the screen it shows, what its number is, whether it
  changes the buttons alone, its toast; `m`, and `n` under a note, which the next press takes away), 32 items a page
  (`pick.layout`; fewer where the network holds few rows of buttons, `Dialect.room`: Discord's five) turned by
  `◀` `▶` under the ticker picker, its list of items checked by checksum (`buttons.checksum`, as the `.jobs` menu's list
  is), `.price`'s ticks (up to `buttons.MAX_PICKED`, 8) a bit each in the data's mask, their buttons and the `.watchlist` Edit's
  built by `pick.ticker_buttons` and `buttons.page_buttons`, one more refused (act `f`, its `refused`: `buttons.refusal`, in
  `bot.take`); a treemap primes its other charts (`pick.treemaps`), and every chart with period buttons its other
  periods (`charts.periods`, by `worker.prime_periods` after `.price`, `.movers`, `.performance`, `chart_reply` and the
  pickers), both in a thread (`charts.prime_in_background`: `charts.prime`, which logs a chart with nothing to draw at
  debug); neither for a scheduled run.
- `.watchlist` typed bare has an Edit button (`pick.watchlist_screen`, `worker.watchlist_press`: a `PickPress` of command `w`, its
  acts `e`, `d` and `p`): its tickers red as they are pressed (struck through in the list), Delete deleting them; a treemap's
  menu of groupings is built from `buttons.GROUPS`, `holdings.GROUPED` unless one is chosen; the `.jobs` list strikes through the jobs that are
  off (❌), and Edit draws their buttons red. The `.jobs` menu's screens: top, Edit, Run, Upcoming and Add's steps; typed
  `.jobs enable`, `disable` or `delete` alone opens Edit.
- `lib/buttons.py`: `Button`, drawn by its look (`look(button)`: a toggle's `tone`, `ON` or `OFF`, else `ACTIVE` for the
  one shown now), which each network maps through its `STYLES` (Telegram's `style` primary/danger, Slack's
  primary/danger, Discord's 1/4: ON and ACTIVE are the network's selection colour); `tone(on)` makes a job's or ticker's, red only when off; a picker screen's buttons come
  from `pick.press_button`; rows of buttons (`chunks`) and every menu's ◀ ▶ (`page_buttons`); a chart's period buttons
  (`keyboard`), the `.jobs` menu's (`menu_button`, a `MenuPress`), what a pressed button's data asks for (`parse`), and the
  toast it gets at once (`toast`); each transport draws them, and Slack and Discord take a button's data as its id, so
  it is unique in a message.
  `lib/charts.py`: a chart with period buttons, built by its kind's builder (`build`: lines and a chart) for the
  command's first view (`worker.chart_reply`) and for each press, its period when none is typed `buttons.DEFAULT_PERIOD`.
- `lib/dialects.py`: each network's markup and what a message holds: its text, a chart's caption, its rows of buttons
  (`button_rows`, from which the menus and pickers size their pages: `room()`). `lib/markets.py`: one table by market code (flag,
  currency, Yahoo suffix, Google code; Sharesight's codes, so TSE is Toronto), `code(name)` for any name an exchange
  goes by, and `flag(letters)` a country's. `lib/formats.py`: names, units, dates, percents in words. `lib/links.py`:
  stock links, and every other site's page a report links to (Sharesight's portfolios and holdings, Short Man's).
  `lib/render.py`: every chart, `Chart` specs and `draw()`.
- `lib/yahoo.py lib/sharesight.py lib/shortman.py lib/simplywallst.py`: data sources, each request through `net.answer`
  (an outage, `requests.RequestException` alone, a redacted RuntimeError; a 429 with Retry-After waited out once) and
  `net.json_answer` (a body that is not JSON, a RuntimeError). Yahoo's, Sharesight's and Short Man's answers
  are cached in `DATA_DIR/cache` as sent, not parsed, so a parser fix needs no flush (`cache.cached`); Yahoo's cookie
  and crumb and Sharesight's token are kept whatever the cache setting, and renewed when refused; `util/flush.py`
  deletes cache files by when they were written (`--before`/`--after TIME`, or `all`), never the state.
  `yahoo.symbol(typed)` is Yahoo's symbol for a ticker as written, tried on the local exchange (`exchange_suffix`)
  when Yahoo does not know it bare: every ticker a chat gives goes through it. `sharesight.portfolios(name=None)` gives
  `Portfolio` objects: `holdings()`, `tickers()`, `gain(days)` (the portfolio's), `trades(days)`. Sharesight is
  optional (`sharesight.configured()`): without its keys `tickers()` is empty, so reports cover the watchlist alone, and
  `portfolios()` raises `NotSetUp`, an answer. A holdings report (days 0) as it is fetched also notes what its holdings
  are worth in US dollars (`_note_values`, `yahoo.usd_rates`) for `largest()`; `note_cached()` does the same at start, in a thread (bot.py), from the
  reports already cached, only when `LARGEST` is missing: it survives a restart, and a warm job runs only on its schedule.
- `lib/log.py`: the log, by level (`error warn info debug`), as the `log_level` setting lets in, and `cut()`, which
  keeps a line that can run long (a request's, a chat message's) on one line, within the `log_width` setting;
  bot.py's `WholeLines` writes each line whole, whichever threads log at once. `lib/cache.py`: cache files (any may vanish at any time; one
  that does not parse is a miss); callers missing the same file at once wait for one fetch (`cache.lock`, which `state.edit` uses too). `lib/state.py`: state files in `DATA_DIR`, which must last;
  change one with `with state.edit(name, default) as data:`, never load-then-save; a file of one record per chat with
  `state.load_for(chat, name, default)` and `state.edit_for`. A chat's key is its network and id (`Transport.key`,
  `transports.chat_key`: `telegram:-1001234`), the same in both modes. `lib/watchlist.py`: each chat's watchlist (`tickers(chat)`), and
  `with_holdings(chat)`, the stocks a report in that chat covers; a report takes the chat from its destination.
- `lib/config.py`: `config.env` (finbot.env, fixed at start: `Env`) and `config.settings` (settings.conf, a new object
  on each reload: `Settings`), each key a field read as its type says; both files and the template are read by one
  KEY=value parser (`read_assignments`, `parse_assignments`). `lib/jobs.py`: the scheduler: each chat's jobs, the default ones and those it added (`JOBS_FILE`, by
  chat key: the defaults it switched off and those it removed, `'deleted'`, the jobs it added; a direct message's
  defaults start off, `'defaults': 'off'` with those switched on, and it is marked `'dm'`; `see` makes a chat known at
  its first command, a DM as `inbound.Message.dm` or `is_dm` says; `add`, `delete`, `toggle` (on, off, or flipped),
  `run`, `upcoming`, which `.jobs` calls through `jobs.current`; `parse_add` reads `.jobs add`),
  and the fixed `SYSTEM` jobs, its shared state under one lock (the record of runs written outside it, `save_runs`). A job is an action of `actions()`: a report module of
  `ACTIONS` (`message` among them) or a command of `.help` (`command_actions()`), with the arguments its `job()` takes
  as words, never a command line; one stored that is anything else is logged and left out. Each job runs in the bot's process, in a thread (`Scheduler.execute`), reported once if still
  running after `JOB_TIMEOUT` and left to finish (every request goes through `net`, with its timeouts: a test checks);
  each job's next run is worked out once and again only after it runs, so a tick costs little. `lib/when.py`: a job's
  `Schedule` (days, a time or a repeat, or a span across days, in a zone): `parse()` of the English a chat types,
  `describe()` (a zone named where it keeps another clock than the local one: `same_clock`), `next_after()` through
  daylight saving; `cycle()` the months of a quarterly or bi-annual one from its start month. `lib/catalog.py`: the default jobs (`ITEMS`), each with its
  name and schedule; the period of performance and movers follows how often it runs (`period_args`); an action renamed keeps
  its items' keys (`OLD_NAMES`: `price-weekly`), which chats' records name; the general reminders last (`message()`:
  a date each year at 8:30am Sydney, one country's with its flag), never a file: a chat adds its own with
  `.jobs add reminder`.
- `tests/common.py`: `FinbotCase` (offline fixtures). `self.command('.movers')` returns what was sent:
  `('text', lines)` or `('photo', size, caption)`. `wsgi_environ(path, body, **headers)` is a request for `bot.main`.
  `ProviderCase` runs the real parsers on the answers saved under `doc/` (`sample`), as `Resp` and `serve` return
  them; `temp_dir(self)` is a directory removed after the test, `bare_environment()` the environment without finbot's
  settings.
- Which test file: commands and scheduled reports `test_reports`; failures, bad input, secrets in logs, signals
  `test_edges`; webhook requests, Slack events, slash commands and signatures, and the Slack manifest `test_inbound`;
  the pull modes `test_pull`; the Discord bot `test_discord`; Yahoo `test_yahoo`; Sharesight `test_sharesight`; posting
  to each network `test_sending`; Telegram's webhook and command menu `test_telegram_api`; job actions and arguments,
  the default jobs, the messages and DMs' jobs `test_schedule`; the scheduler, and `.jobs` and its menu in a chat
  `test_scheduler`; config `test_config`; charts `test_charts` (refresh goldens with `UPDATE_GOLDEN=1`); markets,
  formats, links, buttons, schedules (`lib/when.py`), cache and state files `test_util`; data dir `test_datadir`; the MCP server and Signalbot's entry `test_mcp`; log levels, request lines and whole lines `test_edges`; chunking, git_version, and the docstring, stdout, line-width and no-pandas
  checks `test_finbot`.

## Conventions
- Read settings as `config.env.<name>` / `config.settings.<name>` where they are used, never into a default or module
  constant (a reload must be seen); in tests, `self.env(...)` / `self.settings(...)` change them.
- A report is a list of lines. `service` is a dialect (`lib/dialects.py`), which equals the network's name: markup
  with `service.bold(text)`, `.italic`, `.strike`, `.link(url, text)`, user-written text through
  `service.escape(text)`, stock links through `links.finance_link(symbol, exchange, service)`. Tests pass `TELEGRAM`,
  `SLACK`, `DISCORD`.
- A command or report that cannot give what was asked (no such portfolio, no prices) raises `answer.Answer(*lines)`,
  which the chat gets as a plain reply; `yahoo.NoData` is one. Any other exception becomes a one-line ⚠️ error report.
  Nothing to show (no trades, no stock rated buy, nothing moved) raises `answer.Nothing`, an Answer that a job's run
  (on schedule, Run now or `.jobs run`) never posts (`worker.answered` for a command, `Scheduler.execute` for a report).
- Every function and method has a docstring, tests included (a test checks): one line where it fits, reworded rather
  than spilling a few words onto a second. Tabs everywhere (`.editorconfig`). Every line stays within 120 columns,
  tabs counting 4 (an edit quotes whole lines); a test checks all but README.md, CLAUDE.md and `doc/`.
- Log with `lib/log.py`, at a level, with print()'s arguments: `log.error` (failed and lost: a message not sent),
  `log.warn` (failed and got over: a retry, a fallback, a refused request), `log.info` (what finbot does: a message
  sent, a job run; `net` logs each request it sends), `log.debug` (cache misses, hits and writes; a priming's times per chart; the routine of a
  press: the press, its acknowledgement and the edit in place, sent with `logged='debug'` (but its POST line at INFO
  when it uploads a chart's image: Telegram's `with_photo`), and a success answered to
  a network). The
  `log_level` setting sets what reaches the log; `lib/config.py` prints its own errors (it loads before
  settings exist). Errors and warnings go to stderr, info and debug to stdout (`log.stream`; Docker's journald driver files them as err and
  info), each line starting with its syslog priority under systemd (`<3>`..`<7>`, `log.prefix`); the bot and its reports
  never `print` otherwise (a test checks), only the util/ tools, run by hand, do. The tests send every level to stderr
  (`log.SPLIT`).
- A report gives its chart as a `render.Chart` spec, not a drawing: `deliver()` draws it only for a chat that takes
  charts, through `render.draw()`, which caches the image by the spec's hash (and the drawing code's), kept until
  cleanup: a spec's image never goes stale. Every chart's subtitle ends with the date it shows, or the dates it spans
  (`formats.date_span`, `formats.change_span`; a test checks), which its title leaves out; the report puts the date
  in the spec, never the renderer, as an image is kept by its spec.
- A chart renderer in `lib/render.py` takes its `Chart` and is listed in `RENDERERS` by kind; it gets `@_drawn`, which
  draws one chart at a time (Pillow's fonts are shared by every thread). A chart is drawn on a `_Canvas`: its shapes at
  twice its size and reduced (at its own size, `scale=1`, where every edge is upright: bars, the treemap), then its
  text at its own size, above every shape, in DejaVu Sans from the system's fonts, its sizes in points as matplotlib's
  were, its widths measured as drawn (`measure`; `fitted` cuts a label short, `fit` shrinks it); an opaque colour goes
  through the plain pen (blending is four times slower), and every chart is saved as a PNG of 256 colours, each colour
  drawn in kept exact (`_exact`).
- A new command: a `Command` in `COMMANDS` (its names, and what its arguments may hold), whose usage, section and
  buttons make its `.help` lines and keyboard buttons, and the command list of `doc/commands.md`. A job may run every
  command of `.help`, so one that changes anything takes `job=False`.

## Saving tokens
- Run the tests quietly: `.venv/bin/python -m unittest discover -s tests -b` prints only failures (about 0.4 KB when
  green). One module: `.venv/bin/python -m unittest tests.test_reports -b`.
- README.md is short: what finbot is, a quick start, and links. The rest is in `doc/`, a file per topic: `commands.md`
  (the commands and reports, 16 KB: grep for the section instead of reading it whole), `configuration.md` (the keys
  and settings), `scheduling.md`, `caching.md`, `install.md` (a Debian host), `docker.md`, and a guide per network,
  `telegram.md`, `slack.md` and `discord.md`: a change to a network's setup or keys goes in its guide. `classes.md` lists every class by what it is for (keep it current when one is added, renamed or removed). `doc/yahoo/` and
  `doc/sharesight/` hold large API samples that the tests replay: inspect them with python, don't read them.
