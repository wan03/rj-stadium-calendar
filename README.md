# Raymond James Stadium calendars

Every event at Raymond James Stadium (Tampa, FL) as subscribable calendars,
split by event type, with pop-up alerts 3 h and 1 h before each start.
Built for iPhone/Apple Calendar; the feeds work in any calendar app, though
Google and Outlook ignore alerts embedded in subscribed calendars.

Not affiliated with Raymond James Stadium or the Tampa Sports Authority.
Event data comes from the stadium's public website.

`build_feeds.py` reads raymondjamesstadium.com once a day and writes static
files to `public/`:

| file | what |
|---|---|
| `all.ics` | every event |
| `bucs.ics`, `college-football.ics`, `concerts.ics`, `motorsports.ics`, `other.ics` | one feed per type: subscribe only to the ones you want |
| `index.html` | the page to open on the phone: tap-to-subscribe links + how to keep or switch off the reminders |
| `events.json` | state: keeps finished events visible for 60 days after they drop off the site |
| `test.ics` | only with `--test-event HOURS`: one fake event to check the alerts on a real iPhone |

Standard library only (Python 3.9+).

```sh
python3 build_feeds.py --dry-run          # parse and print, write nothing
python3 build_feeds.py --out public       # write the feeds
python3 build_feeds.py --out public --test-event 3.5
```

## Hosting

Hosted on GitHub Pages: `.github/workflows/update.yml` runs the script every
morning with `--out docs`, commits the result, and Pages serves the `docs/`
folder (Settings → Pages → Deploy from branch → `main` / `docs`). Run it by
hand from the Actions tab ("Run workflow"). GitHub emails the repo owner when
a run fails.

Any other HTTPS static host works too: serve the output folder and run the
script daily, for example with cron:

```cron
15 6 * * * cd /path/to/rj-stadium-calendar && python3 build_feeds.py --out /var/www/rj >> build.log 2>&1
```

URLs must stay stable once someone subscribes; moving the host means
subscribing again.

## When it breaks

- The script refuses to overwrite the feeds if fewer than 3 events parse or
  over half the pages fail (site redesign). Subscribed calendars keep the last
  good copy; the run exits non-zero (2 = site unreachable, 3 = parse failure).
- An event in the wrong feed: edit `TYPE_RULES` at the top of the script.
- A new start-time label: edit `START_LABELS`.
- Start time "TBD" on the site: the event shows as all-day "start time TBD"
  with no alerts, and becomes a timed event with alerts once the site posts
  the time (same UID, updates in place).
- Multi-day events ("February 26-28") become one event per day at the listed
  start time.
