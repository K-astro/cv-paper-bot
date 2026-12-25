#!/usr/bin/env python3
"""Collect cataclysmic-variable papers from arXiv and from journals (via Crossref)."""
import argparse
import csv
import html
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from string import Template
from urllib.parse import quote

import requests
import yaml

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"                                    # the folder GitHub shows as a web page
FIELDS = ["date", "title", "doi", "source", "first_author", "journal", "arxiv_id", "found_in"]
ARXIV = "https://export.arxiv.org/api/query"
CROSSREF = "https://api.crossref.org/works"
NS = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom",
      "o": "http://a9.com/-/spec/opensearch/1.1/"}
NOT_PAPERS = re.compile(r"\s*(erratum|corrigendum|correction|publisher correction|retraction)\b", re.I)
ROMAN = re.compile(r"i|ii|iii|iv|vi{0,3}|ix|xi{0,3}|xiv|xv")
SHORT_WORDS = set("a an as at be by do if in is it no of on or so to up us we x s cv wd vs".split())
LETTERS = str.maketrans("łŁøØıđĐ", "lLoOidD")          # letters that are not "letter + accent"
# "the polar AR UMa", "the polar V379 Vir", "the polar IGR J19552+0044"
POLAR_STAR = re.compile(r"\b[Pp]olar (?:(?:[A-Z]{1,2}|V\d{3,4}) [A-Z][A-Za-z]{2}\b|(?:[A-Z0-9][\w-]* ?)?J\d{4})")
SYMBOLS = {"circ": "°", "deg": "°", "times": "×", "sim": "~", "approx": "≈", "pm": "±", "cdot": "·", "odot": "☉",
           "lt": "&lt;", "gt": "&gt;", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "lesssim": "≲", "gtrsim": "≳",
           "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ", "epsilon": "ε", "eta": "η",
           "theta": "θ", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "pi": "π", "rho": "ρ", "sigma": "σ",
           "tau": "τ", "phi": "φ", "chi": "χ", "omega": "ω", "Omega": "Ω", "dot": "", "prime": "′"}
HAS_DIGIT = re.compile(r"\d").search
COMMON = set("the a an of in and with for on from to by at is as its new study using variable "
             "variables cataclysmic system systems star stars white dwarf binary".split())


# ---------- text ----------

def clean(text):
    """Remove markup and tidy spaces."""
    text = html.unescape(html.unescape(text or ""))
    text = re.sub(r"</?[A-Za-z][^<>]*>", "", text)
    return " ".join(text.split())


def plain(text):
    """Lower case letters and digits only, so that AM~CVn, AM-CVn and AM CVn are the same."""
    text = unicodedata.normalize("NFKD", clean(text).replace("~", " ").translate(LETTERS))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9]+", re.sub(r"\\[a-z]+", " ", text)))


def contains(text, phrases):
    padded = f" {text} "
    return any(f" {plain(p)} " in padded for p in phrases)


def found_in(title, abstract, cfg):
    """'title', 'abstract', or None if this is not a CV paper."""
    both = f"{title} | {abstract}"
    has_context = contains(plain(both), cfg["context"])
    for name, text in (("title", title), ("abstract", both)):
        words = plain(text)
        if contains(words, cfg["terms"]) or (has_context and contains(words, cfg["ambiguous"])):
            return name
        if "polars" in cfg["terms"] + cfg["ambiguous"] and POLAR_STAR.search(clean(text).replace("~", " ")):
            return name
    return None


def similarity(a, b):
    """Share of words two titles have in common; 0 if they are clearly different papers."""
    a, b = set(plain(a).split()), set(plain(b).split())
    if not a or not b:
        return 0
    if {w for w in a if ROMAN.fullmatch(w)} != {w for w in b if ROMAN.fullmatch(w)}:
        return 0                                        # part II is not part III
    if any(map(is_name, a - b)) and any(map(is_name, b - a)):
        return 0                                        # "Z Cha" is not "V1504 Cyg"
    shared, shorter = len(a & b), min(len(a), len(b))
    score = shared / len(a | b)
    if shorter >= 6 and shared / shorter >= 0.85:
        score = max(score, 0.85)                        # one title is a longer form of the other
    return score


