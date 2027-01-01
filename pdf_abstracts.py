"""Extract the actual paper abstract and re-use TeX only for matching text.

PDF extraction is deliberately bounded and never invents missing formulas.
All formatting comparisons are heuristic, not a proof of mathematical identity.
"""
from __future__ import annotations

from datetime import date
import copy
import difflib
import hashlib
import re
import subprocess
import math
import tempfile
from pathlib import Path
import xml.etree.ElementTree as ET
import unicodedata
from urllib.parse import urlsplit

from sitegen import ABSTRACT_MATH, pdf_url, preferred_link

EXTRACTOR_VERSION = 2

# The first clear abstract heading and following section bound the extract.
HEADING = re.compile(r'^\s*abstract\b(?:\s*[:.\u2014\u2013-])?\s*(.*)$', re.I)
END = re.compile(
    r'^\s*(?:(?:key\s*words?|index terms|ccs concepts|acm reference format)\b|'
    r'(?:1|I)\.?\s*(?:introduction|overview|preliminaries|background|motivation)\b|'
    r'introduction\s*[:.]?\s*$|table of contents\s*$|contents\s*$|'
    r'acknowledg(?:e)?ments?\s*[:.]?\s*$|copyright\b|permission to make digital\b)', re.I)


def abstract_from_pdf_text(text):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        heading = HEADING.match(line)
        if not heading:
            continue
        # Reject paper titles beginning with 'Abstract algebra ...'. A heading
        # can be on a separate line or followed by punctuation and the prose.
        if heading[1] and not re.match(r'^\s*abstract\s*[:.\u2014\u2013-]', line, re.I) and len(heading[1]) < 55:
            continue
        body = [heading[1]] if heading[1] else []
        for next_line in lines[i + 1:]:
            if END.match(next_line):
                while body and not body[-1].strip():
                    body.pop()
                # A page number at the end of a complete abstract often
                # precedes the table of contents or introduction.
                while body and (not body[-1].strip() or re.fullmatch(r'\s*(?:\d+|I)\.?\s*', body[-1])):
                    body.pop()
                # A detached page number or replacement/private-use glyph is
                # a strong signal the extraction order is unreliable.
                if any(re.fullmatch(r'\s*\d+\s*', s) for s in body):
                    return None
                raw = '\n'.join(body).strip()
                if any(unicodedata.category(c) == 'Co' or c == '\ufffd' for c in raw):
                    return None
                # Keep printed hyphens at wrapped lines rather than guessing
                # whether they were semantic. Join the wrapped fragments.
                raw = re.sub(r'(?<=\w)-[ \t]*\n[ \t]*(?=\w)', '\u00ad', raw)
                abstract = '\n\n'.join(' '.join(p.split()) for p in re.split(r'\n[ \t]*\n', raw) if p.strip())
                if not 60 <= len(abstract) <= 12000 or len(abstract.split()) < 12:
                    return None
                if abstract[-1:] not in '.!?)]”’':
                    return None
                return abstract
            body.append(next_line)
            if sum(map(len, body)) > 14000:
                break
    return None


def pdf_text(data, executable='pdftotext', options=(), last_page=4):
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
        raise ValueError('Incomplete or non-PDF response')
    result = subprocess.run([executable, '-f', '1', '-l', str(last_page), '-enc', 'UTF-8', *options, '-', '-'],
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            check=True, timeout=45)
    return result.stdout.decode('utf-8', 'replace')


def extract_pdf_abstract(data, executable='pdftotext'):
    # Use the ordinary reading order first, then try physical layout for
    # papers whose heading or section boundary is split differently.
    for options in ((), ('-layout',), ('-raw',)):
        if abstract := abstract_from_pdf_text(pdf_text(data, executable, options)):
            return abstract
    return None


