"""Discover Alex Lombardi's public arXiv/ePrint preprints and enrich the site.

Preview by default; --apply updates the publication database and builds the site.
Consult public bibliographic metadata and associated PDFs; never infer acceptance decisions.
"""
from __future__ import annotations

import argparse
from datetime import date
from http.client import HTTPException
import copy
import os
import json
import hashlib
import urllib.request
import difflib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from manage import canonical_url, display_author, link_label, normalized, paper_id, parse_citation, request_bytes, save_and_build
from sitegen import ROOT, read_json, write_json, submission_date, preferred_link, pdf_url
from pdf_abstracts import (abstract_from_pdf_text, extract_pdf_abstract, extract_pdf_excerpt, excerpt_rectangle, sync_pdf_abstracts,
                           local_pdf_fetcher, pdf_text)

OWNER = "Alex Lombardi"
ALIASES = {normalized(OWNER), normalized("Alex J. Lombardi")}
CATEGORIES = ("quant-ph", "cs.CR", "cs.CC", "cs.DS")
ATOM = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/", "arxiv": "http://arxiv.org/schemas/atom"}
ARXIV_API = "https://export.arxiv.org/api/query"
EPRINT_FEED = "https://eprint.iacr.org/rss/atom.xml"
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


def get(url, max_bytes=12_000_000):
    """Retry only temporary server failures, not rejected requests."""
    for attempt in range(3):
        try:
            return request_bytes(url, max_bytes=max_bytes)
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
                        'url': url, 'submitted': published[:10], 'revision': entry.findtext('a:updated', '', ATOM) or published, 'abstract': clean_abstract(entry.findtext('a:summary', '', ATOM)),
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


class EprintHistory(HTMLParser):
    """The archive history uses <dt>History</dt> followed by date-bearing <dd>s.

    citation_publication_date is year-only on ePrint. The received date is
    the original submission, and a revision must never become the sort date.
    """
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.field = None
        self.buffer = []
        self.history = False
        self.received = []
        self.approved = []
        self.revised = []

    def handle_starttag(self, tag, attrs):
        if tag in {'dt', 'dd'}:
            self.field, self.buffer = tag, []
        if tag == 'dt':
            self.history = False

    def handle_data(self, data):
        if self.field:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag != self.field:
            return
        text = clean(''.join(self.buffer))
        if tag == 'dt':
            self.history = text.casefold() == 'history'
        elif self.history:
            match = re.match(r'^(\d{4}-\d{2}-\d{2}):\s*(received|approved|revised)\b', text, re.I)
            if match and submission_date(match[1]):
                {'received': self.received, 'approved': self.approved, 'revised': self.revised}[match[2].lower()].append(match[1])
        self.field = None

    def original_date(self):
        return min(self.received or self.approved, default=None)

    def revision_date(self):
        # Approval can happen days after the file was submitted.
        return max(self.received + self.revised, default=None)


def parse_eprint_paper(source, url):
    html = source.decode('utf-8', 'replace') if isinstance(source, bytes) else source
    meta = parse_citation(html)
    if not meta['title'] or not meta['authors']:
        raise ValueError(f'Incomplete ePrint metadata for {url}')
    abstract = EprintAbstract()
    abstract.feed(html)
    history = EprintHistory()
    history.feed(html)
    return {'title': clean(meta['title']), 'authors': author_names(meta['authors']),
            'year': int(urllib.parse.urlsplit(url).path.split('/')[1]), 'url': url,
            'submitted': history.original_date(), 'revision': history.revision_date(), 'abstract': clean_abstract(''.join(abstract.parts))}


def parse_eprint_atom(source):
    """Read only the officially offered Atom metadata feed."""
    root = ET.fromstring(source)
    if root.tag != '{http://www.w3.org/2005/Atom}feed':
        raise ValueError('ePrint did not return an Atom feed')
    records = []
    for entry in root.findall('a:entry', ATOM):
        authors = author_names([a.findtext('a:name', '', ATOM) for a in entry.findall('a:author', ATOM)])
        if OWNER not in authors:
            continue
        url = entry.findtext('a:id', '', ATOM)
        if not re.fullmatch(r'https://eprint\.iacr\.org/\d{4}/\d+', url):
            raise ValueError('Unexpected ePrint report ID: ' + url)
        title = clean(entry.findtext('a:title', '', ATOM))
        published = entry.findtext('a:published', '', ATOM)
        updated = entry.findtext('a:updated', '', ATOM)
        if not title or not submission_date(published[:10]):
            raise ValueError('Incomplete ePrint Atom entry: ' + url)
        records.append({'title': title, 'authors': authors, 'year': int(url.split('/')[-2]),
                        'url': url, 'submitted': published[:10], 'date_kind': 'published',
                        'revision': updated or published,
                        'abstract': clean_abstract(entry.findtext('a:summary', '', ATOM) or entry.findtext('a:content', '', ATOM))})
    return records