def is_name(word):
    """Part of a star name or number: has a digit, or is one or two letters like the "vw" of VW Hyi."""
    return bool(HAS_DIGIT(word)) or len(word) <= 2 and word not in SHORT_WORDS


def same_abstract(a, b):
    a, b = ({w for w in plain(t).split() if len(w) > 3} for t in (a, b))
    return min(len(a), len(b)) >= 20 and len(a & b) / len(a | b) >= 0.5


def best_match(title, papers):
    """The paper with the most similar title, if it is similar enough."""
    best = max(papers, key=lambda p: similarity(title, p["title"]), default=None)
    return best if best and similarity(title, best["title"]) >= 0.7 else None


def surname(name):
    """Last word of the name without accents; hyphens stay, as arXiv needs them."""
    name = unicodedata.normalize("NFKD", clean(name).translate(LETTERS))
    parts = "".join(c for c in name if not unicodedata.combining(c)).lower().split()
    return parts[-1].replace("\u2010", "-").replace("\u2011", "-").replace('"', "") if parts else ""


def same_author(a, b):
    """True if the names share a word that is not an initial ("Gu Yucheng" is "Yucheng Gu")."""
    a, b = ({w for w in plain(n).split() if len(w) > 1} for n in (a, b))
    return bool(a & b)


# ---------- web ----------

def get(url, params):
    """Fetch, waiting longer after each failure (arXiv often asks clients to slow down)."""
    for wait in (15, 60, 180, 300, None):
        try:
            r = requests.get(url, params=params, timeout=120,
                             headers={"User-Agent": "cv-paper-bot/1.0"})
            if r.status_code == 200:
                return r
            problem = f"HTTP {r.status_code}"
            if 400 <= r.status_code < 500 and r.status_code not in (403, 408, 429):
                wait = None
        except requests.RequestException as error:
            problem = type(error).__name__
        if wait is None:
            raise SystemExit(f"Could not read {url}: {problem}. The list is saved up to this point. "
                             "Daily runs repeat the last 30 days by themselves; "
                             "a longer look back has to be started again.")
        print(f"  {problem}, trying again in {wait} s")
        time.sleep(wait)


def arxiv_search(query, limit=None):
    """Yield arXiv entries, newest first."""
    start, size, total = 0, min(limit or 200, 200), 1
    while start < total:
        for wait in (20, 60, 120, None):
            r = get(ARXIV, {"search_query": query, "start": start, "max_results": size,
                            "sortBy": "submittedDate", "sortOrder": "descending"})
            time.sleep(3)                               # arXiv asks for 3 s between requests
            feed = ET.fromstring(r.content)
            entries = feed.findall("a:entry", NS)
            total = int(feed.findtext("o:totalResults", "0", NS))
            if entries or total <= start:
                break
            if wait is None:                            # arXiv sometimes sends an empty answer
                raise SystemExit("arXiv keeps sending empty answers. The list is saved up to this point.")
            time.sleep(wait)
        for e in entries:
            def text(tag):
                return clean(e.findtext(tag, "", NS))
            arxiv_id = re.sub(r"v\d+$", "", text("a:id").split("/abs/")[-1])
            yield {"date": text("a:published")[:10], "title": text("a:title"),
                   "abstract": text("a:summary"), "doi": text("x:doi").split(" ")[0],
                   "journal": text("x:journal_ref"), "arxiv_id": arxiv_id,
                   "first_author": text("a:author/a:name")}
        start += size
        if limit:
            return


def arxiv_papers(since, cfg):
    def either(phrases):
        return " OR ".join(f'ti:"{p}" OR abs:"{p}"' for p in phrases)
    days = f"submittedDate:[{since:%Y%m%d}0000 TO 209912312359]"
    # Split so that the web address stays short enough.
    terms = cfg["terms"]
    groups = [either(terms[i:i + 12]) for i in range(0, len(terms), 12)]
    if cfg["ambiguous"] and cfg["context"]:
        groups.append(f'({either(cfg["ambiguous"])}) AND ({either(cfg["context"])})')
    seen = {}
    for group in groups:
        for p in arxiv_search(f"cat:astro-ph* AND {days} AND ({group})"):
            seen[p["arxiv_id"]] = p
    return list(seen.values())


