import unittest

import preprints
import pdf_abstracts
import qip
import sitegen


class PublicationSyncTests(unittest.TestCase):
    def setUp(self):
        self.paper = {'id': 'test', 'title': 'A quantum result',
                      'authors': ['Ben Example', 'Alex Lombardi'], 'year': 2026,
                      'kind': 'paper', 'venues': [],
                      'links': [{'label': 'ePrint', 'url': 'https://eprint.iacr.org/2026/123'}]}
        self.record = {'title': self.paper['title'], 'authors': self.paper['authors'],
                       'year': 2026, 'url': 'https://arxiv.org/abs/2606.12345v2',
                       'abstract': 'A & B < C', 'arxiv_categories': ['quant-ph', 'cs.CR']}

    def test_arxiv_feed(self):
        result, total, count = preprints.parse_arxiv('''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/">
          <o:totalResults>2</o:totalResults>
          <entry><id>http://arxiv.org/abs/2606.12345v2</id><title>A quantum result</title>
          <author><name>Alex J. Lombardi</name></author><published>2026-06-01T00:00:00Z</published>
          <summary>Something &amp; something.</summary><category term="quant-ph"/></entry>
          <entry><id>http://arxiv.org/abs/2606.12346</id><title>Other paper</title>
          <author><name>Andrea Lombardi</name></author><category term="quant-ph"/></entry></feed>''')
        self.assertEqual((total, count, len(result)), (2, 2, 1))
        self.assertEqual(result[0]['url'], 'https://arxiv.org/abs/2606.12345')
        self.assertEqual(result[0]['submitted'], '2026-06-01')
        self.assertEqual(result[0]['authors'], ['Alex Lombardi'])
        self.assertEqual(result[0]['abstract'], 'Something & something.')

    def test_eprint(self):
        urls = preprints.parse_eprint_search('<p>1 result sorted by date</p><a class="paperlink" href="/2026/123">Paper</a>')
        self.assertEqual(urls, ['https://eprint.iacr.org/2026/123'])
        with self.assertRaises(ValueError):
            preprints.parse_eprint_search('<h1>Access denied</h1>')
        r = preprints.parse_eprint_paper('''<meta name="citation_title" content="A &amp; B">
            <meta name="citation_author" content="Lombardi, Alex"><h5>Abstract</h5>
            <p>Text <em>emphasized</em> and $x$.</p><p>Other text</p><dl>
            <dt>History</dt><dd>2026-11-03: revised</dd><dd>2026-01-12: received</dd>
            <dt>Other date</dt><dd>2026-01-01: received</dd></dl>''', urls[0])
        self.assertEqual(r['authors'], ['Alex Lombardi'])
        self.assertEqual(r['abstract'], 'Text *emphasized* and $x$.')
        self.assertEqual(r['submitted'], '2026-01-12')

    def test_merge_and_render(self):
        result, changes = preprints.merge_preprints([self.paper], [self.record])
        p = result[0]
        self.assertEqual(len(result), 1)
        self.assertEqual(len(p['links']), 2)
        self.assertEqual(p['abstract'], self.record['abstract'])
        self.assertTrue(changes)
        self.assertEqual(preprints.merge_preprints(result, [self.record]), (result, []))
        html = sitegen.render_paper(p, {}, 'Alex Lombardi')
        self.assertEqual(html.count('class="paper-link '), 1)
        self.assertIn('https://arxiv.org/pdf/2606.12345', html)
        self.assertNotIn('https://eprint.iacr.org/2026/123.pdf', html)
        self.assertIn('<summary>Abstract (archive metadata)</summary>', html)
        self.assertIn('A &amp; B &lt; C', html)
        p['arxiv_categories'] = ['cs.CR']
        self.assertIn('https://eprint.iacr.org/2026/123.pdf', sitegen.render_paper(p, {}, 'Alex Lombardi'))

    def test_reverse_chronology_with_conference_year_priority(self):
        import copy
        records = []
        for id, year, date, url in [('old', 2026, '2026-10-02', 'https://arxiv.org/abs/2610.01000'),
                                    ('new', 2026, '2026-12-02', 'https://eprint.iacr.org/2026/3400'),
                                    ('middle', 2026, '2026-11-02', 'https://arxiv.org/abs/2611.01000'),
                                    ('conference', 2027, '2026-06-01', 'https://arxiv.org/abs/2606.01000')]:
            paper = copy.deepcopy(self.paper)
            paper.update(id=id, title=id, year=year, links=[{'label': 'Paper', 'url': url, 'submitted': date}])
            records.append(paper)
        html = sitegen.render_pubs(records, {}, 'Alex Lombardi')
        self.assertEqual(sorted(records, key=sitegen.publication_order_key, reverse=True)[0]['id'], 'conference')
        self.assertLess(html.index('id="conference"'), html.index('id="new"'))
        self.assertLess(html.index('id="new"'), html.index('id="middle"'))
        self.assertLess(html.index('id="middle"'), html.index('id="old"'))
        # Cross-posting later does not move the original paper forward.
        records[0]['links'].append({'url': 'https://eprint.iacr.org/2026/3500', 'submitted': '2026-12-31', 'label': 'ePrint'})
        self.assertEqual(sitegen.preprint_order_key(records[0]), (2026, 10, 2, 0))
        # A missing exact date is filled even when the abstract already exists.
        r = {**self.record, 'url': self.paper['links'][0]['url'], 'submitted': '2026-01-20'}
        current = {**self.paper, 'abstract': 'Manually curated'}
        result, messages = preprints.merge_preprints([current], [r])
        self.assertEqual(result[0]['links'][0]['submitted'], '2026-01-20')
        self.assertEqual(result[0]['abstract'], 'Manually curated')
        self.assertEqual(preprints.merge_preprints(result, [r]), (result, []))

    def test_pdf_icon_and_collaborator_link(self):
        html = sitegen.render_paper(self.paper, {'Ben Example': 'https://example.org/'}, 'Alex Lombardi')
        self.assertIn('<span class="pdf-icon" aria-hidden="true"><span>PDF</span></span>', html)
        self.assertIn('<a href="https://example.org/">Ben Example</a>', html)
        self.assertEqual(html.count('class="paper-link '), 1)
        self.assertIn('aria-label="PDF', html)

    def test_math_and_prose_formatting(self):
        text = r'**A strong $x_i^2$ result** and \emph{emphasis}. \(\alpha\) and \[\frac{1}{2}\] and $$\sum_{i=1}^n i$$.' + '\n\n' + '<script>bad()</script> [Safe](https://example.org/)'
        html = sitegen.render_abstract(text)
        self.assertIn('<strong>A strong <span', html)
        self.assertIn('data-tex="x_i^2"', html)
        self.assertIn('<em>emphasis</em>', html)
        self.assertEqual(html.count('data-display="true"'), 2)
        self.assertEqual(html.count('data-display="false"'), 2)
        self.assertEqual(html.count('<p>'), 2)
        self.assertIn('&lt;script&gt;bad()&lt;/script&gt;', html)
        self.assertNotIn('<script>', html)
        self.assertIn('<a href="https://example.org/">Safe</a>', html)
        self.assertNotIn('href="javascript:', sitegen.render_abstract('[bad](javascript:alert(1))'))
        # A formula inside a URL must not be substituted into an HTML attribute.
        self.assertNotIn('href=', sitegen.render_abstract('[bad](https://example.org/$x$)'))

    def test_pdf_abstract_fallback(self):
        prose = 'This paper presents a new method for proving a classical result and gives several applications to theoretical computer science.'
        pdf_text = 'Paper title\nAuthors\nAbstract. ' + prose + '\n\n1 Introduction\nDo not include this.'
        self.assertEqual(preprints.abstract_from_pdf_text(pdf_text), prose)
        self.assertIsNone(preprints.abstract_from_pdf_text('Abstract\n' + prose))
        self.assertIsNone(preprints.abstract_from_pdf_text('Abstract\n' + prose.replace('classical', '\ufffd') + '\n1 Introduction'))
        from unittest.mock import patch
        with patch('preprints.time.sleep'):
            arxiv_paper = {**self.paper, 'links': [{'label': 'arXiv', 'url': 'https://arxiv.org/abs/2606.12345'}]}
            result, messages = preprints.backfill_pdf_abstracts([arxiv_paper], fetch=lambda url: url.encode(), extract=lambda data: prose)
        self.assertEqual(result[0]['abstract'], prose)
        self.assertEqual(result[0]['abstract_source'], 'https://arxiv.org/pdf/2606.12345')
        self.assertEqual(result[0]['abstract_origin'], 'pdf')
        self.assertIn('PDF ABSTRACT', messages[0])
        upgraded, _ = preprints.merge_preprints(result, [self.record])
        self.assertEqual(upgraded[0]['abstract'], prose)
        self.assertEqual(upgraded[0]['abstract_origin'], 'pdf')

    def test_pdf_primary_backfills_existing_metadata(self):
        import datetime
        import hashlib
        old = 'This paper presents a preliminary statement of a theoretical result that we intend to improve in the final paper.'
        actual = 'This paper presents the final statement of a theoretical result and gives a complete proof of the theorem.'
        current = {**self.paper, 'abstract': old, 'links': [{'label':'arXiv', 'url':'https://arxiv.org/abs/2606.12345'}]}
        hashes = {current['id']: hashlib.sha256(old.encode('utf-8')).hexdigest()}
        calls = []
        def fetch(url):
            calls.append(url)
            return b'test PDF'
        date = datetime.date(2026, 12, 31)
        result, messages = pdf_abstracts.sync_pdf_abstracts([current], [], hashes, fetch,
                    extract=lambda _: actual, today=date)
        self.assertEqual(result[0]['abstract'], actual)
        self.assertEqual(result[0]['abstract_origin'], 'pdf')
        self.assertEqual(result[0]['abstract_source'], 'https://arxiv.org/pdf/2606.12345')
        self.assertEqual(result[0]['abstract_pdf']['status'], 'extracted')
        self.assertEqual(len(calls), 1)
        self.assertTrue(messages)
        # Already checked, unchanged PDFs don't need downloading daily.
        result2, messages2 = pdf_abstracts.sync_pdf_abstracts(result, [], hashes, fetch,
                    extract=lambda _: actual, today=date)
        self.assertEqual(result2, result)
        self.assertFalse(messages2)
        self.assertEqual(len(calls), 1)
        # Manual changes and unrecognized text remain untouched.
        manual = {**current, 'abstract': 'Manually edited by the author.'}
        out, _ = pdf_abstracts.sync_pdf_abstracts([manual], [], hashes, fetch, extract=lambda _: actual, today=date)
        self.assertEqual(out, [manual])
        self.assertEqual(len(calls), 1)
        # A revised PDF should be rechecked immediately.
        result[0]['links'][0]['revision'] = '2027-01-01'
        pdf_abstracts.sync_pdf_abstracts(result, [], hashes, fetch, extract=lambda _: actual, today=date)
        self.assertEqual(len(calls), 2)

    def test_pdf_primary_tex_alignment(self):
        latex = r'We prove a result for $\mathsf{NP}$ and $\ell \leq n$ in the standard model of computation.'
        pdf = 'We prove a result for NP and ℓ ≤ n in the standard model of computation.'
        self.assertEqual(pdf_abstracts.prefer_pdf_text(pdf, latex), (latex, 'pdf_verified_metadata', True))
        changed = pdf.replace('a result', 'a stronger result')
        restored, origin, matched = pdf_abstracts.prefer_pdf_text(changed, latex)
        self.assertEqual(restored, latex.replace('a result', 'a stronger result'))
        self.assertEqual(origin, 'pdf')
        self.assertTrue(matched)
        # The actual comparison operator changed: don't blindly reuse TeX.
        changed_math = pdf.replace('≤', '≥')
        restored, origin, matched = pdf_abstracts.prefer_pdf_text(changed_math, latex)
        self.assertFalse(matched)
        self.assertEqual(origin, 'pdf')
        self.assertIn('≥', restored)
        self.assertNotIn(r'\leq', restored)
        self.assertFalse(pdf_abstracts.layout_only_match(changed_math, latex))
        layout_lost = r'We prove a result for $x_i$ in a standard model of computation.'
        self.assertTrue(pdf_abstracts.layout_only_match('We prove a result for xi in a standard model of computation.', layout_lost))
        self.assertFalse(pdf_abstracts.layout_only_match('We prove a result for xj in a standard model of computation.', layout_lost))

    def test_pdf_primary_preferred_source_and_failed_extraction(self):
        import datetime
        current, _ = preprints.merge_preprints([self.paper], [self.record])
        self.assertEqual(current[0]['abstract_origin'], 'metadata')
        calls = []
        def fetch(url):
            calls.append(url)
            return b'PDF data'
        result, messages = pdf_abstracts.sync_pdf_abstracts(current, [self.record], {}, fetch,
                            extract=lambda _: None, today=datetime.date(2026, 12, 31))
        self.assertEqual(calls, ['https://arxiv.org/pdf/2606.12345'])
        self.assertEqual(result[0]['abstract'], current[0]['abstract'])
        self.assertEqual(result[0]['abstract_origin'], 'metadata')
        self.assertEqual(result[0]['abstract_pdf']['status'], 'unreliable')
        self.assertIn('REVIEW PDF', messages[0])

    def test_pdf_alternate_without_any_eprint_requests(self):
        import urllib.error
        current, _ = preprints.merge_preprints([self.paper], [self.record])
        paper = current[0]
        paper['arxiv_categories'] = ['cs.CR']
        actual = 'This PDF contains the actual published abstract, with a different wording from the landing page.'
        calls = []
        def fetch(url):
            calls.append(url)
            if 'eprint' in url:
                self.fail('Should never make an ePrint PDF request')
            return b'PDF'
        result, _ = pdf_abstracts.sync_pdf_abstracts(current, [], {}, fetch, extract=lambda _: actual)
        p = result[0]
        self.assertEqual(p['abstract'], actual)
        self.assertEqual(p['abstract_source'], 'https://arxiv.org/pdf/2606.12345')
        self.assertEqual(p['abstract_pdf']['preferred_url'], 'https://eprint.iacr.org/2026/123.pdf')
        self.assertEqual(calls, ['https://arxiv.org/pdf/2606.12345'])
        self.assertIn('href="https://eprint.iacr.org/2026/123.pdf"', sitegen.render_paper(p, {}, 'Alex Lombardi'))

    def test_pdf_excerpt_preserves_math(self):
        current, _ = preprints.merge_preprints([self.paper], [self.record])
        current[0]['abstract'] = r'The old abstract asserts $x^2$ in a result.'
        rendered = {}
        out, _ = pdf_abstracts.sync_pdf_abstracts(current, [], {}, lambda _: b'PDF',
                    extract=lambda _: 'The revised abstract asserts y2 in a result.',
                    render_excerpt=lambda _: ('Actual printed abstract.', b'PNG'), assets=rendered)
        p = out[0]
        self.assertEqual(p['abstract_origin'], 'pdf_excerpt')
        self.assertEqual(p['abstract_pdf']['status'], 'excerpt')
        self.assertEqual(rendered[p['abstract_image']], b'PNG')
        self.assertIn('class="abstract-excerpt"', sitegen.render_paper(p, {}, 'Alex Lombardi'))
        self.assertIn('<summary>Abstract</summary>', sitegen.render_paper(p, {}, 'Alex Lombardi'))
        # If no safe crop or exact formula match exists, keep metadata.
        out, _ = pdf_abstracts.sync_pdf_abstracts(current, [], {}, lambda _: b'PDF',
                    extract=lambda _: 'The revised abstract asserts y2 in a result.')
        self.assertEqual(out[0]['abstract_origin'], 'metadata')
        self.assertEqual(out[0]['abstract_pdf']['status'], 'math_review')

    def test_local_pdf_filename(self):
        self.assertEqual(pdf_abstracts.local_pdf_filename('https://eprint.iacr.org/2026/006.pdf'), 'eprint-2026-006.pdf')
        self.assertEqual(pdf_abstracts.local_pdf_filename('https://arxiv.org/pdf/2612.47498'), 'arxiv-2612.47498.pdf')

    def test_eprint_atom_only_one_request_and_no_pdf(self):
        feed = b'''<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><id>https://eprint.iacr.org/2026/123</id><title>A quantum result</title>
        <author><name>Ben Example</name></author><author><name>Alex Lombardi</name></author>
        <published>2026-12-30T00:00:00Z</published><updated>2026-12-31T00:00:00Z</updated>
        <summary>We prove a theorem with $x^2$.</summary></entry>
        <entry><id>https://eprint.iacr.org/2026/124</id><title>Other</title>
        <author><name>Other Author</name></author></entry></feed>'''
        calls = []
        def fetch(url):
            calls.append(url)
            return feed
        results = preprints.discover_eprint([self.paper], fetch)
        self.assertEqual(calls, ['https://eprint.iacr.org/rss/atom.xml'])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['abstract'], 'We prove a theorem with $x^2$.')
        self.assertEqual(results[0]['submitted'], '2026-12-30')
        # The scheduled PDF pass never touches any ePrint-only paper.
        result, _ = pdf_abstracts.sync_pdf_abstracts([self.paper], [], {},
            lambda url: self.fail('ePrint PDF request'))
        self.assertEqual(result, [self.paper])

    def test_single_mirror_requires_current_exact_hash_and_author(self):
        import hashlib, json
        pdf = b'%PDF-example'
        mirror_url = 'https://opencryptology.org/2026/123.pdf'
        meta_url = 'https://opencryptology.org/api/papers/2026/123'
        meta = {'id':'2026/123', 'original_url':self.paper['links'][0]['url'],
                'title':self.paper['title'], 'authors': self.paper['authors'],
                'dates': {'updated':'2026-12-31'}, 'pdf': {'url':mirror_url,
                'current':True, 'maybe_stale':False, 'newer_on_eprint':False,
                'sha256':hashlib.sha256(pdf).hexdigest(), 'size':len(pdf)}}
        calls = []
        def fetch(url, maximum):
            calls.append(url)
            return json.dumps(meta).encode() if url == meta_url else pdf
        result, provenance = preprints.fetch_mirror_paper(self.paper, fetch)
        self.assertEqual(result, pdf)
        self.assertEqual(calls, [meta_url, mirror_url])
        self.assertEqual(provenance['sha256'], meta['pdf']['sha256'])
        meta['pdf']['maybe_stale'] = True
        calls.clear()
        with self.assertRaises(ValueError):
            preprints.fetch_mirror_paper(self.paper, fetch)
        self.assertEqual(calls, [meta_url])
        meta['pdf']['maybe_stale'] = False
        meta['authors'] = ['Other Person']
        calls.clear()
        with self.assertRaises(ValueError):
            preprints.fetch_mirror_paper(self.paper, fetch)
        self.assertEqual(calls, [meta_url])

    def test_archived_mirror_requires_matching_printed_date_and_byline(self):
        from unittest.mock import patch
        import hashlib
        import json
        data = b'%PDF-sample'
        self.paper['links'][0]['revision'] = '2026-01-08'
        meta = {'id': '2026/123', 'original_url': self.paper['links'][0]['url'],
                'title': self.paper['title'], 'authors': self.paper['authors'],
                'dates': {'updated': '2026-01-08T20:48:18Z'},
                'pdf': {'url': 'https://opencryptology.org/2026/123.pdf',
                        'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data),
                        'source_date': '2026-05-12T11:28:48Z', 'current': None,
                        'maybe_stale': False, 'newer_on_eprint': None}}
        def read(url, limit):
            self.assertTrue(url.startswith('https://opencryptology.org/'))
            return json.dumps(meta).encode() if '/api/' in url else data
        page = 'A quantum result\nBen Example   Alex Lombardi\nJanuary 8, 2026\nAbstract\n'
        with patch('preprints.pdf_text', return_value=page):
            content, verified = preprints.fetch_mirror_paper(self.paper, read)
        self.assertEqual(content, data)
        self.assertIsNone(verified['current'])
        self.assertTrue(verified['printed_date_checked'])
        for bad_header in (page.replace('January 8', 'January 6'), page.replace('Ben Example', 'Other')):
            with patch('preprints.pdf_text', return_value=bad_header), self.assertRaises(ValueError):
                preprints.fetch_mirror_paper(self.paper, read)
        for override in [{'current':False}, {'maybe_stale':True}, {'withdrawn':True},
                         {'newer_on_eprint':True}, {'source_date':'2026-01-06T00:00:00Z'},
                         {'sha256':'a'*64}]:
            with self.subTest(override=override), patch.dict(meta['pdf'],override), self.assertRaises(ValueError):
                preprints.fetch_mirror_paper(self.paper, read)

    def test_mismatch(self):
        r = {**self.record, 'authors': ['Alex Lombardi', 'Different Author']}
        result, changes = preprints.merge_preprints([self.paper], [r])
        self.assertEqual(result, [self.paper])
        self.assertIn('REVIEW', changes[0])

    def test_qip_talks(self):
        paper = '''<div class="paper-single" id="paper-352"><div class="paper-title">A quantum result</div>
        <div class="paper-authors">Benjamin Example (Yale University); Alex Lombardi (Princeton University)</div>
        <div class="paper-arxivid"><a href="https://arxiv.org/abs/2606.12345">[arXiv]</a></div></div>'''
        page = '<h2 id="contributed-talks">Contributed Talks</h2>' + paper + '<h2 id="posters">Posters</h2>' + paper
        talks = qip.parse_accepted(page, 2027)
        self.assertEqual(len(talks), 1)
        current, _ = preprints.merge_preprints([self.paper], [self.record])
        result, changes = qip.merge_talks(current, talks)
        self.assertEqual(result[0]['venues'], ['QIP 2027'])
        self.assertEqual(result[0]['year'], 2027)
        self.assertTrue(changes)
        self.assertEqual(qip.merge_talks(result, talks), (result, []))
        unmatched, messages = qip.merge_talks([self.paper], talks)
        self.assertEqual(unmatched, [self.paper])
        self.assertIn('REVIEW', messages[0])

    def test_qip_preserves_other_venues(self):
        self.paper['venues'] = ['FOCS 2026']
        talk = {'title': self.paper['title'], 'authors': self.paper['authors'],
                'urls': [], 'year': 2027, 'venue': 'QIP 2027 (Plenary Talk)'}
        result, _ = qip.merge_talks([self.paper], [talk])
        self.assertEqual(result[0]['year'], 2026)
        self.assertEqual(result[0]['venues'], ['FOCS 2026', 'QIP 2027 (Plenary Talk)'])
        with self.assertRaises(ValueError):
            qip.parse_accepted('<h2>Posters</h2>', 2027)


if __name__ == '__main__':
    unittest.main()