def excerpt_rectangle(bbox):
    """Locate a complete abstract bounded by an explicit heading and end.

    Only render a single-page, coherent text region. Do not crop through an
    introduction, unrelated column, footnote, or page break that may cut the
    abstract short. Return page, rectangle (PDF points), and extracted prose.
    """
    # Some older TeX fonts yield C0 control bytes for footnote markers.
    # Replace them in the positioning data only. Render the PDF unchanged.
    bbox = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '\ufffd', bbox)
    pages = ET.fromstring(bbox).findall('.//{*}page')
    rows = []
    for pno, page in enumerate(pages, 1):
        for node in page.findall('.//{*}line'):
            text = ' '.join(w.text or '' for w in node.findall('{*}word')).strip()
            box = tuple(float(node.attrib[k]) for k in ('xMin','yMin','xMax','yMax'))
            # Exclude vertical archive stamps from the text region.
            if text and box[3] - box[1] < 65:
                rows.append((pno, text, box))
    for i, (page, text, start) in enumerate(rows):
        heading = HEADING.match(text)
        if not heading or (heading[1] and not re.match(r'^\s*abstract\s*[:.\u2014\u2013-]', text, re.I) and len(heading[1]) < 55):
            continue
        if page > 2:
            break
        body = []
        for next_page, line, box in rows[i+1:]:
            if END.match(line):
                break
            # Author notes on a title page often precede the introduction.
            # Require a separate block below a complete sentence, so a star
            # or a dagger inside a formula cannot end the excerpt by itself.
            if (body and next_page == page and re.match(r'^[∗*†‡\ufffd](?:\s|$)', line)
                    and box[1] - body[-1][1][3] > 12 and body[-1][0][-1:] in '.!?)]”’'):
                break
            # A page number after complete prose may be omitted from the crop.
            if re.fullmatch(r'\d+', line) and body and (box[1] - body[-1][1][3] > 22):
                continue
            if next_page != page:
                body = []
                break
            body.append((line, box))
        else:
            continue  # No explicit ending boundary.
        if not body:
            continue
        prose = ' '.join(([heading[1]] if heading[1] else []) + [line for line, _ in body])
        if len(prose) < 100 or len(prose) > 12000 or prose[-1:] not in '.!?)]”’':
            continue
        boxes = [start] + [b for _, b in body]
        # Refuse widely separated text blocks and reading-order jumps
        # (e.g. a two-column abstract with unrelated text in between).
        if any(b[1] < a[1] - 15 or b[1] - a[3] > 40 for a,b in zip(boxes,boxes[1:])):
            continue
        rect = (min(b[0] for b in boxes)-3, min(b[1] for b in boxes)-3,
                max(b[2] for b in boxes)+3, max(b[3] for b in boxes)+3)
        # Reject if an unrelated line lies inside the crop.
        included = set(boxes)
        if any(p == page and box not in included and
               box[0] < rect[2] and box[2] > rect[0] and
               box[1] < rect[3] and box[3] > rect[1] for p, _, box in rows):
            continue
        return page, rect, prose
    return None