def crossref_page(filters, extra):
    r = get(CROSSREF, {"filter": filters + ",type:journal-article,type:proceedings-article",
                       "select": "DOI,title,subtitle,abstract,author,container-title,issued,created", **extra})
    time.sleep(0.5)
    return r.json()["message"]


def crossref_paper(item, since):
    """Turn a Crossref record into a paper, or None if it is an old paper registered late."""
    issued = (item.get("issued", {}).get("date-parts") or [[None]])[0]
    if issued[0] and issued[0] < since.year - 1:
        return None
    author = (item.get("author") or [{}])[0]
    name = " ".join(filter(None, [author.get("given"), author.get("family") or author.get("name")]))
    if re.search("[A-Za-z]", name):                     # "Wen 文 Hou 侯" -> "Wen Hou"
        name = re.sub("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", "", name)
    title, subtitle = (clean((item.get(k) or [""])[0]) for k in ("title", "subtitle"))
    if subtitle and plain(subtitle) not in plain(title):
        title = f"{title.rstrip(' :.')}: {subtitle}"
    return {"date": item["created"]["date-time"][:10], "title": title,
            "abstract": clean(item.get("abstract")), "doi": item["DOI"], "arxiv_id": "",
            "journal": clean((item.get("container-title") or [""])[0]), "first_author": clean(name)}


def journal_papers(since, today, cfg):
    """Yield the journal articles one month at a time."""
    start = since
    while start <= today:
        end, seen = min(start + timedelta(days=30), today), {}
        days = f"from-created-date:{start},until-created-date:{end}"
        issns = ",".join(f"issn:{i}" for i in cfg["journals"].values())
        cursor = "*" if issns else None
        while cursor:
            page = crossref_page(f"{days},{issns}", {"rows": 1000, "cursor": cursor})
            for item in page["items"]:
                seen[item["DOI"].lower()] = item
            cursor = page.get("next-cursor") if len(page["items"]) == 1000 else None
        for search in cfg["title_searches"]:
            for item in crossref_page(days, {"rows": 100, "query.bibliographic": search})["items"]:
                seen[item["DOI"].lower()] = item
        print(f"  journals {start} to {end}: {len(seen)} articles read")
        papers = [p for p in (crossref_paper(i, since) for i in seen.values()) if p]
        yield sorted(papers, key=lambda p: p["date"])
        start = end + timedelta(days=1)


def find_on_arxiv(paper, cfg):
    """Look for the arXiv version of a published paper in the last three years: by title, then among
    the CV papers of the author (titles often change), then by author and any title word.
    These are separate searches because only the newest 200 results of each are read."""
    words = sorted({w for w in plain(paper["title"]).split() if w not in COMMON},
                   key=len, reverse=True)[:4]
    author = surname(paper["first_author"])
    queries = []
    if words:
        queries.append(" AND ".join("ti:" + w for w in words[:3]))
    if author:
        terms = " OR ".join(f'abs:"{t}"' for t in cfg["terms"] + cfg["ambiguous"])
        queries.append(f'au:"{author}" AND ({terms})')
    if words and author:
        queries.append(f"au:\"{author}\" AND ({' OR '.join('ti:' + w for w in words)})")
    oldest = date.fromisoformat(paper["date"]) - timedelta(days=1095)
    for query in queries:
        found = [p for p in arxiv_search(f"cat:astro-ph* AND submittedDate:[{oldest:%Y%m%d}0000 TO "
                                         f"209912312359] AND ({query})", limit=200)
                 # A preprint with the DOI of another article is another paper, e.g. proceedings.
                 if not p["doi"] or same_doi(p, paper) or similarity(p["title"], paper["title"]) == 1]
        match = (next((p for p in found if same_doi(p, paper)), None)
                 or next((p for p in found if same_abstract(p["abstract"], paper["abstract"])), None)
                 or best_match(paper["title"],
                               [p for p in found if same_author(p["first_author"], paper["first_author"])]))
        if match:
            return match
    return None


# ---------- list ----------