def discover_eprint(papers=None, fetch=request_bytes):
    # One request to the explicitly approved metadata feed; no search-page
    # scraping, individual landing-page requests, retries, or PDF downloads.
    return parse_eprint_atom(fetch(EPRINT_FEED))


def fetch_arxiv_pdf(url):
    if urllib.parse.urlsplit(url).hostname != 'arxiv.org':
        raise ValueError('Automatic downloads are restricted to arXiv PDF URLs')
    return get(url, max_bytes=64_000_000)


class MirrorRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = urllib.parse.urlsplit(newurl)
        if new.scheme != 'https' or new.hostname != 'opencryptology.org':
            raise ValueError('Refusing a mirror redirect outside opencryptology.org')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def mirror_fetch(url, max_bytes=64_000_000):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != 'https' or parts.hostname != 'opencryptology.org':
        raise ValueError('Only the documented independent mirror is allowed')
    req = urllib.request.Request(url, headers={'User-Agent': 'AcademicSite/1.0 (https://alexjl25.github.io/)'})
    opener = urllib.request.build_opener(MirrorRedirects())
    with opener.open(req, timeout=30) as response:
        data = response.read(max_bytes+1)
    if len(data) > max_bytes:
        raise ValueError('Mirror response exceeds size limit')
    return data


# Reviewed byline variants. Keep the website's chosen names and links intact.
MIRROR_NAMES = {'Yael Tauman Kalai': 'Yael Kalai', 'David Wu': 'David J. Wu'}


def mirror_names(authors):
    return [MIRROR_NAMES.get(a, a) for a in author_names(authors)]


def check_archived_copy(data, paper, revision):
    """Match a dated byline or corroborate an archived copy against known prose."""
    header = re.split(r'(?im)^\s*abstract\b', pdf_text(data, last_page=1), maxsplit=1)[0][:2500]
    byline = normalized(header)
    if not all(normalized(a) in byline or normalized(b) in byline
               for a, b in zip(paper['authors'], mirror_names(paper['authors']))):
        raise ValueError('The archived PDF byline could not be confirmed')
    stamp = date.fromisoformat(revision)
    month = stamp.strftime('%B')
    dates = (revision, f'{month} {stamp.day}, {stamp.year}', f'{stamp.day} {month} {stamp.year}')
    if any(re.search(r'(?<!\d)' + re.escape(value) + r'(?!\d)', clean(header)) for value in dates):
        return {'printed_date_checked': True}
    # A typesetting date can precede submission, or be omitted. In that
    # case only accept an identifiable, complete abstract with matching
    # prose. The displayed formulas still come from the actual PDF.
    if paper.get('abstract'):
        region = excerpt_rectangle(pdf_text(data, options=('-bbox-layout',), last_page=2))
        if region:
            def words(s):
                s = re.sub(r'\\[A-Za-z]+', ' ', s)
                return re.findall(r'[a-z]{4,}', s.casefold())
            known, printed = words(paper['abstract']), words(region[2])
            score = difflib.SequenceMatcher(None, known, printed, autojunk=False).ratio()
            if len(known) >= 12 and score >= 0.90:
                return {'printed_date_checked': False, 'abstract_prose_similarity': round(score, 4)}
    raise ValueError('Could not corroborate this archived copy with its date or abstract')