def extract_pdf_excerpt(data, executable='pdftotext', renderer='pdftoppm'):
    """Render the actual typeset abstract where a safe crop is available."""
    region = excerpt_rectangle(pdf_text(data, executable, ('-bbox-layout',)))
    if not region:
        return None
    page, (x0, y0, x1, y1), prose = region
    dpi = 180
    scale = dpi / 72
    x, y = math.floor(x0*scale), math.floor(y0*scale)
    w, h = math.ceil(x1*scale)-x, math.ceil(y1*scale)-y
    if min(x, y) < 0 or not (100 <= w <= 2500 and 50 <= h <= 2500):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / 'paper.pdf'
        prefix = Path(tmp) / 'abstract'
        pdf.write_bytes(data)
        subprocess.run([renderer, '-f', str(page), '-l', str(page), '-r', str(dpi),
                        '-x', str(x), '-y', str(y), '-W', str(w), '-H', str(h),
                        '-png', '-singlefile', str(pdf), str(prefix)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=45)
        return prose, prefix.with_suffix('.png').read_bytes()


# Normalize typographic variants, never ignore a changed number or operator.
# Preserve superscript/subscript intent where PDF text actually contains it.
_SUP = dict(zip('⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ', '0123456789+-=()ni'))
_SUB = dict(zip('₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ', '0123456789+-=()aehijklmnoprstuvx'))
_PUNCT = {'’': "'", '‘': "'", '“': '"', '”': '"', '−': '-', '–': '-', '—': '-', '\u00ad': '', '\u200b': ''}
_MACROS = {
    'Omega':'Ω', 'omega':'ω', 'alpha':'α', 'beta':'β', 'gamma':'γ', 'delta':'δ', 'epsilon':'ε',
    'varepsilon':'ϵ', 'lambda':'λ', 'mu':'μ', 'sigma':'σ', 'ell':'ℓ', 'pi':'π', 'theta':'θ',
    'rho':'ρ', 'phi':'φ', 'varphi':'ϕ', 'tau':'τ', 'kappa':'κ', 'eta':'η', 'infty':'∞',
    'cdot':'·', 'times':'×', 'oplus':'⊕', 'otimes':'⊗', 'sum':'∑', 'prod':'∏',
    'in':'∈', 'notin':'∉', 'subset':'⊂', 'subseteq':'⊆', 'supset':'⊃', 'supseteq':'⊇',
    'neq':'≠', 'ne':'≠', 'le':'≤', 'leq':'≤', 'ge':'≥', 'geq':'≥', 'approx':'≈',
    'simeq':'≃', 'propto':'∝', 'rightarrow':'→', 'to':'→', 'leftarrow':'←', 'mapsto':'↦',
    'langle':'⟨', 'rangle':'⟩', 'lvert':'|', 'rvert':'|', 'vert':'|', 'dagger':'†',
    'bot':'⊥', 'perp':'⊥', 'forall':'∀', 'exists':'∃', 'pm':'±', 'sqrt':'√',
    'dots':'…', 'ldots':'…', 'cdots':'⋯', 'log':'log', 'ln':'ln', 'exp':'exp',
    'sin':'sin', 'cos':'cos', 'min':'min', 'max':'max', 'poly':'poly',
}
_STYLE = {'mathsf','mathbb','mathbf','mathcal','mathrm','mathit','text','textsf','textbf','textit','textrm',
          'operatorname','boldsymbol','emph','left','right','displaystyle','textstyle','big','Big','bigg','Bigg',
          'quad','qquad','enspace','!'}


def visible(text):
    """Canonical visible characters, and their original character positions."""
    output, offsets = [], []
    style = None
    for i, ch in enumerate(text):
        if ch in _SUP or ch in _SUB:
            kind = '^' if ch in _SUP else '_'
            part = (kind if kind != style else '') + (_SUP if kind == '^' else _SUB)[ch]
            style = kind
        else:
            style = None
            part = _PUNCT.get(ch, unicodedata.normalize('NFKC', ch))
        for c in part:
            if not c.isspace():
                output.append(c)
                offsets.append(i)
    return ''.join(output), offsets


def latex_visible(raw):
    if raw.startswith(('$$', r'\(', r'\[')):
        raw = raw[2:-2]
    elif raw.startswith('$'):
        raw = raw[1:-1]
    # Fractions are comparable if the PDF contains slash-form text. Unknown
    # or layout-dependent math remains unmatched rather than being guessed.
    raw = re.sub(r'\\(?:dfrac|tfrac|frac)\s*\{([^{}]+)\}\s*\{([^{}]+)\}', r'\1/\2', raw)
    raw = raw.replace(r'\{', '\ue001').replace(r'\}', '\ue002')
    raw = re.sub(r'\\([A-Za-z]+)', lambda m: '' if m[1] in _STYLE else _MACROS.get(m[1], m[0]), raw)
    raw = re.sub(r'\\[,;:! ]', '', raw)
    raw = raw.replace('{', '').replace('}', '').replace('\ue001', '{').replace('\ue002', '}')
    return visible(raw)[0]


def prose_visible(raw):
    raw = re.sub(r'\\(?:emph|textit|textbf|texttt|textsf|textsc)\{([^{}]*)\}', r'\1', raw)
    raw = re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)', r'\1', raw)
    raw = re.sub(r'\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`', lambda m: next(g for g in m.groups() if g is not None), raw)
    raw = raw.replace('``', '"').replace("''", '"').replace('---', '—').replace('--', '–')
    return visible(raw)[0]