def same_doi(a, b):
    return bool(a["doi"]) and a["doi"].lower() == b["doi"].lower()


def lookup(rows, paper):
    for r in rows:
        if paper["arxiv_id"] and r["arxiv_id"] == paper["arxiv_id"] or same_doi(r, paper):
            return r

    def compatible(r):
        if not same_author(r["first_author"], paper["first_author"]):
            return False
        if r["arxiv_id"] and paper["arxiv_id"]:
            return False                                # two different arXiv papers
        journal_dois = [p["doi"] for p in (r, paper) if p["doi"] and not is_arxiv_doi(p["doi"])]
        return len(journal_dois) < 2                    # two different journal papers
    return best_match(paper["title"], [r for r in rows if compatible(r)])


def is_arxiv_doi(doi):
    return doi.lower().startswith("10.48550/")


def add_arxiv(rows, paper, where):
    """Add an arXiv paper, or complete the entry we already have. True if new."""
    row = lookup(rows, paper)
    if row is None:
        doi = paper["doi"] or f"10.48550/arXiv.{paper['arxiv_id']}"
        rows.append({**{f: paper.get(f, "") for f in FIELDS}, "doi": doi,
                     "source": "arXiv", "found_in": where})
        return True
    row["arxiv_id"], row["source"] = paper["arxiv_id"], "arXiv"
    if paper["doi"] and is_arxiv_doi(row["doi"]):
        row["doi"] = paper["doi"]
    row["journal"] = row["journal"] or paper["journal"]
    return False


def add_journal(rows, paper, where, search):
    """Add a published paper, or add its journal DOI to the arXiv entry. True if new.
    A "journal only" paper is searched on arXiv again each time it comes up."""
    row, new = lookup(rows, paper), False
    if row is None or not row["arxiv_id"]:
        preprint = search(paper)
        if preprint is None:
            if row is None:
                rows.append({**{f: paper.get(f, "") for f in FIELDS},
                             "source": "journal only", "found_in": where})
            return row is None
        twin = next((r for r in rows if r["arxiv_id"] == preprint["arxiv_id"]), None)
        if twin is not None:                            # both versions were listed separately
            rows[:] = [r for r in rows if r is not row]
            row = twin
        elif row is None:
            # Listed under the publication date, so that it shows up among the new papers.
            row, new = {**{f: preprint.get(f, "") for f in FIELDS}, "date": paper["date"],
                        "doi": paper["doi"], "found_in": where}, True
            rows.append(row)
        row["arxiv_id"], row["source"] = preprint["arxiv_id"], "arXiv"
    if is_arxiv_doi(row["doi"]) or same_doi(row, paper):
        row["doi"], row["journal"] = paper["doi"], paper["journal"] or row["journal"]
    return new


def excluded(paper, cfg):
    unwanted = {str(x).lower().removeprefix("arxiv:").removeprefix("https://doi.org/") for x in cfg["exclude"]}
    return bool({paper["doi"].lower(), paper["arxiv_id"].lower()} & unwanted) \
        or f"10.48550/arxiv.{paper['arxiv_id']}".lower() in unwanted


def load(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{**r, "arxiv_id": r["arxiv_id"].removeprefix("arXiv:")} for r in csv.DictReader(f)]


def title_html(text):
    r"""Title for the web page, with simple formulas such as $M_{\rm 1}$ or $4^\circ$ as HTML."""
    def formula(match):
        f = match.group(1) or match.group(2)
        f = re.sub(r"\\(?:rm|bf|it|mathrm|mathit|mathbf|text|textrm|boldsymbol|bm|,|;|!)(?![A-Za-z])\s*", "", f)
        f = re.sub(r"\\([A-Za-z]+)\s*", lambda m: SYMBOLS.get(m.group(1), m.group(1)), f)
        f = f.replace("^°", "°").replace("^{°}", "°").replace("-", "−")
        f = re.sub(r"\^(?:\{([^{}]*)\}|(\S))", r"<sup>\1\2</sup>", f)
        f = re.sub(r"_(?:\{([^{}]*)\}|(\S))", r"<sub>\1\2</sub>", f)
        return re.sub(r"[{}\\]", "", f)
    text = html.escape(text.replace("~", " "))
    text = re.sub(r"\\(?:textit|emph|it)\s*\{([^{}]*)\}", r"<i>\1</i>", text)
    return re.sub(r"\$\$([^$]+)\$\$|\$([^$]+)\$", formula, text)


