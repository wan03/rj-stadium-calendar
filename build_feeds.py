#!/usr/bin/env python3
"""Raymond James Stadium events -> subscribable iCalendar feeds.

Reads the stadium's public "Upcoming Events" list, opens each event page,
pulls the date and start time (Kickoff / Show Start / Event Start), and
writes one .ics feed per event type plus an "all" feed. Every timed event
carries two pop-up alerts: 3 hours and 1 hour before the start.

Standard library only. Run once a day:

    python3 build_feeds.py --out public

Then serve the `public/` folder over HTTPS. `public/index.html` shows the
subscribe links.

Safety: if the site cannot be read or looks redesigned (too few events
parsed), nothing is overwritten, so the subscribed calendars keep their
last good copy. The run exits non-zero so the failure is visible.
"""

import argparse
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

SITE = "https://raymondjamesstadium.com"
LIST_URL = SITE + "/upcomingevents?format=json"
TZ = ZoneInfo("America/New_York")
USER_AGENT = "rj-stadium-calendar/1.0"

# Alerts, minutes before the start time.
ALERTS_MIN = [180, 60]

# Feeds: (file slug, calendar name). Order matters for the index page.
FEEDS = [
    ("all", "Raymond James Stadium – All events"),
    ("bucs", "RJ Stadium – Bucs"),
    ("college-football", "RJ Stadium – College football"),
    ("concerts", "RJ Stadium – Concerts & festivals"),
    ("motorsports", "RJ Stadium – Motorsports & Monster Jam"),
    ("other", "RJ Stadium – Other events"),
]

# Event type from the page title (first match wins). Edit here when the
# stadium books something new that lands in the wrong feed.
TYPE_RULES = [
    ("bucs", r"\bbucs\b|buccaneers"),
    ("college-football", r"\bbowl\b|reliaquest|gasparilla|\busf\b|\bbulls\b|outback|college"),
    ("motorsports", r"supercross|monster jam|motocross|\bracing\b|nascar|\bmx\b"),
    ("concerts", r"festival|\btour\b|concert"),
]
# No title match: a page whose start label is "Show Start" is a show
# (concert); anything else goes to "other".

# Start-time labels, most specific first.
START_LABELS = r"kick\s*-?\s*off|show\s*start|event\s*start|race\s*start|start\s*time|showtime"

DEFAULT_DURATION = dt.timedelta(hours=3)
KEEP_PAST_DAYS = 60          # keep finished events visible this long
MIN_EVENTS = 3               # fewer parsed than this = something broke

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}
MONTH_RE = "|".join(MONTHS)


# ---------------------------------------------------------------- fetching

def fetch(url, retries=2):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if attempt == retries:
                raise
            time.sleep(3)


def page_text(raw_html):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw_html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


# ----------------------------------------------------------------- parsing

def parse_dates(info):
    """'February 26-28, 2027' / 'April 30 - May 1, 2027' / 'June 11, 2027'."""
    m = re.search(
        rf"\b({MONTH_RE})\s+(\d{{1,2}})(?:\s*[-–]\s*(?:({MONTH_RE})\s+)?(\d{{1,2}}))?,?\s+(20\d\d)",
        info, re.I)
    if not m:
        return []
    m1, d1, m2, d2, year = m.groups()
    year = int(year)
    start = dt.date(year, MONTHS[m1.lower()], int(d1))
    if not d2:
        return [start]
    end_month = MONTHS[(m2 or m1).lower()]
    end = dt.date(year + (end_month < start.month), end_month, int(d2))
    days = (end - start).days
    if not 0 <= days <= 10:          # nonsense range: keep the first day only
        return [start]
    return [start + dt.timedelta(days=i) for i in range(days + 1)]


def parse_clock(s):
    m = re.match(r"(\d{1,2})(?::(\d\d))?\s*([ap])\.?\s*m\.?", s.strip(), re.I)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
    if not 1 <= h <= 12 or mi > 59:
        return None
    h = h % 12 + (12 if ap == "p" else 0)
    return dt.time(h, mi)


def parse_start(info):
    """Returns (time or None, label or None). None time = TBD / not listed."""
    m = re.search(rf"({START_LABELS})\s*:?\s*([^A-Za-z]*?[ap]\.?\s*m\.?|tbd|tba)", info, re.I)
    if not m:
        return None, None
    return parse_clock(m.group(2)), re.sub(r"\s+", " ", m.group(1)).lower()


def classify(title, start_label):
    for slug, pattern in TYPE_RULES:
        if re.search(pattern, title, re.I):
            return slug
    if start_label and "show" in start_label:
        return "concerts"
    return "other"