def tex_projection(text):
    parts, formulas = [], []
    pos, length = 0, 0
    for m in ABSTRACT_MATH.finditer(text):
        prose = prose_visible(text[pos:m.start()])
        parts.append(prose)
        length += len(prose)
        formula = latex_visible(m[0])
        if formula:
            formulas.append((length, length + len(formula), m[0]))
        parts.append(formula)
        length += len(formula)
        pos = m.end()
    parts.append(prose_visible(text[pos:]))
    return ''.join(parts), formulas


def prefer_pdf_text(pdf_text, metadata):
    """Use the PDF's wording. Reuse matching TeX, never unmatched TeX.

    Return (text, origin, all_formula_spans_matched). A normalized visible-text
    equality match allows the richer original TeX to be retained. When wording
    differs, matching formula spans can still be restored in the PDF prose.
    """
    if not metadata:
        return pdf_text.replace('\u00ad', '-'), 'pdf', True
    actual, offsets = visible(pdf_text)
    expected, formulas = tex_projection(metadata)
    # A discretionary wrap hyphen can be either retained or removed only
    # when the entire PDF text then matches the metadata.
    if actual == expected or visible(pdf_text.replace('\u00ad', '-'))[0] == expected:
        return metadata, 'pdf_verified_metadata', True
    if not formulas:
        return pdf_text.replace('\u00ad', '-'), 'pdf', True
    replacements = []
    blocks = difflib.SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks()
    for start, end, latex in formulas:
        block = next((b for b in blocks if b.a <= start and end <= b.a + b.size and b.size >= (end - start) + 8), None)
        if not block:
            continue
        lo = block.b + start - block.a
        hi = block.b + end - block.a
        # Don't replace a piece of a normalized multi-character glyph.
        if (lo > 0 and offsets[lo] == offsets[lo-1]) or (hi < len(offsets) and offsets[hi] == offsets[hi-1]):
            continue
        replacements.append((offsets[lo], offsets[hi - 1] + 1, latex))
    result = pdf_text
    for start, end, latex in sorted(replacements, reverse=True):
        result = result[:start] + latex + result[end:]
    return result.replace('\u00ad', '-'), 'pdf', len(replacements) == len(formulas)


def layout_only_match(pdf_text, metadata):
    """A narrow fallback for PDF text that drops superscript/subscript markers.

    Require otherwise identical complete text (including operators and digits).
    This does NOT verify the missing positional layout; it is flagged for review.
    """
    expected, formulas = tex_projection(metadata)
    if not formulas:
        return False
    flattened, pos = [], 0
    for start, end, _ in formulas:
        flattened.append(expected[pos:start])
        flattened.append(expected[start:end].replace('^', '').replace('_', ''))
        pos = end
    flattened.append(expected[pos:])
    actual = visible(pdf_text)[0]
    relaxed = ''.join(flattened)
    return relaxed != expected and relaxed == actual


def needs_pdf_check(paper, url, revision, today, force=False):
    check = paper.get('abstract_pdf', {})
    if force or check.get('version') != EXTRACTOR_VERSION or check.get('preferred_url', check.get('url')) != url or check.get('preferred_revision', check.get('revision')) != revision:
        return True
    try:
        elapsed = (today - date.fromisoformat(check['checked'])).days
    except (KeyError, ValueError, TypeError):
        return True
    return elapsed >= (30 if check.get('status') in {'verified', 'extracted', 'excerpt'} and check.get('url') == url else 7)


def pdf_candidates(paper):
    """Preferred PDF first, then only already-associated alternate PDFs."""
    first = preferred_link(paper)
    seen = set()
    for link in [first, *paper['links']]:
        url = pdf_url(link)
        if url and urlsplit(url).hostname in {'arxiv.org', 'eprint.iacr.org'} and url not in seen:
            seen.add(url)
            yield link, url