def fetch_mirror_paper(paper, fetch=mirror_fetch):
    """Exactly one explicitly selected report, never an ePrint HTTP request.

    A mirror's current flag and SHA-256 are evidence about its own copy,
    not independent proof of the latest ePrint version.
    """
    if OWNER not in author_names(paper['authors']):
        raise ValueError('Only publications by the website owner are eligible')
    sources = [l for l in paper['links'] if urllib.parse.urlsplit(l['url']).hostname == 'eprint.iacr.org']
    if len(sources) != 1:
        raise ValueError('Select a paper with exactly one ePrint identifier')
    link = sources[0]
    url = canonical_url(link['url'])
    report = urllib.parse.urlsplit(url).path.strip('/')
    if not re.fullmatch(r'\d{4}/\d+', report):
        raise ValueError('Invalid ePrint report ID')
    metadata_url = 'https://opencryptology.org/api/papers/' + report
    meta = json.loads(fetch(metadata_url, 2_000_000))
    if not isinstance(meta, dict) or str(meta.get('id')) != report or meta.get('original_url') != url:
        raise ValueError('Mirror report identity does not match')
    authors = meta.get('authors')
    if (not isinstance(meta.get('title'), str) or not isinstance(authors, list)
            or not all(isinstance(name, str) for name in authors)
            or normalized(meta['title']) != normalized(paper['title'])
            or author_key(mirror_names(authors)) != author_key(mirror_names(paper['authors']))):
        raise ValueError('Mirror title or authors differ; manual review required')
    pdf, dates = meta.get('pdf'), meta.get('dates')
    if (not isinstance(pdf, dict) or not isinstance(dates, dict) or dates.get('withdrawn')
            or meta.get('withdrawn') or meta.get('withdrawn_on') or pdf.get('withdrawn')
            or pdf.get('current') is False or pdf.get('maybe_stale') or pdf.get('newer_on_eprint')):
        raise ValueError('Missing, withdrawn, or outdated mirror copy')
    revision_date = dates.get('updated') or dates.get('submitted')
    previous = paper.get('abstract_pdf', {}).get('mirror', {})
    known_revision = max(str(link.get('revision') or '')[:10], str(previous.get('revision') or '')[:10])
    revision_day = str(revision_date)[:10]
    if not submission_date(revision_day) or (known_revision and revision_day < known_revision):
        raise ValueError('Mirror metadata predates the known ePrint revision')
    archived = pdf.get('current') is not True
    if archived:
        captured = str(pdf.get('source_date') or '')[:10]
        if (pdf.get('current') is not None or pdf.get('maybe_stale') is not False
                or not submission_date(captured) or captured < revision_day):
            raise ValueError('Could not establish the revision of this archived copy')
    digest = pdf.get('sha256', '')
    size = pdf.get('size')
    pdf_link = pdf.get('url', '')
    expected_url = 'https://opencryptology.org/' + report + '.pdf'
    if (pdf_link != expected_url or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)
            or type(size) is not int or not 0 < size <= 64_000_000):
        raise ValueError('Mirror supplied unexpected PDF URL, size, or hash')
    prior = paper.get('abstract_pdf', {})
    image = paper.get('abstract_image')
    has_asset = prior.get('status') != 'excerpt' or (image and (ROOT / 'assets' / image).is_file())
    if (has_asset and prior.get('sha256') == digest and prior.get('status') in {'verified', 'extracted', 'excerpt'} and
        paper.get('abstract_origin') in {'pdf', 'pdf_verified_metadata', 'pdf_excerpt'}):
        return None, {'url': expected_url, 'sha256': digest}
    data = fetch(expected_url, size)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest or not data.startswith(b'%PDF-'):
        raise ValueError('Mirror file does not match its declared size and SHA-256')
    evidence = check_archived_copy(data, paper, revision_day) if archived else {'printed_date_checked': False}
    return data, {'url': expected_url, 'sha256': digest, 'revision': revision_date,
                  'source': pdf.get('source'), 'captured': pdf.get('source_date'),
                  'current': pdf.get('current'), **evidence}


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
    # Process oldest first because new records are prepended. Rendering also
    # sorts explicitly, independent of acquisition order.
    for record in sorted(records, key=lambda r: (r['year'], r.get('submitted') or '', r['url'])):
        authors = author_names(record['authors'])
        if OWNER not in authors:
            continue
        url = canonical_url(record['url'])
        title = normalized(record['title'])
        submitted = record.get('submitted') if submission_date(record.get('submitted')) else None
        revision = record.get('revision')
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
            # Store dates per source to handle cross-posts without making
            # a later source move an already-published paper forward.
            link = next(l for l in paper['links'] if canonical_url(l['url']) == url)
            if revision and link.get('revision') != revision:
                link['revision'] = revision
                changes.append(f'REVISION: {paper["title"]} ({link_label(url)})')
            if submitted:
                if link.get('submitted') != submitted and not (record.get('date_kind') == 'published' and link.get('submitted')):
                    link['submitted'] = submitted
                    changes.append(f'DATE: {paper["title"]} → {submitted} ({link_label(url)})')
            # Only use an abstract for the actual title, not a different ePrint
            # part of a combined conference entry; preserve manual abstracts.
            if title == normalized(paper['title']) and not paper.get('abstract') and record.get('abstract'):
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
        if submitted:
            paper['links'][0]['submitted'] = submitted
        if revision:
            paper['links'][0]['revision'] = revision
        if record.get('abstract'):
            paper['abstract'] = record['abstract']
            paper['abstract_source'] = url
            paper['abstract_origin'] = 'metadata'
        if record.get('arxiv_categories'):
            paper['arxiv_categories'] = record['arxiv_categories']
        result.insert(0, paper)
        changes.append(f'NEW: {record["title"]} ({url})')
    return result, changes


