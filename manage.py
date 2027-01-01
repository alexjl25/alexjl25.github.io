#!/usr/bin/env python3
"""Manage publications with a small, standard-library-only command line."""
from __future__ import annotations

import argparse
import datetime as dt
from html.parser import HTMLParser
from html import entities
import json
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from sitegen import ROOT, build, read_json, validate, write_json


def normalized(text):
    text = unicodedata.normalize("NFKD", text).casefold()
    return "".join(c for c in text if c.isalnum() and not unicodedata.combining(c))


def paper_id(title, papers):
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()).strip("-")
    slug = "-".join(slug.split("-")[:8]) or "paper"
    existing = {p["id"] for p in papers}
    candidate, n = slug, 2
    while candidate in existing:
        candidate = f"{slug}-{n}"
        n += 1
    return candidate


def year_in(value):
    if match := re.search(r"\b(?:19|20|21)\d{2}\b", value or ""):
        return int(match.group())


def link_label(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return "arXiv" if host.endswith("arxiv.org") else "ePrint" if host == "eprint.iacr.org" else "DOI" if host == "doi.org" else "Paper"


def canonical_url(url):
    url = url.strip()
    if url.startswith("10."):
        url = "https://doi.org/" + url
    if not re.match(r"https?://", url):
        raise ValueError("Provide an https:// paper URL or DOI.")
    parts = urllib.parse.urlsplit(url)
    if parts.hostname in {"arxiv.org", "www.arxiv.org"}:
        path = re.sub(r"^/pdf/", "/abs/", parts.path).removesuffix(".pdf")
        path = re.sub(r"v\d+$", "", path)
        return "https://arxiv.org" + path
    if parts.hostname == "eprint.iacr.org":
        return "https://eprint.iacr.org" + parts.path.removesuffix(".pdf").rstrip("/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def request_bytes(url, max_bytes=12_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "AcademicSite/1.0 (publication metadata import)"})
    with urllib.request.urlopen(req, timeout=25) as response:
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"Response exceeds {max_bytes} bytes: {url}")
        return data


class CitationMeta(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = {}

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "meta":
            attrs = dict(attrs)
            key = (attrs.get("name") or attrs.get("property") or "").lower()
            if key and attrs.get("content"):
                self.values.setdefault(key, []).append(attrs["content"].strip())

    def get(self, *keys):
        for key in keys:
            if self.values.get(key):
                return self.values[key]
        return []


def display_author(name):
    """Normalize citation metadata that supplies a name as Family, Given."""
    if "," in name:
        parts = [part.strip() for part in name.split(",")]
        if len(parts) == 2 and all(parts):
            return " ".join([parts[1], parts[0]])
        if len(parts) == 3 and all(parts):
            return " ".join([parts[1], parts[0], parts[2]])
    return name.strip()


def parse_citation(head):
    meta = CitationMeta()
    meta.feed(head)
    title = meta.get("citation_title", "dc.title", "dc.title.alternative")
    authors = [display_author(a) for a in meta.get("citation_author", "dc.creator")]
    date = meta.get("citation_date", "citation_publication_date", "dc.date", "dc.date.issued")
    return {"title": title[0] if title else "", "authors": authors, "year": year_in(date[0]) if date else None}


def fetch_metadata(url):
    host = urllib.parse.urlparse(url).hostname
    if host == "doi.org":
        doi = urllib.parse.urlparse(url).path.lstrip("/")
        raw = request_bytes("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/"))
        meta = json.loads(raw)["message"]
        authors = [" ".join(filter(None, [a.get("given"), a.get("family")])) for a in meta.get("author", [])]
        date = meta.get("published", meta.get("issued", {})).get("date-parts", [[]])[0]
        return {"title": (meta.get("title") or [""])[0], "authors": authors, "year": date[0] if date else None}
    if host in {"arxiv.org", "eprint.iacr.org"}:
        return parse_citation(request_bytes(url).decode("utf-8", errors="replace"))
    raise ValueError("Automatic import supports arXiv, IACR ePrint and DOI links. For any other URL, supply --title, --authors and --year.")


def locate(papers, query):
    exact = [p for p in papers if p["id"] == query or normalized(p["title"]) == normalized(query)]
    matches = exact or [p for p in papers if normalized(query) in normalized(p["title"]) or query.casefold() in p["id"].casefold()]
    if len(matches) != 1:
        if not matches:
            raise ValueError(f"No paper matches {query!r}. Use 'list' to see IDs.")
        raise ValueError("Ambiguous paper; use one of these IDs: " + ", ".join(p["id"] for p in matches))
    return matches[0]


def save_and_build(papers):
    validate(papers)
    write_json("publications.json", papers)
    build()


def add(args):
    papers = read_json("publications.json")
    url = canonical_url(args.url)
    if any(canonical_url(link["url"]) == url for p in papers for link in p["links"]):
        raise ValueError("This URL is already in the publication database.")
    meta = {}
    if not (args.title and args.authors and args.year):
        try:
            meta = fetch_metadata(url)
        except (OSError, ValueError, KeyError) as exc:
            raise ValueError(f"Could not retrieve metadata: {exc}. Supply --title, --authors 'A|B|C' and --year.") from exc
    title = args.title or meta.get("title")
    authors = [a.strip() for a in args.authors.split("|") if a.strip()] if args.authors else meta.get("authors")
    year = args.year or meta.get("year")
    if not (title and authors and year):
        raise ValueError("Missing metadata. Supply --title, --authors 'A|B|C' and --year explicitly.")
    if "Alex Lombardi" not in authors:
        raise ValueError("Alex Lombardi is not in the imported author list. Verify the paper or provide --authors explicitly.")
    if any(normalized(p["title"]) == normalized(title) for p in papers):
        raise ValueError("A paper with this title already exists. Use 'venue' to add a conference.")
    paper = {"id": paper_id(title, papers), "title": title, "authors": authors,
             "year": year, "kind": args.kind, "venues": args.venue,
             "links": [{"label": link_label(url), "url": url}]}
    if args.venue and not args.year:
        paper["year"] = year_in(args.venue[0]) or year
    if args.note:
        paper["note"] = args.note
    print(json.dumps(paper, ensure_ascii=False, indent=2))
    if args.preview:
        print("Preview only; no files changed.")
        return
    papers.insert(0, paper)
    save_and_build(papers)
    print(f"Added {paper['id']}; rebuilt public/index.html.")


def venue(args):
    papers = read_json("publications.json")
    paper = locate(papers, args.paper)
    old = paper["venues"].copy()
    if args.remove:
        if args.venue not in old:
            raise ValueError(f"Venue {args.venue!r} does not exist on {paper['id']}.")
        paper["venues"].remove(args.venue)
    elif args.replace:
        paper["venues"] = [args.venue]
    elif args.venue not in old:
        paper["venues"].append(args.venue)
    if args.year:
        paper["year"] = args.year
    elif not old and paper["venues"]:
        paper["year"] = year_in(paper["venues"][0]) or paper["year"]
    if paper["kind"] == "manuscript" and paper["venues"]:
        paper["kind"] = "paper"
    save_and_build(papers)
    print(f"{paper['title']}: {', '.join(paper['venues']) or 'Preprint'}")


def list_papers(args):
    papers = read_json("publications.json")
    for p in papers:
        if args.query and normalized(args.query) not in normalized(" ".join([p["id"], p["title"], *p["authors"], *p["venues"]])):
            continue
        print(f"{p['id']:<32} {p['year']}  {p['title']}  [{', '.join(p['venues']) or p['kind']}]")


def parse_dblp(source):
    """Parse DBLP's author bibliography XML; only conference/CoRR records."""
    # Some DBLP exports use named character entities declared in a remote DTD.
    # Translate known named entities to numeric references without resolving
    # the external DTD or expanding arbitrary entities.
    if isinstance(source, bytes):
        source = source.decode("utf-8")
    def entity(match):
        name = match.group(1)
        if name in {"amp", "lt", "gt", "apos", "quot"}:
            return match.group(0)
        cp = entities.name2codepoint.get(name)
        return f"&#{cp};" if cp else match.group(0)
    source = re.sub(r"&([A-Za-z][A-Za-z0-9]+);", entity, source)
    root = ET.fromstring(source)
    records = []
    for r in root.findall("r"):
        if not len(r):
            continue
        p = r[0]
        key = p.get("key", "")
        if p.tag != "inproceedings" and not key.startswith("journals/corr/"):
            continue
        title_element = p.find("title")
        if title_element is None:
            continue
        title = "".join(title_element.itertext()).strip().rstrip(".")
        year = year_in(p.findtext("year", ""))
        if not title or not year:
            continue
        authors = [re.sub(r"\s+\d{4}$", "", "".join(a.itertext()).strip()) for a in p.findall("author")]
        if "Alex Lombardi" not in authors:
            continue
        venue = p.findtext("booktitle", "").strip()
        # DBLP uses volume suffixes such as "EUROCRYPT (1)".
        venue = re.sub(r"\s+\(\d+\)$", "", venue)
        url = p.findtext("ee") or ("https://dblp.org/rec/" + key if key else "")
        if not url.startswith(("https://", "http://")):
            continue
        records.append({"title": title, "authors": authors, "year": year,
                        "venue": f"{venue} {year}" if venue else "",
                        "url": url, "key": key})
    return records


def propose_dblp(papers, records, since=2026, include_new=False):
    """Return a copy, changing only exact normalized title + author matches.
    New DBLP records are included only when explicitly requested for review.
    """
    import copy
    result = copy.deepcopy(papers)
    messages = []
    by_title = {}
    for record in records:
        if record["year"] >= since:
            by_title.setdefault(normalized(record["title"]), []).append(record)
    for title, group in by_title.items():
        matches = [p for p in result if normalized(p["title"]) == title]
        if len(matches) > 1:
            messages.append(f"REVIEW manually: multiple existing entries match {group[0]['title']}")
            continue
        if matches:
            p = matches[0]
            for record in group:
                if {normalized(a) for a in p["authors"]} != {normalized(a) for a in record["authors"]}:
                    messages.append(f"REVIEW manually: author mismatch for {record['title']}")
                    continue
                v = record["venue"]
                if v and not any(normalized(old).startswith(normalized(v)) for old in p["venues"]):
                    if not p["venues"]:
                        p["year"] = record["year"]
                    p["venues"].append(v)
                    if p["kind"] == "manuscript":
                        p["kind"] = "paper"
                    messages.append(f"VENUE: {p['title']} → {v}")
            continue
        record = max(group, key=lambda r: (bool(r["venue"]), r["year"]))
        messages.append(f"NEW (verify title/duplicate): {record['title']} [{record['venue'] or 'Preprint'}]")
        if include_new:
            preprint = next((r for r in group if not r["venue"]), record)
            new_url = canonical_url(preprint["url"])
            if any(canonical_url(link["url"]) == new_url for p in result for link in p["links"]):
                messages.append("  Skipped; link already exists under a different title.")
                continue
            p = {"id": paper_id(record["title"], result), "title": record["title"],
                 "authors": record["authors"], "year": record["year"], "kind": "paper",
                 "venues": list(dict.fromkeys(r["venue"] for r in group if r["venue"])),
                 "links": [{"label": link_label(new_url), "url": new_url}]}
            result.insert(0, p)
    return result, messages


def sync_dblp(args):
    papers = read_json("publications.json")
    source = Path(args.xml).read_bytes() if args.xml else request_bytes(read_json("profile.json")["dblp_xml"])
    records = parse_dblp(source)
    if not records:
        raise ValueError("No usable records returned from DBLP; no changes made.")
    proposed, messages = propose_dblp(papers, records, args.since, args.include_new)
    print("\n".join(messages) if messages else "No recent changes detected.")
    if args.apply and proposed != papers:
        save_and_build(proposed)
        print("Updated publication data and rebuilt site. Review the changes before publishing.")
    elif not args.apply:
        print("Preview only. Use --apply to update local data; --include-new to include new records.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("build", help="generate static website in public/")
    p.add_argument("--output", type=Path)
    p.set_defaults(func=lambda args: print("Built", build(args.output) if args.output else build()))
    p = commands.add_parser("list", help="list publication IDs")
    p.add_argument("query", nargs="?")
    p.set_defaults(func=list_papers)
    p = commands.add_parser("add", help="import a new paper from an arXiv/ePrint/DOI URL")
    p.add_argument("url")
    p.add_argument("--title")
    p.add_argument("--authors", help="Author names separated by |, in published order")
    p.add_argument("--year", type=int)
    p.add_argument("--venue", action="append", default=[])
    p.add_argument("--kind", choices=["paper", "manuscript", "thesis"], default="paper")
    p.add_argument("--note")
    p.add_argument("--preview", action="store_true")
    p.set_defaults(func=add)
    p = commands.add_parser("venue", aliases=["accept"], help="add a venue to an existing publication")
    p.add_argument("paper", help="Publication ID or unique title fragment")
    p.add_argument("venue", help="e.g. STOC 2027")
    p.add_argument("--year", type=int, help="Override displayed year")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--replace", action="store_true", help="Replace all previous venue labels")
    modes.add_argument("--remove", action="store_true", help="Remove the given venue")
    p.set_defaults(func=venue)
    p = commands.add_parser("sync-dblp", help="review changes from the verified DBLP profile")
    p.add_argument("--since", type=int, default=dt.date.today().year - 1)
    p.add_argument("--xml", help="Use a local DBLP XML file for offline testing")
    p.add_argument("--include-new", action="store_true", help="Also propose adding unfamiliar titles")
    p.add_argument("--apply", action="store_true", help="Write proposed changes to the publication database")
    p.set_defaults(func=sync_dblp)
    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError, ET.ParseError, urllib.error.URLError) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