def local_pdf_filename(url):
    host = urlsplit(url).hostname
    path = urlsplit(url).path.removesuffix('.pdf').strip('/')
    if host == 'arxiv.org':
        return 'arxiv-' + path.removeprefix('pdf/').replace('/', '-') + '.pdf'
    if host == 'eprint.iacr.org':
        return 'eprint-' + path.replace('/', '-') + '.pdf'
    raise ValueError('Unsupported archive URL')


def local_pdf_fetcher(directory):
    """An explicitly supplied folder of published, archive-identified PDFs."""
    directory = Path(directory)
    def fetch(url):
        path = directory / local_pdf_filename(url)
        if not path.is_file():
            raise FileNotFoundError(f'No local copy: {path.name}')
        if path.stat().st_size > 64_000_000:
            raise ValueError('Local PDF exceeds 64 MB')
        return path.read_bytes()
    return fetch


def sync_pdf_abstracts(papers, records, legacy_hashes, fetch, extract=extract_pdf_abstract,
                       today=None, force=False, pause=None, render_excerpt=None,
                       assets=None, local_only=False):
    """Try actual PDFs, preserving the single canonical public PDF icon.

    A rejected preferred PDF does not prevent trying a known cross-post.
    Record each attempt; never mark metadata fallback as PDF derived. A
    cropped visual excerpt is preferable to mangling mathematical notation.
    In local-only mode, absent local files do not change previous checks.
    """
    today = today or date.today()
    result = copy.deepcopy(papers)
    records_by_url = {r['url']: r for r in records if r.get('abstract')}
    messages = []
    for paper in result:
        if paper['kind'] == 'thesis' or any(l['label'].startswith('Part ') for l in paper['links']):
            continue
        existing = paper.get('abstract', '')
        origin = paper.get('abstract_origin')
        if existing and origin not in {'metadata', 'pdf', 'pdf_verified_metadata', 'pdf_layout_review', 'pdf_excerpt'}:
            if origin or hashlib.sha256(existing.encode('utf-8')).hexdigest() != legacy_hashes.get(paper['id']):
                continue
            paper['abstract_origin'] = 'metadata'
        candidates = list(pdf_candidates(paper))
        if not candidates:
            continue
        first, preferred_url = candidates[0]
        preferred_revision = first.get('revision')
        if not needs_pdf_check(paper, preferred_url, preferred_revision, today, force):
            prior = paper.get('abstract_pdf', {})
            if not any(url == prior.get('url') and link.get('revision') != prior.get('revision') for link,url in candidates):
                continue
        # An Atom timestamp can change while the preferred PDF is awaiting
        # verification. A different archive cannot establish its new revision.
        prior = paper.get('abstract_pdf', {})
        preserve_preferred = (existing and origin in {'pdf_excerpt', 'pdf_verified_metadata', 'pdf'}
                              and prior.get('url') == preferred_url
                              and prior.get('status') in {'verified', 'extracted', 'excerpt'})
        attempts = []
        updated = False
        for link, url in candidates:
            if preserve_preferred and url != preferred_url:
                continue
            if not local_only and urlsplit(url).hostname != 'arxiv.org':
                continue
            record = records_by_url.get(link['url'])
            candidate = record['abstract'] if record else existing
            formatting_source = link['url'] if record else paper.get('abstract_format_source') or (
                paper.get('abstract_source') if origin == 'metadata' else None)
            check = {'url': url, 'checked': today.isoformat(), 'revision': link.get('revision'),
                     'preferred_url': preferred_url, 'preferred_revision': preferred_revision,
                     'version': EXTRACTOR_VERSION}
            try:
                if pause:
                    pause()
                data = fetch(url)
                check['sha256'] = hashlib.sha256(data).hexdigest()
                if local_only:
                    # A vertical arXiv stamp can split a title and subtitle
                    # in reading order. Require the full title in either view.
                    normalized = lambda value: ''.join(c.casefold() for c in unicodedata.normalize('NFKC', value) if c.isalnum())
                    title = normalized(paper['title'])
                    if not title or not any(title in normalized(pdf_text(data, options=options, last_page=1)[:2500])
                                            for options in ((), ('-layout',))):
                        raise ValueError('Local PDF title does not match this publication')
                extracted = extract(data)
                text, new_origin, math_matched = prefer_pdf_text(extracted, candidate) if extracted else (None, None, False)
                # Render the exact printed excerpt when PDF text extraction
                # fails or the positional math cannot be trusted.
                excerpt = None
                if render_excerpt and (local_only or not extracted or not math_matched or new_origin == 'pdf' or paper.get('abstract_image')):
                    try:
                        excerpt = render_excerpt(data)
                    except (OSError, ValueError, subprocess.SubprocessError, ET.ParseError) as exc:
                        messages.append(f'REVIEW PDF EXCERPT: {paper["title"]}: {exc}')
                if excerpt and assets is not None:
                    prose, png = excerpt
                    filename = f'abstracts/{paper["id"]}-{check["sha256"][:12]}.png'
                    # Keep search and alternative text within the same bounds
                    # as the printed region (exclude affiliations and grants).
                    text = candidate if new_origin == 'pdf_verified_metadata' else prose
                    new_origin = 'pdf_excerpt'
                    check['status'] = 'excerpt'
                elif not extracted:
                    check['status'] = 'unreliable'
                    check['reason'] = 'Could not isolate the abstract'
                    attempts.append(check)
                    messages.append(f'REVIEW PDF: {paper["title"]}: {url}: {check["reason"]}')
                    continue
                elif not math_matched:
                    check['status'] = 'math_review'
                    check['reason'] = 'Could not preserve the PDF formula layout'
                    attempts.append(check)
                    messages.append(f'REVIEW PDF MATH: {paper["title"]}: {url}: {check["reason"]}')
                    continue
                else:
                    check['status'] = 'verified' if new_origin == 'pdf_verified_metadata' else ('extracted' if math_matched else 'math_review')
                if check['status'] == 'excerpt':
                    assets[filename] = png
                    paper['abstract_image'] = filename
                else:
                    paper.pop('abstract_image', None)
                paper['abstract'] = text
                paper['abstract_origin'] = new_origin
                paper['abstract_source'] = url
                paper.pop('abstract_format_source', None)
                if formatting_source and (new_origin in {'pdf_verified_metadata', 'pdf_layout_review'} or (extracted and text != extracted.replace('\u00ad','-') and new_origin != 'pdf_excerpt')):
                    paper['abstract_format_source'] = formatting_source
                if local_only:
                    check['retrieval'] = 'local published PDF copy'
                if attempts:
                    check['attempts'] = attempts
                paper['abstract_pdf'] = check
                updated = True
                messages.append(f'PDF ABSTRACT ({check["status"]}): {paper["title"]}: {url}')
                break
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                check['status'] = 'unavailable'
                check['reason'] = str(exc)
                attempts.append(check)
                messages.append(f'WARNING PDF: {paper["title"]}: {url}: {exc}')
        if not updated and attempts and not local_only:
            # Keep previously sourced PDF provenance rather than replacing it
            # with an unsuccessful check for a different PDF.
            prior = paper.get('abstract_pdf', {})
            if origin in {'pdf', 'pdf_layout_review'} and prior.get('status') == 'math_review':
                record = records_by_url.get(first['url'])
                if record:
                    paper['abstract'] = record['abstract']
                    paper['abstract_source'] = first['url']
                    paper['abstract_origin'] = 'metadata'
                    paper.pop('abstract_format_source', None)
                    paper.pop('abstract_image', None)
                    origin = 'metadata'
            if origin in {'pdf_excerpt', 'pdf_verified_metadata', 'pdf', 'pdf_layout_review'} and prior:
                paper['abstract_pdf']['last_failed_attempts'] = attempts
                paper['abstract_pdf']['checked'] = today.isoformat()
                paper['abstract_pdf']['version'] = EXTRACTOR_VERSION
            else:
                paper['abstract_pdf'] = dict(attempts[0], attempts=attempts)
    return result, messages
