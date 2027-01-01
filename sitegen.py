"""Generate a portable static academic website from JSON metadata."""
from __future__ import annotations

from html import escape
from datetime import date
from pathlib import Path
from urllib.parse import urlparse
import json
import re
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
        if paper.get("abstract_image") and not re.fullmatch(r"abstracts/" + re.escape(pid) + r"-[0-9a-f]{12}\.png", paper["abstract_image"]):
            raise ValueError(f"{pid}: invalid abstract excerpt image path")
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


def pdf_url(link):
    """Return the actual PDF URL when the source has a known PDF endpoint."""
    parts = urlparse(link["url"])
    host = parts.hostname or ""
    if host in {"arxiv.org", "www.arxiv.org"} and parts.path.startswith(("/abs/", "/pdf/")):
        return "https://arxiv.org/pdf/" + parts.path.split("/", 2)[2].removesuffix(".pdf")
    if host in {"eprint.iacr.org", "ia.cr"}:
        return "https://eprint.iacr.org" + parts.path.rstrip("/").removesuffix(".pdf") + ".pdf"
    if parts.path.lower().endswith(".pdf"):
        return link["url"]
    return None


def render_pdf_link(paper):
    link = preferred_link(paper)
    direct_pdf = pdf_url(link)
    url = direct_pdf or link["url"]
    is_pdf = direct_pdf is not None
    source = link["label"]
    label = "PDF" if is_pdf else "Paper"
    description = f"{label} — {source}: {paper['title']}"
    icon = ('<span class="pdf-icon" aria-hidden="true"><span>PDF</span></span>' if is_pdf
            else '<span class="file-icon" aria-hidden="true"></span>Paper')
    return (f'<a class="paper-link {"pdf-link" if is_pdf else "source-link"}" href="{e(url)}" '
            f'title="{e(description)}" aria-label="{e(description)}">{icon}</a>')


# Protect TeX from the Markdown formatter. The original expression remains
# visible until the browser typesets it, and also if typesetting is unavailable.
ABSTRACT_MATH = re.compile(
    r"(?<!\\)(?:\$\$.*?(?<!\\)\$\$|\\\[.*?\\\]|\\\(.*?\\\)|"
    r"(?<!\$)\$(?!\$)(?:\\.|[^\\$])+?(?<!\\)\$(?!\$)|"
    r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}.*?\\end\{\1\})", re.S
)
# Small, deliberately restricted Markdown/LaTeX prose subset; raw HTML is
# always escaped. Formulas are separate tokens so underscores and stars in
# TeX can never be misinterpreted as Markdown emphasis.
PROSE_MARKUP = re.compile(
    r"(`[^`\n]+`|\*\*[^*]+\*\*|(?<!\*)\*[^*\n]+\*(?!\*)|"
    r"(?<!\w)_[^_\n]+_(?!\w)|\\(?:emph|textit|textbf|texttt)\{[^{}]*\}|"
    r"\[[^\]\n]+\]\(https?://[^\s)]+\))"
)


