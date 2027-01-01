"""Discover Alex Lombardi's public arXiv/ePrint preprints and enrich the site.

Preview by default; --apply updates the publication database and builds the site.
Only public bibliographic metadata is consulted; never infer acceptance decisions.
"""
from __future__ import annotations

import argparse
import copy
import difflib
import re
import shutil
import subprocess
import unicodedata
import sys
import time
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from manage import canonical_url, display_author, link_label, normalized, paper_id, parse_citation, request_bytes, save_and_build
from sitegen import pdf_url, preferred_link, read_json

OWNER = "Alex Lombardi"
ALIASES = {normalized(OWNER), normalized("Alex J. Lombardi")}
CATEGORIES = ("quant-ph", "cs.CR", "cs.CC", "cs.DS")
ATOM = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/", "arxiv": "http://arxiv.org/schemas/atom"}
ARXIV_API = "https://export.arxiv.org/api/query"
EPRINT_SEARCH = "https://eprint.iacr.org/search"
# The migration took place in 2026. Older copies may enrich existing entries,
# but older unlisted titles aren't automatically added unless explicitly requested.
DEFAULT_SINCE = 2026


def clean(s):
    return " ".join((s or "").split())


def clean_abstract(text):
    """Join source line wrapping without throwing away real paragraphs or TeX."""
    return '\n\n'.join(clean(p) for p in re.split(r'\n[ \t]*\n', text or '') if p.strip())


def owner_name(name):
    return normalized(display_author(name)) in ALIASES


def author_names(authors):
    return [OWNER if owner_name(name) else clean(display_author(name)) for name in authors]


