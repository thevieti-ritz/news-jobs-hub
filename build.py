"""Collects news and jobs from sources that permit reuse, then builds the website.
Runs automatically on GitHub every hour (jobs are checked every 6 hours). Uses only standard Python."""

import hashlib, html, json, os, re, shutil, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

# ---------- SETTINGS (safe to change) ----------
SITE_NAME = "LinkUp Hub"
SITE_URL = "https://link-uphub.dailynewsug.online"
CONTACT_EMAIL = ""          # shown on the About page when filled in
NEWS_DAYS = 30              # how long a story stays on the site
TOPIC_DAYS = 120            # business, sport and entertainment stories are rarer, so keep them longer
JOB_DAYS = 30
JOB_HOURS = 6               # job sites ask not to be checked too often
MAX_NEWS = 400
MAX_JOBS = 800
AFRICA_NEWS_SHARE = 0.2     # at most 1 in 5 stories is about Africa

# full=True only where the licence allows republishing the whole text
NEWS_SOURCES = [
    {"name": "Global Voices", "feed": "https://globalvoices.org/feed/", "full": True,
     "licence": "Creative Commons Attribution 3.0",
     "licence_url": "https://creativecommons.org/licenses/by/3.0/", "topic": "world"},
    {"name": "NASA", "feed": "https://www.nasa.gov/news-release/feed/", "full": True,
     "licence": "NASA media usage guidelines",
     "licence_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/", "topic": "science"},
    {"name": "SciDev.Net", "feed": "https://www.scidev.net/global/global_rss.xml", "full": True, "min_length": 1500,
     "licence": "Creative Commons Attribution 2.0",
     "licence_url": "https://creativecommons.org/licenses/by/2.0/", "topic": "development"},
]

# Global Voices topic pages: same licence as the main feed
for _slug, _tag in [("sport", "sport"), ("economics-business", "business"), ("arts-culture", "entertainment"),
                    ("film", "entertainment"), ("music", "entertainment")]:
    NEWS_SOURCES.append({**NEWS_SOURCES[0], "tag": _tag,
                         "feed": f"https://globalvoices.org/-/topics/{_slug}/feed/"})

# Story categories that put a story under a filter button
TOPIC_TAGS = {"sport": "sport", "economics & business": "business", "arts & culture": "entertainment",
              "film": "entertainment", "music": "entertainment"}

AFRICA = ["sub-saharan africa", "africa", "algeria", "angola", "benin", "botswana", "burkina faso",
    "burundi", "cameroon", "cape verde", "central african republic", "chad", "comoros", "congo",
    "côte d'ivoire", "ivory coast", "djibouti", "egypt", "equatorial guinea", "eritrea", "eswatini",
    "ethiopia", "gabon", "gambia", "ghana", "guinea-bissau", "kenya", "lesotho", "liberia", "libya",
    "madagascar", "malawi", "mali", "mauritania", "mauritius", "morocco", "mozambique", "namibia",
    "niger", "nigeria", "rwanda", "senegal", "seychelles", "sierra leone", "somalia", "south africa",
    "south sudan", "sudan", "tanzania", "togo", "tunisia", "uganda", "zambia", "zimbabwe"]
AFRICA_JOB_COUNTRIES = ["UG", "KE", "NG", "ZA", "GH", "RW", "TZ"]

NOW = datetime.now(timezone.utc)
ROOT = Path(__file__).parent
OUT = ROOT / "_site"


# ---------- helpers ----------
def fetch(url, data=None):
    headers = {"User-Agent": f"{SITE_NAME} (+{SITE_URL})", "Accept": "*/*"}
    if data is not None:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=40) as r:
        return r.read(15_000_000)


def esc(s):
    return html.escape(str(s or ""), quote=True)


def safe_url(u):
    u = (u or "").strip()
    return u if u.lower().startswith(("https://", "http://")) else ""


def plain(s, limit=220):
    s = re.sub(r"<(script|style|figure)\b.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


class Cleaner(HTMLParser):
    """Keeps text formatting and links. Removes scripts, images, videos and styling."""
    KEEP = {"p", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "strong", "em", "b", "i", "a", "br"}
    DROP = {"script", "style", "figure", "iframe", "noscript", "object", "svg", "form", "video", "audio"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.stack, self.skip = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.DROP:
            self.skip += 1
        elif not self.skip and tag in self.KEEP:
            if tag == "br":
                self.out.append("<br>")
                return
            extra = ""
            if tag == "a":
                href = safe_url(dict(attrs).get("href"))
                if href:
                    extra = f' href="{esc(href)}" rel="noopener" target="_blank"'
            self.out.append(f"<{tag}{extra}>")
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.DROP:
            self.skip = max(0, self.skip - 1)
        elif not self.skip and tag in self.stack:
            while self.stack:
                t = self.stack.pop()
                self.out.append(f"</{t}>")
                if t == tag:
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))