def render_abstract(text):
    # Use placeholders (not HTML) to preserve math inside emphasis tags.
    expressions = []
    # Pick a sentinel that cannot collide with the original abstract.
    sentinel = '\x00MATH'
    while sentinel in text:
        sentinel += '_'
    token_re = re.compile(re.escape(sentinel) + r'(\d+)\x00')

    def math_token(match):
        raw = match.group(0)
        display = raw.startswith(('$$', r'\[', r'\begin{'))
        if raw.startswith(r'\begin{'):
            tex = raw
        elif raw.startswith(('$$', r'\[', r'\(')):
            tex = raw[2:-2]
        else:
            tex = raw[1:-1]
        classes = 'abstract-math display-math' if display else 'abstract-math'
        expressions.append(f'<span class="{classes}" data-tex="{e(tex)}" data-display="{str(display).lower()}">{e(raw)}</span>')
        return sentinel + str(len(expressions) - 1) + '\x00'

    protected = ABSTRACT_MATH.sub(math_token, text)

    def literal(part):
        return e(part)

    def inline(part):
        pieces, pos = [], 0
        for m in PROSE_MARKUP.finditer(part):
            pieces.append(literal(part[pos:m.start()]))
            raw = m.group(0)
            if raw.startswith('`'):
                pieces.append('<code>' + literal(raw[1:-1]) + '</code>')
            elif raw.startswith('**'):
                pieces.append('<strong>' + inline(raw[2:-2]) + '</strong>')
            elif raw.startswith(('*', '_')):
                pieces.append('<em>' + inline(raw[1:-1]) + '</em>')
            elif raw.startswith('\\'):
                command, value = raw[1:-1].split('{', 1)
                tag = {'emph': 'em', 'textit': 'em', 'textbf': 'strong', 'texttt': 'code'}[command]
                pieces.append(f'<{tag}>' + inline(value) + f'</{tag}>')
            else:
                label, url = raw[1:-1].split('](', 1)
                pieces.append(literal(raw) if sentinel in url else anchor(label, url))
            pos = m.end()
        pieces.append(literal(part[pos:]))
        return ''.join(pieces)

    html = ''.join('<p>' + inline(part.strip()) + '</p>'
                   for part in re.split(r'\n[ \t]*\n', protected) if part.strip())
    return token_re.sub(lambda m: expressions[int(m.group(1))], html)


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
    abstract = ""
    if paper.get("abstract"):
        origin = paper.get("abstract_origin")
        if paper.get("abstract_image"):
            # The original PDF typography is authoritative, particularly for
            # equations that a text extractor cannot reconstruct reliably.
            summary = "Abstract"
            body = (f'<img class="abstract-excerpt" src="assets/{e(paper["abstract_image"])}" '
                    f'alt="{e(paper["abstract"])}" loading="lazy">')
        else:
            status = paper.get("abstract_pdf", {}).get("status")
            summary = ("Abstract (archive metadata)" if origin == "metadata" else
                       "Abstract (formula layout unverified)" if origin == "pdf_layout_review" or status == "math_review" else
                       "Abstract")
            body = render_abstract(paper["abstract"])
        abstract = (f'<details class="paper-abstract"><summary>{e(summary)}</summary>'
                    f'<div class="abstract-body">{body}</div></details>')
    note = f'<p class="paper-note">{e(paper["note"])}</p>' if paper.get("note") else ""
    return (
        f'<article class="paper" id="{e(paper["id"])}" data-kind="{e(paper["kind"])}" '
        f'data-year="{paper["year"]}" data-preprint="{str(not paper["venues"]).lower()}">'
        f'<h4 class="paper-title">{title}</h4><p class="paper-authors">{author_html}</p>'
        f'<div class="paper-meta">{venue}{link_html}</div>{note}{abstract}</article>'
    )


def submission_date(value):
    """Strict ISO date from source metadata; don't manufacture day/month values."""
    if not value or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def preprint_order_key(paper):
    """Earliest known original posting, never an update or discovery date.

    If the full date is not yet known, the archive identifier supplies a
    year (ePrint) or month (arXiv) and an in-archive sequence tie-breaker.
    Exact dates take precedence over unknown day/month in the same period.
    """
    evidence = []
    for link in paper['links']:
        actual = submission_date(link.get('submitted'))
        if actual:
            evidence.append((actual.year, actual.month, actual.day, 0))
            continue
        parts = urlparse(link['url'])
        if parts.hostname in {'arxiv.org', 'www.arxiv.org'}:
            m = re.search(r'/(\d{2})(\d{2})\.(\d{4,5})(?:v\d+)?(?:\.pdf)?$', parts.path)
            if m and 1 <= int(m[2]) <= 12:
                evidence.append((2000 + int(m[1]), int(m[2]), 0, int(m[3])))
        elif parts.hostname in {'eprint.iacr.org', 'ia.cr'}:
            m = re.fullmatch(r'/(\d{4})/(\d+)(?:\.pdf)?/?', parts.path)
            if m:
                evidence.append((int(m[1]), 0, 0, int(m[2])))
    if not evidence:
        return (paper['year'], 0, 0, 0)
    earliest_year = min(k[0] for k in evidence)
    same_year = [k for k in evidence if k[0] == earliest_year]
    known_months = [k for k in same_year if k[1]]
    if not known_months:
        return min(same_year)
    earliest_month = min(k[1] for k in known_months)
    same_month = [k for k in known_months if k[1] == earliest_month]
    return min([k for k in same_month if k[2]] or same_month)