def page(rows, today):
    """Fill page_template.html with the list."""
    out, month = [], None
    for r in rows:
        day = date.fromisoformat(r["date"])
        if (day.year, day.month) != month:
            out.append(("</ul>\n</section>\n" if month else "") + f"<section>\n<h2>{day:%B %Y}</h2>\n<ul>")
            month = (day.year, day.month)
        doi = f"https://doi.org/{quote(r['doi'], safe='/:;.-_')}"
        by = " · ".join(html.escape(x) for x in (r["first_author"], r["journal"]) if x)
        ids = [f'<a href="{doi}">{html.escape(r["doi"])}</a>']
        if not r["arxiv_id"]:
            ids.append('<span class="only">Not on arXiv</span>')
        elif not is_arxiv_doi(r["doi"]):
            number = html.escape(r["arxiv_id"])
            ids.append(f'<a href="https://arxiv.org/abs/{number}">arXiv:{number}</a>')
        if r["found_in"] == "abstract":
            ids.append('<span class="muted">In abstract</span>')
        data = (' data-arxiv="1"' if r["arxiv_id"] else "") + (' data-abstract="1"' if r["found_in"] == "abstract" else "")
        out.append(f'<li{data}><time datetime="{day}">{day.day} {day:%b}</time><div>'
                   f'<a class="title" href="{doi}">{title_html(r["title"])}</a>\n'
                   f'<span class="by">{by}</span>\n<span class="ids">{" ".join(ids)}</span></div></li>')
    out.append("</ul>\n</section>" if rows else "<p>No papers yet.</p>")
    template = Template((ROOT / "page_template.html").read_text(encoding="utf-8"))
    return template.substitute(total=len(rows), updated=f"{today.day} {today:%B %Y}", papers="\n".join(out))


def load_settings():
    cfg = yaml.safe_load((ROOT / "settings.yaml").read_text(encoding="utf-8")) or {}
    for name in ("terms", "ambiguous", "context", "title_searches", "exclude"):
        cfg[name] = [str(x) for x in cfg.get(name) or []]
    cfg["journals"] = cfg.get("journals") or {}
    if not cfg["terms"]:
        raise SystemExit("settings.yaml has no search terms.")
    return cfg


def save(rows, folder):
    rows.sort(key=lambda r: (r["date"], r["title"]), reverse=True)
    with (folder / "papers.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        # With "arXiv:" in front, programs do not turn 2612.03590 into the number 2612.0359.
        writer.writerows({**r, "arxiv_id": r["arxiv_id"] and "arXiv:" + r["arxiv_id"]} for r in rows)
    (folder / "index.html").write_text(page(rows, date.today()), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD",
                    help="look back to this date (default: the last 30 days)")
    args = ap.parse_args()
    today = date.today()
    since = args.since or today - timedelta(days=30)
    cfg = load_settings()
    rows = [r for r in load(DOCS / "papers.csv") if not excluded(r, cfg)]
    new = []

    def wanted(p):
        return None if excluded(p, cfg) or NOT_PAPERS.match(p["title"]) \
            else found_in(p["title"], p["abstract"], cfg)

    print(f"Looking for papers since {since}")
    for p in sorted(arxiv_papers(since, cfg), key=lambda p: p["date"]):
        where = wanted(p)
        if where and add_arxiv(rows, p, where):
            new.append(p)
    print(f"  arXiv: {len(new)} new")
    save(rows, DOCS)
    for month in journal_papers(since, today, cfg):
        for p in month:
            where = wanted(p)
            if where and add_journal(rows, p, where, lambda q: find_on_arxiv(q, cfg)):
                new.append(p)
        save(rows, DOCS)                                # keep what we have if a later month fails

    print(f"{len(new)} new papers, {len(rows)} in the list")
    for p in new:
        print(f"  {p['date']}  {p['title'][:100]}")


if __name__ == "__main__":
    main()