MIRROR_CHECKS = 'mirror_checks.json'


def pending_mirror_link(paper):
    """Return the sole preferred ePrint report requiring a PDF check."""
    if (paper['kind'] not in {'paper', 'manuscript'} or OWNER not in author_names(paper['authors'])
            or 'quant-ph' in paper.get('arxiv_categories', [])
            or any(link['label'].startswith('Part ') for link in paper['links'])):
        return None
    link = preferred_link(paper)
    reports = [l for l in paper['links'] if urllib.parse.urlsplit(l['url']).hostname in {'eprint.iacr.org', 'ia.cr'}]
    if reports != [link] or not re.fullmatch(r'https://eprint\.iacr\.org/\d{4}/\d+', canonical_url(link['url'])):
        return None
    origin = paper.get('abstract_origin')
    if origin == 'metadata' or (not origin and not paper.get('abstract')):
        return link
    if origin not in {'pdf', 'pdf_verified_metadata', 'pdf_excerpt', 'pdf_layout_review'}:
        return None  # Preserve manually edited abstracts, including unmarked text.
    prior = paper.get('abstract_pdf', {})
    if not paper.get('abstract') or prior.get('status') not in {'verified', 'extracted', 'excerpt'}:
        return link
    if origin == 'pdf_excerpt' and (not paper.get('abstract_image') or
                                    not (ROOT / 'assets' / paper['abstract_image']).is_file()):
        return link
    previous = prior.get('preferred_revision', prior.get('revision'))
    revision = link.get('revision')
    if (prior.get('preferred_url', prior.get('url')) != pdf_url(link)
            or (revision and revision != previous)):
        return link
    return None


def import_mirror_abstract(paper, assets, today, fetch=None):
    """Use the same validation and local extraction for scheduled and individual checks."""
    data, info = fetch_mirror_paper(paper) if fetch is None else fetch_mirror_paper(paper, fetch=fetch)
    link = next(l for l in paper['links'] if urllib.parse.urlsplit(l['url']).hostname == 'eprint.iacr.org')
    actual_url = pdf_url(link)
    if data is None:
        # The Atom feed may supply a new revision timestamp for the same bytes.
        # Acknowledge that check while preserving the original PDF provenance.
        updated = copy.deepcopy(paper)
        prior = updated['abstract_pdf']
        if (prior.get('preferred_url', prior.get('url')) != actual_url or
                prior.get('preferred_revision', prior.get('revision')) != link.get('revision')):
            prior.update(preferred_url=actual_url, preferred_revision=link.get('revision'), checked=today.isoformat())
            if prior.get('url') == actual_url:
                prior['revision'] = link.get('revision')
        return updated, [f'{paper["id"]}: unchanged PDF hash, no download needed.']

    def selected_pdf(url):
        if url != actual_url:
            raise FileNotFoundError('No PDF for this source in the mirror import')
        return data

    extracted_assets = {}
    checked, messages = sync_pdf_abstracts(
        [paper], [], read_json('legacy_metadata_abstract_hashes.json'), fetch=selected_pdf,
        force=True, local_only=True, today=today,
        render_excerpt=extract_pdf_excerpt if shutil.which('pdftoppm') else None, assets=extracted_assets)
    # The public icon points to ePrint. Logs should identify the server that
    # actually supplied these bytes, including when extraction fails.
    messages = [message.replace(actual_url, info['url']) for message in messages]
    updated = checked[0]
    check = updated.get('abstract_pdf', {})
    if (check.get('retrieval') != 'local published PDF copy' or check.get('sha256') != info['sha256']
            or (updated == paper and not extracted_assets)):
        raise ValueError('\n'.join(messages + ['No reliable new PDF abstract to publish.']))
    check['retrieval'] = 'independent Open Cryptology mirror'
    check['mirror'] = info
    updated['abstract_source'] = info['url']
    assets.update(extracted_assets)
    if info.get('current') is None:
        match = 'printed date' if info['printed_date_checked'] else 'abstract prose'
        messages.append(f'{paper["id"]}: archived copy matched by byline and {match}. Latest version unconfirmed.')
    return updated, messages


