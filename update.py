#!/usr/bin/env python3
"""Refreshes data/news.json and data/events.json for NAZ Veterans Local.

Runs in GitHub Actions. Headlines link to their publisher; no article text is copied.
A source that fails keeps its earlier items, and the problem is noted in data/status.json.
"""
import datetime as dt, email.utils, html, json, re
import xml.etree.ElementTree as ET
from pathlib import Path
import requests

DATA = Path(__file__).resolve().parent / "data"
AZ = dt.timezone(dt.timedelta(hours=-7))
NOW = dt.datetime.now(AZ)
TODAY = NOW.date()
KEEP_DAYS, MAX_NEWS, PER_SOURCE = 120, 14, 4
VA = "https://www.va.gov/northern-arizona-health-care/"
S = requests.Session()
S.headers["User-Agent"] = "NAZVeteransLocal/1.0 (+https://86326events.github.io/naz-veterans-local/)"

# name, kind, address, must the headline mention veterans?
NEWS = [
    ("Northern Arizona VA", "ld", VA + "news-releases/", False),
    ("Northern Arizona VA", "ld", VA + "stories/", False),
    ("VA News", "rss", "https://news.va.gov/feed/", False),
    ("Signals AZ", "rss", "https://www.signalsaz.com/tag/veterans/feed/", True),
    ("Signals AZ", "rss", "https://www.signalsaz.com/feed/", True),
    ("KNAU", "rss", "https://www.knau.org/knau-and-arizona-news.rss", True),
    ("KNAU", "rss", "https://www.knau.org/tags/veterans.rss", True),
    ("Cronkite News", "rss", "https://cronkitenews.azpbs.org/feed/", True),
]
TOPIC = re.compile(r"\bveterans?\b|\bvets\b|\bVFW\b|american legion|honor flight|national guard|gold star|purple heart|code talker|camp navajo|wreaths across|memorial day|\bmilitary\b|\bVA\b|service members?", re.I)
# "veteran coach" and the like, crime reports, and campaign stories are left out
SKIP = re.compile(r"veteran (coach|teacher|actor|officer|deputy|journalist|quarterback|player|lawmaker|politician|educator|firefighter|leadership|team)|arrest|murder|homicide|shooting|charged|indict|assault|sentenced|obituar|candidate|campaign|election|endorse|primary race|career|residency|job fair|hiring event", re.I)
NORTH = ["Prescott Valley", "Prescott", "Chino Valley", "Dewey-Humboldt", "Black Canyon City", "Camp Verde", "Cottonwood", "Clarkdale", "Sedona", "Flagstaff", "Bellemont", "Williams", "Page", "Tuba City", "Kayenta", "Chinle", "Window Rock", "Fort Defiance", "Winslow", "Holbrook", "Snowflake", "Show Low", "Quartzsite", "Pinetop", "Lakeside", "Springerville", "Payson", "Kingman", "Bullhead City", "Lake Havasu City", "Mohave Valley", "Fort Mohave", "Parker", "Polacca", "Whiteriver"]
status = {}