def clean(markup):
    c = Cleaner()
    c.feed(markup or "")
    c.close()
    return "".join(c.out) + "".join(f"</{t}>" for t in reversed(c.stack))


def parse_date(v):
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            n = float(v)
            d = datetime.fromtimestamp(n / 1000 if n > 1e11 else n, timezone.utc)
        else:
            try:
                d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except ValueError:
                d = parsedate_to_datetime(str(v))
        if not d.tzinfo:
            d = d.replace(tzinfo=timezone.utc)
        return min(d, NOW).isoformat()
    except Exception:
        return NOW.isoformat()


def make_id(url):
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def in_africa(words):
    text = " | ".join(words).lower()
    return any(re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", text) for c in AFRICA)


# ---------- news ----------
def is_apod(title):
    # Astronomy Picture of the Day: mostly menu text, and often other people's photos
    return title.startswith("APOD")


def read_feed(src, raw):
    ns = {"content": "http://purl.org/rss/1.0/modules/content/",
          "dc": "http://purl.org/dc/elements/1.1/"}
    items = []
    for it in ET.fromstring(raw).iter("item"):
        url = safe_url(it.findtext("link"))
        title = plain(it.findtext("title"), 200)
        cats = [c.text for c in it.findall("category") if c.text]
        if not url or not title or "Announcements" in cats or is_apod(title):
            continue
        body = it.findtext("content:encoded", "", ns)
        summary = it.findtext("description", "")
        # Stories borrowed from partner sites can carry different terms: link to those instead
        borrowed = re.search(r"content[- ]sharing|republished (here )?(with|under|by)|"
                             r"partnership (agreement|with)|with permission from",
                             plain(body, 10**6), re.I)
        full = clean(body) if src["full"] and body and not borrowed else ""
        if full and len(plain(full, 10**6)) < src.get("min_length", 0):
            full = ""             # only an extract was supplied, not the whole article
        tags = {TOPIC_TAGS[c.lower()] for c in cats if c.lower() in TOPIC_TAGS}
        if src.get("tag"):
            tags.add(src["tag"])
        items.append({
            "tags": sorted(tags),
            "id": make_id(url), "url": url, "title": title,
            "author": plain(it.findtext("dc:creator", "", ns), 80),
            "date": parse_date(it.findtext("pubDate")),
            "summary": plain(summary or body), "body": full,
            "source": src["name"], "licence": src["licence"], "licence_url": src["licence_url"],
            "topic": src["topic"], "africa": in_africa(cats + [title]),
        })
    return items


# ---------- jobs ----------
def job(source, url, title, company, location, kind, date, summary):
    url = safe_url(url)
    if not url or not title:
        return None
    if isinstance(location, list):
        location = ", ".join(str(x.get("name", "") if isinstance(x, dict) else x) for x in location[:6])
    if isinstance(kind, list):
        kind = ", ".join(map(str, kind))
    location = plain(location, 120) or "Worldwide"
    return {"id": make_id(url), "url": url, "title": plain(title, 160), "company": plain(company, 100),
            "location": location, "kind": plain(kind, 60), "date": parse_date(date),
            "summary": plain(summary), "source": source, "africa": in_africa([location])}


def himalayas():
    urls = [f"https://himalayas.app/jobs/api?limit=20&offset={n}" for n in range(0, 100, 20)]
    urls += [f"https://himalayas.app/jobs/api/search?country={c}" for c in AFRICA_JOB_COUNTRIES]
    found, errors = [], []
    for u in urls:
        try:
            for j in json.loads(fetch(u))["jobs"]:
                found.append(job("Himalayas", j.get("applicationLink") or j.get("guid"), j.get("title"),
                    j.get("companyName"), j.get("locationRestrictions"), j.get("employmentType"),
                    j.get("pubDate"), j.get("excerpt")))
        except Exception as e:
            errors.append(e)
    if not found and errors:
        raise errors[0]
    return found


def jobicy():
    data = json.loads(fetch("https://jobicy.com/api/v2/remote-jobs?count=100"))
    return [job("Jobicy", j.get("url"), j.get("jobTitle"), j.get("companyName"), j.get("jobGeo"),
                j.get("jobType"), j.get("pubDate"), j.get("jobExcerpt")) for j in data["jobs"]]


def remotive():
    data = json.loads(fetch("https://remotive.com/api/remote-jobs?limit=100"))
    return [job("Remotive", j.get("url"), j.get("title"), j.get("company_name"),
                j.get("candidate_required_location"), (j.get("job_type") or "").replace("_", " "),
                j.get("publication_date"), j.get("description")) for j in data["jobs"]]


def reliefweb():
    """On-the-ground NGO and UN-system jobs. Needs a free approved app name."""
    app = os.environ.get("RELIEFWEB_APPNAME", "").strip()
    if not app:
        print("  ReliefWeb: skipped (no app name set yet)")
        return []
    data = json.loads(fetch(
        "https://api.reliefweb.int/v2/jobs?appname=" + urllib.parse.quote(app),
        {"limit": 200, "preset": "latest", "fields": {"include": [
            "title", "url_alias", "url", "source.name", "country.name", "type.name", "date.created"]}}))
    out = []
    for row in data["data"]:
        f = row["fields"]
        out.append(job("ReliefWeb", f.get("url_alias") or f.get("url"), f.get("title"),
            ", ".join(s["name"] for s in f.get("source", [])),
            [c["name"] for c in f.get("country", [])], [t["name"] for t in f.get("type", [])],
            f.get("date", {}).get("created"), ""))
    return out


# ---------- storage ----------
def merge(file, new, days, maximum, topic_days=0):
    path = ROOT / "data" / file
    old = json.loads(path.read_text("utf-8")) if path.exists() else []
    items = {i["id"]: i for i in old}
    items.update({i["id"]: i for i in new if i})
    cutoff = (NOW - timedelta(days=days)).isoformat()
    topic_cutoff = (NOW - timedelta(days=max(days, topic_days))).isoformat()
    kept = sorted((i for i in items.values() if i["date"] >= (topic_cutoff if i.get("tags") else cutoff)),
                  key=lambda i: i["date"], reverse=True)[:maximum]
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(kept, ensure_ascii=False, indent=1), "utf-8")
    return kept