def get(url):
    """Retry only temporary server failures, not rejected requests."""
    for attempt in range(3):
        try:
            return request_bytes(url)
        except urllib.error.HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise
            retry_after = exc.headers.get("Retry-After", "")
            wait = min(120, int(retry_after)) if retry_after.isdigit() else 5 * (2 ** attempt)
            time.sleep(max(3, wait))
        except (OSError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(5 * (2 ** attempt))


def parse_arxiv(source):
    root = ET.fromstring(source)
    if root.tag != '{http://www.w3.org/2005/Atom}feed':
        raise ValueError('arXiv did not return an Atom feed')
    total_text = root.findtext('o:totalResults', namespaces=ATOM)
    if total_text is None:
        raise ValueError('arXiv feed missing totalResults')
    entries = root.findall('a:entry', ATOM)
    records = []
    for entry in entries:
        title = clean(entry.findtext('a:title', '', ATOM))
        url = entry.findtext('a:id', '', ATOM)
        if '/api/errors' in url:
            raise ValueError('arXiv API: ' + clean(entry.findtext('a:summary', '', ATOM)))
        authors = author_names([a.findtext('a:name', '', ATOM) for a in entry.findall('a:author', ATOM)])
        cats = [c.get('term', '') for c in entry.findall('a:category', ATOM)]
        primary = entry.find('arxiv:primary_category', ATOM)
        if primary is not None and primary.get('term') not in cats:
            cats.append(primary.get('term'))
        if OWNER not in authors or not set(cats).intersection(CATEGORIES):
            continue
        url = canonical_url(url)
        if not re.fullmatch(r'https://arxiv.org/abs/(?:\d{4}\.\d{4,5}|[a-z.\-]+/\d{7})', url):
            raise ValueError(f'Unexpected arXiv identifier: {url}')
        published = entry.findtext('a:published', '', ATOM)
        if not title or not re.match(r'\d{4}-\d\d-\d\d', published):
            raise ValueError(f'Incomplete arXiv metadata for {url}')
        records.append({'title': title, 'authors': authors, 'year': int(published[:4]),
                        'url': url, 'abstract': clean_abstract(entry.findtext('a:summary', '', ATOM)),
                        'arxiv_categories': sorted(set(filter(None, cats)))})
    return records, int(total_text), len(entries)


def discover_arxiv(fetch=get):
    # Search surname broadly enough to include name variants; the parsed author
    # list must still include one of the exact full names above.
    cats = ' OR '.join('cat:' + c for c in CATEGORIES)
    query = f'au:Lombardi AND ({cats})'
    records, start, page_size = [], 0, 100
    while True:
        params = {'search_query': query, 'start': start, 'max_results': page_size,
                  'sortBy': 'submittedDate', 'sortOrder': 'descending'}
        page, total, count = parse_arxiv(fetch(ARXIV_API + '?' + urllib.parse.urlencode(params)))
        records.extend(page)
        start += count
        if start >= total:
            return records
        if count == 0:
            raise ValueError('arXiv pagination ended before totalResults')
        if start > 5000:
            raise ValueError('Unexpectedly large arXiv search; refine author query')
        time.sleep(3)


class EprintSearch(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        href = attrs.get('href', '')
        if tag == 'a' and 'paperlink' in attrs.get('class', '').split() and re.fullmatch(r'/\d{4}/\d+', href):
            if href not in self.ids:
                self.ids.append(href)

    def handle_data(self, data):
        self.text.append(data)


def parse_eprint_search(source):
    parser = EprintSearch()
    parser.feed(source.decode('utf-8', 'replace') if isinstance(source, bytes) else source)
    text = clean(' '.join(parser.text))
    result_count = re.search(r'\b(\d+)\s+results?\s+sorted', text, re.I)
    if result_count and int(result_count.group(1)) != len(parser.ids):
        raise ValueError('ePrint search result count does not match parsed links')
    if not parser.ids and not (result_count or re.search(r'\b(?:no|0)\s+results?\b', text, re.I)):
        raise ValueError('Unrecognized ePrint search response (possibly an error page)')
    return ['https://eprint.iacr.org' + pid for pid in parser.ids]


class EprintAbstract(HTMLParser):
    """ePrint places the abstract in the paragraph following its Abstract heading."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.heading = None
        self.ready = False
        self.capture = False
        self.done = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if re.fullmatch(r'h[1-6]', tag):
            self.heading = []
            self.ready = False
        elif tag == 'p' and self.ready:
            self.capture = True
            self.ready = False
        elif self.capture:
            if tag == 'br':
                self.parts.append('\n')
            elif tag in {'em', 'i', 'strong', 'b', 'code'}:
                self.parts.append({'em': '*', 'i': '*', 'strong': '**', 'b': '**', 'code': '`'}[tag])

    def handle_endtag(self, tag):
        if re.fullmatch(r'h[1-6]', tag) and self.heading is not None:
            self.ready = clean(''.join(self.heading)).casefold() == 'abstract'
            self.heading = None
        elif tag == 'p' and self.capture:
            self.capture = False
            self.done = True
        elif self.capture and tag in {'em', 'i', 'strong', 'b', 'code'}:
            self.parts.append({'em': '*', 'i': '*', 'strong': '**', 'b': '**', 'code': '`'}[tag])

    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)
        elif self.capture:
            self.parts.append(data)


def parse_eprint_paper(source, url):
    html = source.decode('utf-8', 'replace') if isinstance(source, bytes) else source
    meta = parse_citation(html)
    if not meta['title'] or not meta['authors']:
        raise ValueError(f'Incomplete ePrint metadata for {url}')
    abstract = EprintAbstract()
    abstract.feed(html)
    return {'title': clean(meta['title']), 'authors': author_names(meta['authors']),
            'year': int(urllib.parse.urlsplit(url).path.split('/')[1]), 'url': url,
            'abstract': clean_abstract(''.join(abstract.parts))}


def discover_eprint(papers, fetch=get):
    search_url = EPRINT_SEARCH + '?' + urllib.parse.urlencode({'authors': OWNER})
    try:
        links = parse_eprint_search(fetch(search_url))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        print(f'WARNING: ePrint search failed; checking known papers: {exc}', file=sys.stderr)
        links = []
    existing = {canonical_url(l['url']): p for p in papers for l in p['links']}
    # Also fetch known ePrint links if the search omits them; e.g. author-name variants.
    links = list(dict.fromkeys(links + [u for u in existing if u.startswith('https://eprint.iacr.org/')]))
    records, errors = [], []
    for url in links:
        old = existing.get(url)
        # Skip already enriched records, and never use one part's abstract as a
        # substitute for a combined conference-paper entry.
        if old and ((old.get('abstract') and old.get('abstract_origin') != 'pdf') or (len(old['links']) > 1 and any(l['label'].startswith('Part ') for l in old['links']))):
            continue
        time.sleep(1)
        try:
            record = parse_eprint_paper(fetch(url), url)
            if OWNER in record['authors']:
                records.append(record)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            errors.append(f'{url}: {exc}')
    for msg in errors:
        print(f'WARNING: ePrint: {msg}', file=sys.stderr)
    if errors and not records:
        raise ValueError('ePrint retrieval failed for all requested candidates')
    return records


def author_key(authors):
    return sorted(normalized(a) for a in author_names(authors))


def merge_preprints(papers, records, since=DEFAULT_SINCE):
    """Idempotent, additive merge. Keep curated titles, venues, years and notes.

    A common canonical URL matches even if the title changes; a cross-source
    match requires normalized title plus normalized author list. Near matches
    are logged for manual review instead of silently creating duplicates.
    """
    result = copy.deepcopy(papers)
    changes = []
    for record in sorted(records, key=lambda r: (r['year'], r['url']), reverse=True):
        authors = author_names(record['authors'])
        if OWNER not in authors:
            continue
        url = canonical_url(record['url'])
        title = normalized(record['title'])
        by_url = [p for p in result if any(canonical_url(l['url']) == url for l in p['links'])]
        by_title = [p for p in result if normalized(p['title']) == title]
        matches = by_url or by_title
        if len(matches) > 1:
            changes.append(f'REVIEW: multiple matches: {record["title"]}')
            continue
        if matches:
            paper = matches[0]
            if not by_url and author_key(paper['authors']) != author_key(authors):
                changes.append(f'REVIEW: author mismatch: {record["title"]}')
                continue
            if not by_url:
                paper['links'].append({'url': url, 'label': link_label(url)})
                changes.append(f'LINK: {paper["title"]} → {link_label(url)}')
            # Only use an abstract for the actual title, not a different ePrint
            # part of a combined conference entry; preserve manual abstracts.
            if title == normalized(paper['title']) and (not paper.get('abstract') or paper.get('abstract_origin') == 'pdf') and record.get('abstract'):
                paper['abstract'] = record['abstract']
                paper['abstract_source'] = url
                paper['abstract_origin'] = 'metadata'
                changes.append(f'ABSTRACT: {paper["title"]}')
            if record.get('arxiv_categories') and paper.get('arxiv_categories') != record['arxiv_categories']:
                paper['arxiv_categories'] = record['arxiv_categories']
                changes.append(f'CATEGORIES: {paper["title"]}')
            continue
        if record['year'] < since:
            continue
        # A substantially similar title with the same author list may be a
        # renamed version; don't create a second record automatically.
        if any(author_key(p['authors']) == author_key(authors) and
               difflib.SequenceMatcher(None, normalized(p['title']), title).ratio() >= .8 for p in result):
            changes.append(f'REVIEW: possible renamed paper: {record["title"]} ({url})')
            continue
        paper = {'id': paper_id(record['title'], result), 'title': record['title'],
                 'authors': authors, 'year': record['year'], 'kind': 'paper', 'venues': [],
                 'links': [{'label': link_label(url), 'url': url}]}
        if record.get('abstract'):
            paper['abstract'] = record['abstract']
            paper['abstract_source'] = url
            paper['abstract_origin'] = 'metadata'
        if record.get('arxiv_categories'):
            paper['arxiv_categories'] = record['arxiv_categories']
        result.insert(0, paper)
        changes.append(f'NEW: {record["title"]} ({url})')
    return result, changes


# PDF is a fallback only. Poppler can recover ordinary text, but mathematical
# glyph positions and custom TeX macros cannot be reliably reconstructed.
# Require a clear abstract heading AND a clear following-section boundary;
# don't guess from the first arbitrary paragraph or a truncated text extract.
PDF_ABSTRACT_HEADING = re.compile(r'^\s*abstract\b(?:\s*[:.\u2014\u2013-])?\s*(.*)$', re.I)
PDF_ABSTRACT_END = re.compile(
    r'^\s*(?:keywords?\b\s*[:.\u2014-]?|index terms\b|'
    r'(?:[1I]\.?\s+)?introduction\b(?:\s*[:.]?\s*)$|'
    r'1\.?\s+(?:overview|preliminaries|background|motivation)\s*$)', re.I)


def abstract_from_pdf_text(text):
    """Select a complete, clearly demarcated abstract in a text extraction."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        heading = PDF_ABSTRACT_HEADING.match(line)
        if not heading:
            continue
        # 'Abstract algebra ...' can be a title, not an abstract heading.
        if heading.group(1) and not re.match(r'^\s*abstract\s*[:.\u2014\u2013-]', line, re.I):
            continue
        body = [heading.group(1)] if heading.group(1) else []
        for next_line in lines[i + 1:]:
            if PDF_ABSTRACT_END.match(next_line):
                # Extracted section number sometimes occupies its own line.
                while body and not body[-1].strip():
                    body.pop()
                if body and re.fullmatch(r'\s*(?:1|I)\.?\s*', body[-1]):
                    body.pop()
                abstract = clean(' '.join(body))
                if not 60 <= len(abstract) <= 6000 or len(abstract.split()) < 12:
                    return None
                if abstract[-1:] not in '.!?)]”’' or any(unicodedata.category(c) == 'Co' or c == '\ufffd' for c in abstract):
                    return None
                # Don't publish obvious interleaved mathematical layout or
                # hyphenated words we would need to guess how to reconstruct.
                if any(re.fullmatch(r'\s*\d+\s*', l) for l in body) or any(re.search(r'\w-$', l.strip()) for l in body):
                    return None
                return abstract
            body.append(next_line)
            if sum(map(len, body)) > 7000:
                break
    return None


def extract_pdf_abstract(data, executable='pdftotext'):
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
        raise ValueError('Incomplete or non-PDF response')
    # Parse only the first three pages. No OCR, shell commands or TeX execution.
    result = subprocess.run([executable, '-f', '1', '-l', '3', '-enc', 'UTF-8', '-', '-'],
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            check=True, timeout=45)
    return abstract_from_pdf_text(result.stdout.decode('utf-8', 'replace'))


def backfill_pdf_abstracts(papers, fetch=get, extract=extract_pdf_abstract):
    """Try the associated paper PDF only when no metadata abstract is present."""
    result = copy.deepcopy(papers)
    messages = []
    for paper in result:
        if paper.get('abstract') or paper['kind'] == 'thesis' or any(l['label'].startswith('Part ') for l in paper['links']):
            continue
        # Follow the preferred public PDF; never use a PDF for an unrelated work.
        url = pdf_url(preferred_link(paper))
        if not url:
            continue
        # Limit automated PDF fetches to the supported public preprint archives.
        if urllib.parse.urlsplit(url).hostname not in {'arxiv.org', 'eprint.iacr.org'}:
            continue
        try:
            time.sleep(1)
            abstract = extract(fetch(url))
            if not abstract:
                messages.append(f'REVIEW: no reliable PDF abstract found: {paper["title"]}')
                continue
            paper['abstract'] = abstract
            paper['abstract_source'] = url
            paper['abstract_origin'] = 'pdf'
            messages.append(f'PDF ABSTRACT: {paper["title"]}')
        except (OSError, ValueError, subprocess.SubprocessError, urllib.error.URLError) as exc:
            messages.append(f'WARNING: PDF abstract: {paper["title"]}: {exc}')
    return result, messages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Write new metadata and rebuild the site')
    parser.add_argument('--since', type=int, default=DEFAULT_SINCE, help='Earliest year for new entries; existing entries can be enriched from any year')
    parser.add_argument('--source', choices=['both', 'arxiv', 'eprint'], default='both')
    parser.add_argument('--pdf-fallback', action='store_true', help='Try extracting missing abstracts from associated PDFs (requires pdftotext)')
    args = parser.parse_args()
    papers = read_json('publications.json')
    records, succeeded = [], 0
    for name, discover in [('arxiv', discover_arxiv), ('eprint', lambda: discover_eprint(papers))]:
        if args.source not in ('both', name):
            continue
        try:
            items = discover()
            records.extend(items)
            succeeded += 1
            print(f'{name}: {len(items)} matching records retrieved')
        except (OSError, ValueError, ET.ParseError, urllib.error.URLError) as exc:
            print(f'WARNING: {name}: {exc}', file=sys.stderr)
    proposed, changes = merge_preprints(papers, records, args.since)
    if args.pdf_fallback:
        if shutil.which('pdftotext'):
            proposed, pdf_changes = backfill_pdf_abstracts(proposed)
            changes.extend(pdf_changes)
        else:
            print('WARNING: PDF fallback requires pdftotext (Poppler); skipping.', file=sys.stderr)
    if not succeeded and proposed == papers:
        parser.exit(1, 'No publication source succeeded; no data changed.\n')
    print('\n'.join(changes) if changes else 'No changes found.')
    if args.apply and proposed != papers:
        save_and_build(proposed)
        print('Publication data updated and website rebuilt.')
    elif not args.apply:
        print('Preview only. Use --apply to save.')


if __name__ == '__main__':
    main()