def clean_title(title):
    t = re.sub(r"\s+\d{1,2}\.\d{1,2}\.\d{2,4}$", "", title.strip())   # "Kenny Chesney 4.24.27"
    t = re.sub(r"\s+(20\d\d)(-\d+)?$", "", t)                           # "Bucs vs Saints 2026"
    return t.strip() or title.strip()


def parse_event_page(url_id, title, raw_html):
    text = page_text(raw_html)
    i = text.lower().find("event information")
    if i < 0:
        return None                                   # not an event page
    info = text[i:i + 600]
    end = re.search(r"ticket information|parking & directions", info, re.I)
    if end:
        info = info[:end.start()]
    days = parse_dates(info)
    if not days:
        return None
    start, label = parse_start(info)
    name = clean_title(title)
    return {
        "id": url_id,
        "title": name,
        "type": classify(name, label),
        "days": [d.isoformat() for d in days],
        "start": start.strftime("%H:%M") if start else None,
        "url": f"{SITE}/{url_id}",
        "details": info.replace("EVENT INFORMATION +", "").strip(),
    }


def scrape():
    listing = json.loads(fetch(LIST_URL))
    pages = listing.get("collection", {}).get("collections", []) or []
    events, failures, skipped = [], [], []
    for p in pages:
        url_id, title = p.get("urlId"), p.get("title", "")
        if not url_id:
            continue
        try:
            ev = parse_event_page(url_id, title, fetch(f"{SITE}/{url_id}"))
        except Exception as e:
            failures.append(f"{url_id}: {e}")
            continue
        (events.append(ev) if ev else skipped.append(url_id))
        time.sleep(1)                                  # be polite
    return events, failures, skipped, len(pages)


# --------------------------------------------------------------- iCalendar

def ics_escape(s):
    return (s.replace("\\", "\\\\").replace(";", "\\;")
             .replace(",", "\\,").replace("\n", "\\n"))


def fold(line):
    """RFC 5545: lines at most 75 octets, continuation lines start with a space."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def utc(d):
    return d.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def vevents(ev, stamp):
    lines = []
    multi = len(ev["days"]) > 1
    for n, day_s in enumerate(ev["days"], 1):
        day = dt.date.fromisoformat(day_s)
        uid = f"{ev['id']}-{day:%Y%m%d}@rj-stadium-calendar"
        summary = ev["title"] + (f" (day {n} of {len(ev['days'])})" if multi else "")
        desc = ev["details"] + f"\n\nEvent page: {ev['url']}"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
        if ev["start"]:
            h, m = map(int, ev["start"].split(":"))
            start = dt.datetime.combine(day, dt.time(h, m), TZ)
            lines += [f"DTSTART:{utc(start)}", f"DTEND:{utc(start + DEFAULT_DURATION)}"]
        else:
            # Start time not announced yet: all-day placeholder, no alerts.
            # Same UID, so it turns into a timed event once the site posts it.
            summary += " – start time TBD"
            lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                      f"DTEND;VALUE=DATE:{day + dt.timedelta(days=1):%Y%m%d}",
                      "TRANSP:TRANSPARENT"]
        lines += [f"SUMMARY:{ics_escape(summary)}",
                  "LOCATION:Raymond James Stadium\\, 4201 N Dale Mabry Hwy\\, Tampa\\, FL 33607",
                  f"DESCRIPTION:{ics_escape(desc)}",
                  f"URL:{ev['url']}",
                  f"CATEGORIES:{ev['type']}"]
        if ev["start"]:
            for mins in ALERTS_MIN:
                label = f"{mins // 60} hour" + ("s" if mins >= 120 else "") if mins % 60 == 0 else f"{mins} minutes"
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY",
                          f"DESCRIPTION:{ics_escape(ev['title'])} starts in {label}",
                          f"TRIGGER:-PT{mins}M", "END:VALARM"]
        lines.append("END:VEVENT")
    return lines


def calendar(name, events, stamp):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//rj-stadium-calendar//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{ics_escape(name)}",
             "X-WR-TIMEZONE:America/New_York",
             "REFRESH-INTERVAL;VALUE=DURATION:PT12H", "X-PUBLISHED-TTL:PT12H"]
    for ev in sorted(events, key=lambda e: (e["days"][0], e["start"] or "")):
        lines += vevents(ev, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


# ------------------------------------------------------------------- state

def merge_with_previous(fresh, state_file, today):
    """Keep recently finished events (they drop off the site). Future events
    that vanished from the site are dropped: they were cancelled or moved."""
    merged = {e["id"]: e for e in fresh}
    if state_file.exists():
        for e in json.loads(state_file.read_text()):
            last_day = dt.date.fromisoformat(e["days"][-1])
            if e["id"] not in merged and last_day < today and \
                    (today - last_day).days <= KEEP_PAST_DAYS:
                merged[e["id"]] = e
    return list(merged.values())


INDEX_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Raymond James Stadium calendars</title>
<style>
 body{{font:17px/1.45 -apple-system,system-ui,sans-serif;max-width:34rem;margin:2rem auto;padding:0 1rem;color:#222}}
 a.cal{{display:block;padding:.9rem 1rem;margin:.6rem 0;border-radius:.7rem;background:#f2f2f5;color:#c8102e;text-decoration:none;font-weight:600}}
 small{{color:#666}} li{{margin:.3rem 0}}
</style></head><body>
<h1>Raymond James Stadium events</h1>
<p>Tap a calendar to add it to your iPhone. Add only the ones you want; each
shows up as its own calendar you can switch on and off.</p>
{links}
<h2>Reminders</h2>
<p>Every event comes with a reminder 3 hours and 1 hour before it starts.</p>
<ol>
 <li>When subscribing, choose <b>On My iPhone</b> as the Account instead of iCloud.
     Calendars kept in iCloud can lose their reminders. If you see a
     <b>Remove Alerts</b> option, leave it off.</li>
 <li>To turn reminders on or off for one calendar: in the Calendar app tap
     <b>Calendars</b>, then the <b>ⓘ</b> next to the calendar, and switch
     <b>Event Alerts</b>.</li>
</ol>
<p><small>Updated daily from raymondjamesstadium.com. Last update: {updated}.
{count} upcoming events. Events whose time isn't announced yet show as all-day
"start time TBD" until the stadium posts it. Not affiliated with Raymond James
Stadium or the Tampa Sports Authority.</small></p>
<script>
 for (const a of document.querySelectorAll('a.cal')) {{
   const u = new URL(a.getAttribute('href'), location.href);
   a.href = 'webcal://' + u.host + u.pathname;
 }}
</script>
</body></html>
"""