def jobs_due():
    """True when the job sites were last checked at least JOB_HOURS ago."""
    try:
        last = datetime.fromisoformat((ROOT / "data" / "jobs_checked.txt").read_text().strip())
    except (OSError, ValueError):
        return True
    return NOW - last >= timedelta(hours=JOB_HOURS, minutes=-20)


def balance(news):
    # Only stories we can show in full on this website
    news = [n for n in news if n["body"] and not is_apod(n["title"])]
    world = [n for n in news if not n["africa"]]
    allowed = max(3, int(len(world) * AFRICA_NEWS_SHARE / (1 - AFRICA_NEWS_SHARE)))
    chosen = world + [n for n in news if n["africa"]][:allowed]
    return sorted(chosen, key=lambda i: i["date"], reverse=True)


# ---------- pages ----------
def day(iso):
    return datetime.fromisoformat(iso).strftime("%d %b %Y")


# Original logo: two linked rings on a blue square
LOGO = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="36" height="36" aria-hidden="true">'
        '<rect width="40" height="40" rx="10" fill="#0b5cad"/>'
        '<g fill="none" stroke-width="4"><circle cx="16" cy="20" r="8" stroke="#fff"/>'
        '<circle cx="24" cy="20" r="8" stroke="#ffc247"/></g></svg>')


# News sections shown in the menu, each with its own page
SECTIONS = [("world", "World"), ("business", "Business"), ("sport", "Sport"),
            ("entertainment", "Culture & Entertainment"), ("science", "Science"), ("africa", "Africa")]
MENU = []                   # filled at build time with the sections that have stories


def has_tag(n, key):
    return key == n["topic"] or key in n.get("tags", []) or (key == "africa" and n["africa"])


def page(path, title, content, description="International news and jobs, updated daily.", script=False):
    canonical = SITE_URL + "/" + path.replace("index.html", "")
    menu = "".join(f'<a href="/news/{k}/">{esc(v)}</a>' for k, v in MENU)
    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="6a97888e-site-verification" content="b19eab16def9aa8c73bf371f25054dbd">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<link rel="canonical" href="{esc(canonical)}">
