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
        self.assertIn('<summary>Abstract</summary>', html)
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
            result, messages = preprints.backfill_pdf_abstracts([self.paper], fetch=lambda url: url.encode(), extract=lambda data: prose)
        self.assertEqual(result[0]['abstract'], prose)
        self.assertEqual(result[0]['abstract_source'], 'https://eprint.iacr.org/2026/123.pdf')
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
        current = {**self.paper, 'abstract': old}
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
        self.assertEqual(result[0]['abstract_source'], 'https://eprint.iacr.org/2026/123.pdf')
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
