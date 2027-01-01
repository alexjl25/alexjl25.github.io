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
import unicodedata
from urllib.parse import urlsplit

from sitegen import ABSTRACT_MATH, pdf_url, preferred_link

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
        if heading[1] and not re.match(r'^\s*abstract\s*[:.\u2014\u2013-]', line, re.I):
            continue
        body = [heading[1]] if heading[1] else []
        for next_line in lines[i + 1:]:
            if END.match(next_line):
                while body and not body[-1].strip():
                    body.pop()
                if body and re.fullmatch(r'\s*(?:1|I)\.?\s*', body[-1]):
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


def extract_pdf_abstract(data, executable='pdftotext'):
    if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-4096:]:
        raise ValueError('Incomplete or non-PDF response')
    result = subprocess.run([executable, '-f', '1', '-l', '4', '-enc', 'UTF-8', '-', '-'],
                            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            check=True, timeout=45)
    return abstract_from_pdf_text(result.stdout.decode('utf-8', 'replace'))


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
    if force or check.get('url') != url or check.get('revision') != revision:
        return True
    try:
        elapsed = (today - date.fromisoformat(check['checked'])).days
    except (KeyError, ValueError, TypeError):
        return True
    return elapsed >= (30 if check.get('status') in {'verified', 'extracted'} else 7)


def sync_pdf_abstracts(papers, records, legacy_hashes, fetch, extract=extract_pdf_abstract,
                       today=None, force=False, pause=None):
    """Check every eligible preferred paper PDF, including legacy abstracts.

    Results carry source, date, status, and hash. Preserve explicitly manual
    abstracts and unrecognized untagged text. Only a verified extract changes
    the displayed abstract. Failures are logged separately from PDF success.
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
        if existing and origin not in {'metadata', 'pdf', 'pdf_verified_metadata', 'pdf_layout_review'}:
            if origin or hashlib.sha256(existing.encode('utf-8')).hexdigest() != legacy_hashes.get(paper['id']):
                continue # User-authored/migrated text without automatic provenance.
            paper['abstract_origin'] = 'metadata'
        link = preferred_link(paper)
        url = pdf_url(link)
        if not url or urlsplit(url).hostname not in {'arxiv.org', 'eprint.iacr.org'}:
            continue
        revision = link.get('revision')
        if not needs_pdf_check(paper, url, revision, today, force):
            continue
        record = records_by_url.get(link['url'])
        candidate = record['abstract'] if record else existing
        formatting_source = link['url'] if record else paper.get('abstract_format_source') or paper.get('abstract_source')
        check = {'url': url, 'checked': today.isoformat(), 'revision': revision}
        try:
            if pause:
                pause()
            data = fetch(url)
            check['sha256'] = hashlib.sha256(data).hexdigest()
            extracted = extract(data)
            if not extracted:
                check['status'] = 'unreliable'
                messages.append(f'REVIEW PDF: could not isolate a reliable abstract for {paper["title"]}; retaining fallback.')
            else:
                text, new_origin, math_matched = prefer_pdf_text(extracted, candidate)
                # Reuse metadata math only if all characters match except
                # PDF-lost sub/superscript layout; flag this for review.
                # Otherwise publish the PDF's extracted text, retaining any
                # formula spans that were actually matched. Never substitute
                # unverified TeX into changed PDF wording.
                if not math_matched and layout_only_match(extracted, candidate):
                    text = candidate
                    new_origin = 'pdf_layout_review'
                    check['status'] = 'math_review'
                    messages.append(f'REVIEW PDF MATH: {paper["title"]}; PDF text agrees apart from sub/superscripts; formula layout needs review.')
                else:
                    check['status'] = 'verified' if new_origin == 'pdf_verified_metadata' else ('extracted' if math_matched else 'math_review')
                    messages.append(f'PDF ABSTRACT ({check["status"]}): {paper["title"]}')
                paper['abstract'] = text
                paper['abstract_origin'] = new_origin
                paper['abstract_source'] = url
                paper.pop('abstract_format_source', None)
                if formatting_source and (new_origin in {'pdf_verified_metadata', 'pdf_layout_review'} or text != extracted.replace('\u00ad', '-')):
                    paper['abstract_format_source'] = formatting_source
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            check['status'] = 'unavailable'
            messages.append(f'WARNING PDF: {paper["title"]}: {exc}')
        paper['abstract_pdf'] = check
    return result, messages