def publication_order_key(paper):
    # The displayed/curated year is the primary key, intentionally taking
    # precedence over the underlying preprint date for conference papers.
    return (paper['year'], *preprint_order_key(paper))


def render_pubs(papers, authors, owner):
    sections = []
    for kind, heading in [("paper", "Conference publications and preprints"), ("manuscript", "Manuscripts"), ("thesis", "Theses")]:
        items = sorted((p for p in papers if p["kind"] == kind), key=publication_order_key, reverse=True)
        if not items:
            continue
        groups = []
        for year in sorted({p["year"] for p in items}, reverse=True):
            articles = "".join(render_paper(p, authors, owner) for p in items if p["year"] == year)
            groups.append(f'<div class="year-group"><div class="year-label">{year}</div><div>{articles}</div></div>')
        sections.append(f'<div class="pub-group"><h3 class="group-heading">{heading}</h3>{"".join(groups)}</div>')
    return "".join(sections)


def render_bio_paragraph(paragraph):
    """Render the owner's exact prose, preserving paragraph-specific links."""
    prose = paragraph["text"]
    links = paragraph.get("links", {})
    if not links:
        return f"<p>{e(prose)}</p>"
    pattern = "(" + "|".join(re.escape(label) for label in sorted(links, key=len, reverse=True)) + ")"
    return "<p>" + "".join(anchor(part, links[part]) if part in links else e(part) for part in re.split(pattern, prose)) + "</p>"


def build(output=PUBLIC):
    profile = read_json("profile.json")
    papers = read_json("publications.json")
    authors = read_json("authors.json")
    courses = read_json("teaching.json")
    service = read_json("service.json")
    validate(papers, profile["name"])
    for paper in papers:
        image = paper.get('abstract_image')
        if image and not (ROOT / 'assets' / image).is_file():
            raise ValueError(f"{paper['id']}: missing PDF abstract image {image}")
    contact = [anchor(profile["email"], "mailto:" + profile["email"])]
    contact.extend(anchor(link["label"], link["url"]) for link in profile["links"])
    paragraphs = "".join(render_bio_paragraph(p) for p in profile["bio"])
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
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.19.6/dist/katex.min.css" integrity="sha384-BEr4uE5jhhMZajMxrUuiDsUH3oYU4Sa5CAHJFgwRcgDPPGPQYWen85GahgSWzGOr" crossorigin="anonymous">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.6/dist/katex.min.js" integrity="sha384-XiaKOUE+Icv8TQR/khDY2VqGlKBvSNShT4Fj7d5e+K0XvRjP1jhIpNN18oG+Vvd/" crossorigin="anonymous"></script>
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
        <div class="bio">{paragraphs}</div>
        <div class="contact">{''.join(contact)}</div>
      </div>
      {portrait}
    </section>
    <section id="publications" class="content-section" aria-labelledby="pub-heading">
      <div class="section-heading"><h2 id="pub-heading">Publications</h2></div>
      <div class="pub-controls" hidden>
        <label class="search"><span aria-hidden="true" class="search-icon">⌕</span><input id="paper-search" type="search" aria-label="Search publications" placeholder="Search title, author, venue, year…"></label>
        <select id="paper-filter" aria-label="Filter publications"><option value="all">All publications</option><option value="paper">Conference papers &amp; preprints</option><option value="preprint">Preprints only</option><option value="manuscript">Manuscripts</option><option value="thesis">Theses</option></select>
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
