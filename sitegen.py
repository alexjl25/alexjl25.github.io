"""Generate a portable static academic website from JSON metadata."""
from __future__ import annotations

from html import escape
from pathlib import Path
from urllib.parse import urlparse
import json
import shutil

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PUBLIC = ROOT / "public"
KINDS = {"paper", "manuscript", "thesis"}


def read_json(filename):
    return json.loads((DATA / filename).read_text(encoding="utf-8"))


def write_json(filename, value):
    path = DATA / filename
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def validate(papers, owner="Alex Lombardi"):
    seen = set()
    for paper in papers:
        pid = paper.get("id", "")
        if not pid or not all(c.isascii() and (c.isalnum() or c == "-") for c in pid):
            raise ValueError(f"Invalid paper ID: {pid!r}")
        if pid in seen:
            raise ValueError(f"Duplicate paper ID: {pid}")
        seen.add(pid)
        if not paper.get("title") or not paper.get("authors"):
            raise ValueError(f"{pid}: title and authors must be supplied")
        if paper.get("kind") not in KINDS:
            raise ValueError(f"{pid}: invalid kind")
        if not isinstance(paper.get("year"), int) or not 1900 <= paper["year"] <= 2200:
            raise ValueError(f"{pid}: invalid year")
        if not isinstance(paper.get("venues"), list) or any(not isinstance(v, str) or not v.strip() for v in paper["venues"]):
            raise ValueError(f"{pid}: venues must be a list of nonempty strings")
        if not isinstance(paper.get("links"), list) or not paper["links"]:
            raise ValueError(f"{pid}: at least one public link is required")
        for link in paper.get("links", []):
            parsed = urlparse(link.get("url", ""))
            if parsed.scheme not in {"https", "http"} or not parsed.netloc or not link.get("label"):
                raise ValueError(f"{pid}: invalid link {link}")
        if owner not in paper["authors"]:
            raise ValueError(f"{pid}: {owner} missing from author list")


def e(value):
    return escape(str(value), quote=True)


def anchor(label, url, css=""):
    return f'<a href="{e(url)}"{f" class={chr(34)}{e(css)}{chr(34)}" if css else ""}>{e(label)}</a>'


def preferred_link(paper):
    """Select a single public paper link, favoring arXiv for quantum papers."""
    links = paper["links"]
    quantum = "quant-ph" in paper.get("arxiv_categories", [])
    def source(link):
        host = urlparse(link["url"]).hostname or ""
        if host in {"arxiv.org", "www.arxiv.org"}:
            return "arXiv"
        if host in {"eprint.iacr.org", "ia.cr"}:
            return "ePrint"
        return "other"
    order = ["arXiv", "ePrint", "other"] if quantum else ["ePrint", "arXiv", "other"]
    return min(links, key=lambda link: order.index(source(link)))


def render_pdf_link(paper):
    link = preferred_link(paper)
    url = link["url"]
    parts = urlparse(url)
    host = parts.hostname or ""
    is_pdf = parts.path.lower().endswith(".pdf")
    source = link["label"]
    if host in {"arxiv.org", "www.arxiv.org"} and parts.path.startswith(("/abs/", "/pdf/")):
        url = "https://arxiv.org/pdf/" + parts.path.split("/", 2)[2].removesuffix(".pdf")
        is_pdf = True
        source = "arXiv"
    elif host in {"eprint.iacr.org", "ia.cr"}:
        url = "https://eprint.iacr.org" + parts.path.rstrip("/").removesuffix(".pdf") + ".pdf"
        is_pdf = True
        source = "ePrint" if source == "ePrint" else source
    label = "PDF" if is_pdf else "Paper"
    description = f"{label} — {source}: {paper['title']}"
    return (f'<a class="paper-link {"pdf-link" if is_pdf else "source-link"}" href="{e(url)}" '
            f'title="{e(description)}" aria-label="{e(description)}">'
            f'<span class="file-icon" aria-hidden="true"></span>{label}</a>')


def render_paper(paper, author_links, owner):
    title = e(paper["title"])
    author_html = ", ".join(
        f'<span class="self-author">{e(name)}</span>' if name == owner
        else anchor(name, author_links[name]) if name in author_links else e(name)
        for name in paper["authors"]
    )
    if paper["venues"]:
        venue = '<span class="venue">' + e(" · ".join(paper["venues"])) + "</span>"
    elif paper["kind"] == "paper":
        venue = '<span class="venue preprint">Preprint</span>'
    else:
        venue = ""
    link_html = render_pdf_link(paper)
    abstract = ('<details class="paper-abstract"><summary>Abstract</summary>'
                f'<p>{e(paper["abstract"])}</p></details>') if paper.get("abstract") else ""
    note = f'<p class="paper-note">{e(paper["note"])}</p>' if paper.get("note") else ""
    return (
        f'<article class="paper" id="{e(paper["id"])}" data-kind="{e(paper["kind"])}" '
        f'data-year="{paper["year"]}" data-preprint="{str(not paper["venues"]).lower()}">'
        f'<h4 class="paper-title">{title}</h4><p class="paper-authors">{author_html}</p>'
        f'<div class="paper-meta">{venue}{link_html}</div>{note}{abstract}</article>'
    )