def test_feed(hours_ahead, stamp):
    start = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(hours=hours_ahead)
    ev = {"id": f"alert-test-{start:%Y%m%d%H%M}", "title": "TEST – stadium alert check",
          "type": "other", "days": [start.date().isoformat()], "start": start.strftime("%H:%M"),
          "url": SITE, "details": "If you see this, the feed works. You should get "
                                  "pop-ups 3 hours and 1 hour before this event."}
    return calendar("RJ Stadium – alert test", [ev], stamp)


# -------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="public", help="folder to write the feeds into")
    ap.add_argument("--test-event", type=float, metavar="HOURS",
                    help="also write test.ics with one fake event this many hours from now")
    ap.add_argument("--dry-run", action="store_true", help="parse and print, write nothing")
    args = ap.parse_args()

    out = Path(args.out)
    now = dt.datetime.now(dt.timezone.utc)
    stamp = utc(now)
    today = now.astimezone(TZ).date()

    try:
        events, failures, skipped, n_pages = scrape()
    except Exception as e:
        print(f"ERROR: could not read the stadium site: {e}", file=sys.stderr)
        return 2

    for ev in sorted(events, key=lambda e: e["days"][0]):
        print(f"{ev['days'][0]}  {ev['start'] or 'TBD  '}  {ev['type']:<17} {ev['title']}"
              + (f"  (+{len(ev['days']) - 1} more days)" if len(ev["days"]) > 1 else ""))
    if skipped:
        print(f"skipped (not event pages): {', '.join(skipped)}")
    for f in failures:
        print(f"FAILED: {f}", file=sys.stderr)

    if len(events) < MIN_EVENTS or len(failures) > n_pages / 2:
        print(f"ERROR: only {len(events)} events parsed from {n_pages} pages; "
              "the site may have changed. Keeping the previous feeds.", file=sys.stderr)
        return 3
    if args.dry_run:
        return 0

    out.mkdir(parents=True, exist_ok=True)
    state_file = out / "events.json"
    all_events = merge_with_previous(events, state_file, today)

    for slug, name in FEEDS:
        chosen = all_events if slug == "all" else [e for e in all_events if e["type"] == slug]
        (out / f"{slug}.ics").write_text(calendar(name, chosen, stamp), newline="")

    links = "\n".join(
        f'<a class="cal" href="{slug}.ics">{html.escape(name)}'
        f' <small>({sum(1 for e in events if slug == "all" or e["type"] == slug)} upcoming)</small></a>'
        for slug, name in FEEDS)
    (out / "index.html").write_text(INDEX_HTML.format(
        links=links, count=len(events),
        updated=now.astimezone(TZ).strftime("%b %-d, %Y %-I:%M %p")))
    state_file.write_text(json.dumps(all_events, indent=1))

    if args.test_event is not None:
        (out / "test.ics").write_text(test_feed(args.test_event, stamp), newline="")
        print(f"wrote {out / 'test.ics'}")
    print(f"wrote {len(FEEDS)} feeds to {out}/ ({len(all_events)} events incl. recent past)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