def sync_mirrors(papers, checks, assets, today=None, fetch=None):
    """Check all pending reports serially and keep prior results if the mirror goes offline."""
    today = today or date.today()
    proposed, deferred, queue, messages = list(papers), {}, [], []
    for index, paper in enumerate(papers):
        link = pending_mirror_link(paper)
        if not link:
            continue
        pid = paper['id']
        record = checks.get(pid, {})
        if record.get('url') == link['url'] and record.get('revision') == link.get('revision'):
            deferred[pid] = record
        queue.append((index, link))

    for index, link in queue:
        paper = papers[index]
        pid = paper['id']
        previous = deferred.get(pid, {})
        previous_hash = previous.get('rejected_sha256')
        failure = {'url': link['url'], 'revision': link.get('revision')}
        if previous_hash:
            failure['rejected_sha256'] = previous_hash

        def checked_fetch(url, max_bytes):
            # Recheck metadata after a failed extraction, but don't download
            # an identical rejected file again. A manual check can override it.
            content = (fetch or mirror_fetch)(url, max_bytes)
            if url.endswith('.pdf'):
                failure['rejected_sha256'] = hashlib.sha256(content).hexdigest()
            elif previous_hash:
                meta = json.loads(content)
                pdf = meta.get('pdf') if isinstance(meta, dict) else None
                if isinstance(pdf, dict) and pdf.get('sha256') == previous_hash:
                    raise ValueError('Previously rejected PDF is unchanged')
            return content

        try:
            proposed[index], notes = import_mirror_abstract(paper, assets, today, checked_fetch)
        except (OSError, HTTPException, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
            missing = isinstance(exc, urllib.error.HTTPError) and exc.code in {404, 410}
            if isinstance(exc, (OSError, HTTPException)) and not missing:
                messages.append(f'WARNING: Open Cryptology unavailable at {pid}, stopping this run: {exc}')
                if os.environ.get('GITHUB_ACTIONS') == 'true':
                    messages.append('::warning::Open Cryptology unavailable. Remaining checks deferred.')
                break
            failure['status'] = 'missing' if missing else 'review'
            # Store only changes in failure state. Rechecking the same metadata
            # every run should not cause a daily commit for a date alone.
            if failure != {k: v for k, v in previous.items() if k != 'checked'}:
                deferred[pid] = failure
            messages.append(f'Deferred {pid}: {exc}')
        else:
            deferred.pop(pid, None)
            messages.extend(notes)
    return proposed, deferred, messages


def backfill_pdf_abstracts(papers, fetch=get, extract=extract_pdf_abstract):
    """Backward-compatible helper; normal synchronization now checks PDFs first."""
    return sync_pdf_abstracts(papers, [], {}, fetch=fetch, extract=extract,
                              pause=lambda: time.sleep(1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Write new metadata and rebuild the site')
    parser.add_argument('--since', type=int, default=DEFAULT_SINCE, help='Earliest year for new entries; existing entries can be enriched from any year')
    parser.add_argument('--source', choices=['both', 'arxiv', 'eprint'], default='both')
    parser.add_argument('--pdf-fallback', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--skip-pdf', action='store_true', help='Skip PDF-primary abstract synchronization (metadata only)')
    parser.add_argument('--refresh-pdfs', action='store_true', help='Recheck all eligible papers, ignoring cached PDF checks')
    parser.add_argument('--pdf-dir', type=Path, help='Import local published PDFs only, without any network requests (filenames: eprint-YYYY-NNN.pdf or arxiv-YYMM.NNNNN.pdf)')
    parser.add_argument('--mirror-paper', help='Check a single publication ID against the independent Open Cryptology mirror; no direct ePrint requests')
    parser.add_argument('--sync-mirrors', action='store_true', help='Check all pending reports using Open Cryptology only')
    args = parser.parse_args()
    mirror_only = args.sync_mirrors or args.mirror_paper is not None
    if mirror_only and (args.pdf_dir or args.skip_pdf or args.refresh_pdfs or args.source != 'both'
                        or (args.sync_mirrors and args.mirror_paper is not None)):
        parser.error('Use --sync-mirrors or --mirror-paper as a standalone operation')
    if mirror_only and not shutil.which('pdftotext'):
        parser.error('Mirror import requires Poppler (pdftotext)')
    if args.pdf_dir and not args.pdf_dir.is_dir():
        parser.error('--pdf-dir must be a directory')
    if args.pdf_dir and args.skip_pdf:
        parser.error('--pdf-dir cannot be combined with --skip-pdf')
    papers = read_json('publications.json')
    records, succeeded = [], 0
    for name, discover in [('arxiv', discover_arxiv), ('eprint', lambda: discover_eprint(papers))]:
        if args.pdf_dir or mirror_only or args.source not in ('both', name):
            continue
        try:
            items = discover()
            records.extend(items)
            succeeded += 1
            print(f'{name}: {len(items)} matching records retrieved')
        except (OSError, ValueError, ET.ParseError, urllib.error.URLError) as exc:
            print(f'WARNING: {name}: {exc}', file=sys.stderr)
    proposed, changes = merge_preprints(papers, records, args.since)
    assets = {}
    if args.sync_mirrors:
        checks = read_json(MIRROR_CHECKS) if (ROOT / 'data' / MIRROR_CHECKS).exists() else {}
        proposed, deferred, changes = sync_mirrors(papers, checks, assets)
        imported = sum(1 for old, new in zip(papers, proposed)
                       if old != new and new.get('abstract_pdf', {}).get('mirror')
                       and (old.get('abstract_pdf', {}).get('sha256') != new['abstract_pdf'].get('sha256')
                            or new.get('abstract_image') in assets))
        pending = sum(1 for p in proposed if p.get('abstract_image') not in assets and pending_mirror_link(p))
        changes.append(f'Open Cryptology: {imported} imported, {pending} pending (including {len(deferred)} deferred).')
    elif args.mirror_paper is not None:
        match = [p for p in papers if p['id'] == args.mirror_paper]
        if len(match) != 1:
            parser.error('--mirror-paper must specify one exact existing publication ID')
        try:
            updated, changes = import_mirror_abstract(match[0], assets, date.today())
        except (OSError, HTTPException, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
            parser.exit(1, f'Mirror import stopped: {exc}\n')
        proposed = [updated if p['id'] == args.mirror_paper else p for p in papers]
    elif not args.skip_pdf:
        if shutil.which('pdftotext'):
            legacy = read_json('legacy_metadata_abstract_hashes.json')
            proposed, pdf_changes = sync_pdf_abstracts(
                proposed, records, legacy,
                fetch=local_pdf_fetcher(args.pdf_dir) if args.pdf_dir else fetch_arxiv_pdf,
                force=args.refresh_pdfs or bool(args.pdf_dir), pause=None if args.pdf_dir else lambda: time.sleep(3),
                render_excerpt=extract_pdf_excerpt if shutil.which('pdftoppm') else None,
                assets=assets, local_only=bool(args.pdf_dir))
            changes.extend(pdf_changes)
        else:
            print('WARNING: PDF-primary sync requires pdftotext (Poppler); metadata fallback only.', file=sys.stderr)
    if not succeeded and proposed == papers and not args.pdf_dir and not mirror_only:
        parser.exit(1, 'No publication source succeeded; no data changed.\n')
    print('\n'.join(changes) if changes else 'No changes found.')
    from collections import Counter
    origins = Counter(p.get('abstract_origin', 'manual') for p in proposed if p.get('abstract'))
    print('Abstract provenance: ' + ', '.join(f'{origin}: {count}' for origin, count in sorted(origins.items())))
    unverified = [p for p in proposed if p.get('abstract_origin') in {'metadata', 'pdf_layout_review'} or
                  p.get('abstract_pdf', {}).get('status') == 'math_review']
    if unverified:
        warning = f'{len(unverified)} abstracts still lack a reliable, correctly formatted PDF extract.'
        print(f'WARNING: {warning}')
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            print(f'::warning::{warning}')
    if args.apply and (proposed != papers or assets):
        for name, content in assets.items():
            filename = ROOT / 'assets' / name
            filename.parent.mkdir(parents=True, exist_ok=True)
            filename.write_bytes(content)
        save_and_build(proposed)
        print('Publication data updated and website rebuilt.')
    if args.apply and args.sync_mirrors and deferred != checks:
        write_json(MIRROR_CHECKS, deferred)
    if not args.apply:
        print('Preview only. Use --apply to save.')


if __name__ == '__main__':
    main()