def render_pubs(papers, authors, owner):
    sections = []
    for kind, heading in [("paper", "Conference publications and preprints"), ("manuscript", "Manuscripts"), ("thesis", "Theses")]:
        items = [p for p in papers if p["kind"] == kind]
        if not items:
            continue
        groups = []
        for year in sorted({p["year"] for p in items}, reverse=True):
            articles = "".join(render_paper(p, authors, owner) for p in items if p["year"] == year)
            groups.append(f'<div class="year-group"><div class="year-label">{year}</div><div>{articles}</div></div>')
        sections.append(f'<div class="pub-group"><h3 class="group-heading">{heading}</h3>{"".join(groups)}</div>')
    return "".join(sections)


def build(output=PUBLIC):
    profile = read_json("profile.json")
    papers = read_json("publications.json")
    authors = read_json("authors.json")
    courses = read_json("teaching.json")
    service = read_json("service.json")
    validate(papers, profile["name"])
    contact = [anchor(profile["email"], "mailto:" + profile["email"])]
    contact.extend(anchor(link["label"], link["url"]) for link in profile["links"])
    paragraphs = "".join(f"<p>{e(p)}</p>" for p in profile["bio"])
    prospective = profile["prospective"]
    apply_text = "apply to our PhD program"
    if apply_text in prospective:
        prospective = e(prospective).replace(apply_text, anchor(apply_text, profile["apply_url"]))
    else:
        prospective = e(prospective)
    teaching = "".join(
        f'<div class="course-row"><div class="term">{e(row["term"])} {row["year"]}</div>'
        f'<p class="course-title">{anchor(row["code"], row["url"])} {e(row["title"])}</p></div>'
        for row in courses
    )
    committees = "".join(anchor(row["venue"], row["url"]) for row in service)
    portrait = ""
    if profile.get("portrait"):
        portrait = f'<img class="portrait" src="{e(profile["portrait"])}" alt="Portrait of {e(profile["name"])}" width="200" height="281">'
    content = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{e(profile['name'])} — {e(profile['position'])}, {e(profile['institution'])}. Research in cryptography and theoretical computer science.">
  <title>{e(profile['name'])} | {e(profile['institution'])}</title>
  <link rel="stylesheet" href="assets/site.css">
  <script src="assets/site.js" defer></script>
</head>
<body>
  <header class="site-header"><div class="header-inner">
    <a class="wordmark" href="#home">{e(profile['name'])}</a>
    <nav aria-label="Main navigation"><a href="#publications">Publications</a><a href="#teaching">Teaching</a><a href="#service">Service</a></nav>
  </div></header>
  <main id="home">
    <section class="hero" aria-labelledby="name">
      <div class="hero-copy">
        <div class="hero-top"><h1 id="name">{e(profile['name'])}</h1></div>
        <div class="bio">{paragraphs}<p>{prospective}</p></div>
        <div class="contact">{''.join(contact)}</div>
      </div>
      {portrait}
    </section>
    <section id="publications" class="content-section" aria-labelledby="pub-heading">
      <div class="section-heading"><h2 id="pub-heading">Publications</h2></div>
      <div class="pub-controls" hidden>
        <label class="search"><span aria-hidden="true" class="search-icon">⌕</span><input id="paper-search" type="search" aria-label="Search publications" placeholder="Search title, author, venue, year…"></label>
        <select id="paper-filter" aria-label="Filter publications"><option value="all">All publications</option><option value="paper">Conference papers &amp; preprints</option><option value="preprint">Preprints only</option><option value="manuscript">Manuscripts</option><option value="thesis">Theses</option></select>
        <span id="paper-count" class="count" aria-live="polite"></span>
      </div>
      <p id="no-results" hidden>No publications match your search.</p>
      {render_pubs(papers, authors, profile['name'])}
    </section>
    <section id="teaching" class="content-section" aria-labelledby="teaching-heading">
      <h2 id="teaching-heading">Teaching</h2>{teaching}
    </section>
    <section id="service" class="content-section" aria-labelledby="service-heading">
      <h2 id="service-heading">Service</h2>
      <h3>Program committees</h3><div class="committees">{committees}</div>
    </section>
  </main>
  <footer>{e(profile['name'])} · {e(profile['institution'])}</footer>
</body>
</html>
"""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(content, encoding="utf-8")
    shutil.copytree(ROOT / "assets", output / "assets", dirs_exist_ok=True)
    (output / ".nojekyll").touch()
    return output
