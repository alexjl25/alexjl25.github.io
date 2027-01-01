import unittest

import preprints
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
        self.assertEqual(result[0]['authors'], ['Alex Lombardi'])
        self.assertEqual(result[0]['abstract'], 'Something & something.')

    def test_eprint(self):
        urls = preprints.parse_eprint_search('<p>1 result sorted by date</p><a class="paperlink" href="/2026/123">Paper</a>')
        self.assertEqual(urls, ['https://eprint.iacr.org/2026/123'])
        with self.assertRaises(ValueError):
            preprints.parse_eprint_search('<h1>Access denied</h1>')
        r = preprints.parse_eprint_paper('''<meta name="citation_title" content="A &amp; B">
            <meta name="citation_author" content="Lombardi, Alex"><h5>Abstract</h5>
            <p>Text <em>emphasized</em> and $x$.</p><p>Other text</p>''', urls[0])
        self.assertEqual(r['authors'], ['Alex Lombardi'])
        self.assertEqual(r['abstract'], 'Text *emphasized* and $x$.')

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
        self.assertEqual(upgraded[0]['abstract'], self.record['abstract'])
        self.assertEqual(upgraded[0]['abstract_origin'], 'metadata')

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