<link rel="icon" href="data:image/svg+xml,{urllib.parse.quote(LOGO)}">
<link rel="stylesheet" href="/style.css"></head><body>
<div class="topbar"><div class="wrap"><span>{NOW.strftime("%A, %d %B %Y")}</span><a href="/about/">About</a></div></div>
<header><div class="wrap"><a class="logo" href="/">{LOGO}<span>{esc(SITE_NAME)}</span></a>
<span class="slogan">International news and jobs</span></div></header>
<nav class="menu" aria-label="Sections"><div class="wrap"><a href="/">Home</a><a href="/news/">All news</a>{menu}<a href="/jobs/">Jobs</a></div></nav>
<main class="wrap">{content}</main>
<footer><div class="wrap">News and job listings belong to the credited sources. <a href="/about/">Sources and removal requests</a></div></footer>
{'<script src="/search.js"></script>' if script else ''}
</body></html>"""
    target = OUT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(doc, "utf-8")
    return canonical


def news_card(n):
    tags = " ".join([n["topic"], *n.get("tags", [])]) + (" africa" if n["africa"] else "")
    return (f'<div class="card" data-tags="{esc(tags)}"><h3><a href="/news/{n["id"]}.html">{esc(n["title"])}</a></h3>'
            f'<div class="meta">{esc(n["source"])} · {day(n["date"])}</div><p>{esc(n["summary"])}</p></div>')


def job_card(j):
    tags = "africa" if j["africa"] else "international"
    meta = " · ".join(x for x in (j["company"], j["location"], j["kind"]) if x)
    # Apply links go straight to the source, as the job sites require
    return (f'<div class="card" data-tags="{tags}"><h3><a href="{esc(j["url"])}" target="_blank" rel="noopener">{esc(j["title"])}</a></h3>'
            f'<div class="meta">{esc(meta)}</div><p>{esc(j["summary"])}</p>'
            f'<div class="meta">{day(j["date"])} · Source: <a href="{esc(j["url"])}" target="_blank" rel="noopener">{esc(j["source"])}</a></div></div>')


def listing(path, title, cards, filters):
    used = set(re.findall(r'data-tags="([^"]*)"', "".join(cards)))
    used = {t for group in used for t in group.split()}
    filters = [(k, v) for k, v in filters if k == "all" or k in used]
    buttons = "".join(f'<button type="button" data-f="{k}"{" class=on" if k == "all" else ""}>{v}</button>'
                      for k, v in filters)
    empty = "" if cards else "<p>New items will appear after the next update.</p>"
    return page(path, f"{title} | {SITE_NAME}",
        f'<h1>{title}</h1><input type="search" id="search" placeholder="Search {title.lower()}…" aria-label="Search">'
        f'<div class="filters">{buttons}</div>{empty}<p id="none" hidden>Nothing matches your search.</p>'
        f'<div class="grid">{"".join(cards)}</div>', script=True)


def story(n, css, summary=False):
    return (f'<div class="{css}"><span class="kicker">{esc(kicker(n))}</span>'
            f'<h3><a href="/news/{n["id"]}.html">{esc(n["title"])}</a></h3>'
            + (f'<p>{esc(n["summary"])}</p>' if summary else "")
            + f'<div class="meta">{esc(n["source"])} · {day(n["date"])}</div></div>')


def kicker(n):
    for key, label in SECTIONS[1:5]:          # a specific topic first, otherwise World
        if has_tag(n, key):
            return label
    return "World"


def heading(title, link):
    return f'<div class="section"><h2>{esc(title)}</h2><a href="{link}">More →</a></div>'


def front_page(news, jobs):
    out = '<h1 class="hidden-title">International news and jobs</h1>'
    if news:
        out += ('<div class="front"><div>' + story(news[0], "lead", True)
                + "".join(story(n, "second under", True) for n in news[4:6]) + "</div><div>"
                + "".join(story(n, "second", True) for n in news[1:4]) + "</div>"
                '<aside><h2>Latest headlines</h2>' + "".join(story(n, "headline") for n in news[6:12])
                + "</aside></div>")
    shown = {n["id"] for n in news[:12]}
    for key, label in MENU:
        # prefer stories not already at the top of the page
        picks = sorted((n for n in news if has_tag(n, key)), key=lambda n: n["id"] in shown)[:4]
        shown.update(n["id"] for n in picks)
        out += heading(label, f"/news/{key}/") + '<div class="row">' + "".join(
            story(n, "tile", True) for n in picks) + "</div>"
    out += heading("Latest jobs", "/jobs/") + '<div class="grid">' + (
        "".join(map(job_card, jobs[:8])) or "<p>Jobs will appear after the next update.</p>") + "</div>"
    return out


def build(news, jobs):
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(ROOT / "static", OUT)
    news = balance(news)
    MENU[:] = [(k, v) for k, v in SECTIONS if any(has_tag(n, k) for n in news)]
    urls = [page("index.html", f"{SITE_NAME}: International News and Jobs", front_page(news, jobs))]
    for key, label in MENU:
        urls.append(listing(f"news/{key}/index.html", label,
                            [news_card(n) for n in news if has_tag(n, key)], [("all", "All")]))
    urls.append(listing("news/index.html", "News", list(map(news_card, news)),
        [("all", "All"), ("world", "World"), ("business", "Business"), ("sport", "Sport"),
         ("entertainment", "Culture & Entertainment"), ("science", "Science"), ("development", "Development"), ("africa", "Africa")]))
    urls.append(listing("jobs/index.html", "Jobs", list(map(job_card, jobs)),
        [("all", "All"), ("international", "International"), ("africa", "Africa")]))

    for n in news:
        original = f'<a href="{esc(n["url"])}" target="_blank" rel="noopener">{esc(n["source"])}</a>'
        by = f' by {esc(n["author"])}' if n["author"] else ""
        credit = (f'<p class="credit">Originally published by {original}{by}. '
                  f'<a href="{esc(n["licence_url"])}" target="_blank" rel="noopener">{esc(n["licence"])}</a>.'
                  + (" Images, media and styling have been removed." if n["body"] else "") + "</p>")
        body = n["body"] or (f'<p>{esc(n["summary"])}</p><p><a class="button" href="{esc(n["url"])}" '
                             f'target="_blank" rel="noopener">Read the full story</a></p>')
        urls.append(page(f'news/{n["id"]}.html', f'{n["title"]} | {SITE_NAME}',
            f'<article><h1>{esc(n["title"])}</h1><div class="meta">{day(n["date"])}</div>{credit}{body}</article>',
            n["summary"]))
        if n["body"]:   # point search engines to the original publisher
            f = OUT / f'news/{n["id"]}.html'
            f.write_text(re.sub(r'<link rel="canonical" href="[^"]*">',
                lambda m: f'<link rel="canonical" href="{esc(n["url"])}">', f.read_text("utf-8")), "utf-8")
            urls.pop()

    contact = (f'<p>Email <a href="mailto:{esc(CONTACT_EMAIL)}">{esc(CONTACT_EMAIL)}</a> to ask for a correction or removal.</p>'
               if CONTACT_EMAIL else "")
    urls.append(page("about/index.html", f"About | {SITE_NAME}",
        f'<div class="page"><h1>About {esc(SITE_NAME)}</h1><p>We collect international news and job listings '
        "automatically from publishers that permit reuse. Every item credits and links to its source.</p>"
        "<h2>News sources</h2><ul>" + "".join(
            f'<li>{esc(s["name"])}: <a href="{esc(s["licence_url"])}">{esc(s["licence"])}</a></li>' for s in {x["name"]: x for x in NEWS_SOURCES}.values())
        + '</ul><h2>Job sources</h2><ul><li><a href="https://himalayas.app">Himalayas</a></li>'
        '<li><a href="https://jobicy.com">Jobicy</a></li><li><a href="https://remotive.com">Remotive</a></li>'
        '<li><a href="https://reliefweb.int">ReliefWeb</a></li></ul><h2>Job safety</h2><p>Apply on the source website. '
        "Never pay anyone to get a job.</p><h2>Privacy</h2><p>This site has no accounts and its own code sets no cookies. "
        f"Our hosting provider may log visits.</p>{contact}</div>"))

    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n")
    (OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(f"<url><loc>{esc(u)}</loc></url>" for u in urls) + "</urlset>")
    return len(news)


def main():
    news, jobs, ok = [], [], 0
    tasks = [(s["name"], news, lambda s=s: read_feed(s, fetch(s["feed"]))) for s in NEWS_SOURCES]
    if jobs_due():
        tasks += [("Himalayas", jobs, himalayas), ("Jobicy", jobs, jobicy),
                  ("Remotive", jobs, remotive), ("ReliefWeb", jobs, reliefweb)]
        (ROOT / "data").mkdir(exist_ok=True)
        (ROOT / "data" / "jobs_checked.txt").write_text(NOW.isoformat())
    else:
        print("  Jobs: checked recently, keeping the saved listings")
    for name, bucket, run in tasks:
        try:                      # one broken source never stops the others
            found = [x for x in run() if x]
            bucket.extend(found)
            ok += bool(found)
            print(f"  {name}: {len(found)} items")
        except Exception as e:
            print(f"::warning::{name} failed: {e}")
    news = merge("news.json", news, NEWS_DAYS, MAX_NEWS, TOPIC_DAYS)
    jobs = merge("jobs.json", jobs, JOB_DAYS, MAX_JOBS)
    shown = build(news, jobs)
    print(f"Built site: {shown} news stories, {len(jobs)} jobs")
    if not ok and not news and not jobs:
        sys.exit("No source returned anything; keeping the current website.")


if __name__ == "__main__":
    main()