def load(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except Exception:
        return default


def get(url):
    r = S.get(url, timeout=30)
    r.raise_for_status()
    return r


def clean(t, n=170):
    t = re.sub(r"\s+", " ", html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", t or "")))).strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def from_rss(raw):
    root = ET.fromstring(raw[raw.find(b"<"):])
    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        f = {}
        for c in it:
            f.setdefault(c.tag.split("}")[-1], c)
        link = ((f["link"].text or "").strip() or f["link"].get("href", "")) if "link" in f else ""
        when = next((f[k].text for k in ("pubDate", "published", "updated", "date") if k in f and f[k].text), "")
        try:
            d = email.utils.parsedate_to_datetime(when).astimezone(AZ).date()
        except Exception:
            try:
                d = dt.date.fromisoformat(when.strip()[:10])
            except Exception:
                d = None
        yield clean(f["title"].text if "title" in f else ""), link, d


def from_ld(page):
    """Articles listed in a page's structured data, as on va.gov."""
    for blob in re.findall(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            stack = [json.loads(blob)]
        except Exception:
            continue
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                stack += [v for v in d.values() if isinstance(v, (list, dict))]
                if d.get("@type") == "NewsArticle" and d.get("url"):
                    yield clean(d.get("headline")), d["url"], when(d["datePublished"])[0] if d.get("datePublished") else None


def news():
    old = load("news.json", {}).get("items", [])
    first_seen = {x["url"]: x["date"] for x in old}
    out = []
    for name, kind, url, strict in NEWS:
        try:
            r = get(url)
            rows = list({"rss": lambda: from_rss(r.content), "ld": lambda: from_ld(r.text)}[kind]())
            got = []
            for title, link, d in rows:
                if not title or not re.match(r"https?://", link) or SKIP.search(title):
                    continue
                if strict and not TOPIC.search(title):
                    continue
                date = d.isoformat() if d else first_seen.get(link, TODAY.isoformat())
                if date > TODAY.isoformat():
                    date = TODAY.isoformat()
                got.append({"title": title, "url": link, "source": name, "date": date})
            got.sort(key=lambda x: x["date"], reverse=True)
            status[f"News: {name} ({url.split(chr(47),3)[-1][:40]})"] = f"ok, {len(rows)} read, {len(got)} matched"
            # keep earlier matches that have rolled off a short feed
            have = {g["url"] for g in got}
            got += [x for x in old if x["source"] == name and x["url"] not in have]
        except Exception as e:
            status[f"News: {name} ({url.split(chr(47),3)[-1][:40]})"] = "failed: " + str(e)[:140]
            got = [x for x in old if x["source"] == name]
        cut = (TODAY - dt.timedelta(days=KEEP_DAYS)).isoformat()
        got = sorted((g for g in got if g["date"] >= cut), key=lambda x: x["date"], reverse=True)
        out += got[:3 if name == "VA News" else PER_SOURCE]
    uniq, titles = [], set()
    for x in sorted(out, key=lambda x: x["date"], reverse=True):
        key = re.sub(r"\W+", "", x["title"].lower())[:60]
        if key not in titles:
            titles.add(key)
            uniq.append(x)
    return uniq[:MAX_NEWS]


def town_of(text):
    return next((t for t in NORTH if re.search(r"\b" + re.escape(t) + r"\b", text)), "")


def ld_events(page):
    for blob in re.findall(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            stack = [json.loads(blob)]
        except Exception:
            continue
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                stack += [v for v in d.values() if isinstance(v, (list, dict))]
                if str(d.get("@type", "")).endswith("Event") and d.get("startDate"):
                    yield d


def when(v):
    v = str(v).replace("Z", "+00:00")
    if len(v) == 10:
        return dt.date.fromisoformat(v), ""
    x = dt.datetime.fromisoformat(v)
    x = x.astimezone(AZ) if x.tzinfo else x
    return x.date(), x.strftime("%H:%M")


def make(d, url, source, page=""):
    day, start = when(d["startDate"])
    try:
        eday, end = when(d["endDate"])
        end = end if eday == day else ""
    except Exception:
        end = ""
    if end == "23:59" or (start == "00:00" and not end):
        start = end = ""
    loc = d.get("location") or {}
    loc = loc[0] if isinstance(loc, list) and loc else loc
    loc = loc if isinstance(loc, dict) else {"name": str(loc)}
    adr = loc.get("address") or {}
    adr = adr if isinstance(adr, dict) else {"streetAddress": str(adr)}
    street = clean(str(adr.get("streetAddress") or ""), 90)
    town = town_of(str(adr.get("addressLocality") or "")) or town_of(f"{street} {loc.get('name') or ''}") or town_of(page)
    place = ", ".join(x for x in (clean(str(loc.get("name") or ""), 90), street) if x)
    return {"date": day.isoformat(), "title": clean(str(d.get("name") or ""), 110), "town": town, "start": start, "end": end, "place": place, "url": url, "source": source}


def events():
    old = [x for x in load("events.json", {}).get("items", []) if x["date"] >= TODAY.isoformat()]
    out = []
    # Northern Arizona VA: one page per event
    try:
        page = get(VA + "events/").text
        ids = sorted(set(re.findall(r"/northern-arizona-health-care/events/(\d+)/?", page)))
        n = 0
        for i in ids[:25]:
            url = f"{VA}events/{i}/"
            try:
                p = get(url).text
                body = clean(re.sub(r"<(script|style)\b.*?</\1>", " ", p, flags=re.S | re.I), 99999)
                where = body.split("Where:", 1)[-1][:300] if "Where:" in body else body[:3000]
                for d in ld_events(p):
                    e = make(d, url, "Northern Arizona VA", where)
                    if e["date"] >= TODAY.isoformat() and e["title"]:
                        out.append(e); n += 1
                        break
            except Exception as err:
                status[f"VA event {i}"] = "failed: " + str(err)[:100]
        status["Events: Northern Arizona VA"] = f"ok, {len(ids)} pages, {n} upcoming"
    except Exception as e:
        status["Events: Northern Arizona VA"] = "failed: " + str(e)[:140]
        out += [x for x in old if x["source"] == "Northern Arizona VA"]
    # Be Connected statewide calendar: only northern Arizona towns
    try:
        n = 0
        for d in ld_events(get("https://connectveterans.org/events/").text):
            e = make(d, d.get("url") or "https://connectveterans.org/events/", "Be Connected")
            if e["town"] and e["date"] >= TODAY.isoformat():
                out.append(e); n += 1
        status["Events: Be Connected"] = f"ok, {n} in northern Arizona"
    except Exception as e:
        status["Events: Be Connected"] = "failed: " + str(e)[:140]
        out += [x for x in old if x["source"] == "Be Connected"]
    uniq = {}
    for e in sorted(out, key=lambda x: (x["date"], x["start"])):
        uniq.setdefault((e["date"], e["town"], e["start"]), e)
    return list(uniq.values())[:60]


def save(name, obj):
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    stamp = NOW.isoformat(timespec="minutes")
    n, e = news(), events()
    save("news.json", {"updated": stamp, "items": n})
    save("events.json", {"updated": stamp, "items": e})
    save("status.json", {"updated": stamp, "sources": status})
    print(json.dumps(status, indent=1))
    print(json.dumps(n, indent=1, ensure_ascii=False))
    print(json.dumps(e, indent=1, ensure_ascii=False))
