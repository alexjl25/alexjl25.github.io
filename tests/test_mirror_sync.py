"""Exercise the scheduled Open Cryptology integration entirely offline."""
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import urllib.error
from datetime import date
from unittest.mock import Mock, patch

import preprints
import sitegen


TODAY = date(2026, 12, 31)
MIRROR = 'https://opencryptology.org/'
BYTES = b'%PDF-example'
ABSTRACT = 'This is an example abstract with enough words to pass the PDF text extraction checks.'


def paper(no=1, **overrides):
    base = {'id': f'test-{no}', 'title': 'Example report', 'authors': ['Alex Lombardi'],
            'year': 2026, 'kind': 'paper', 'venues': [],
            'links': [{'label': 'ePrint', 'url': f'https://eprint.iacr.org/2026/{no}', 'revision': '2026-12-31'}],
            'abstract': ABSTRACT, 'abstract_origin': 'metadata'}
    return dict(base, **overrides)


def fixture(url, max_bytes):
    # Reject all unexpected hosts, including any direct ePrint download.
    if url == MIRROR + 'api/papers/2026/1':
        p = paper()
        return json.dumps({
            'id': '2026/1', 'original_url': p['links'][0]['url'], 'title': p['title'],
            'authors': p['authors'], 'dates': {'updated': '2026-12-31T22:00:00Z'},
            'pdf': {'url': MIRROR + '2026/1.pdf', 'size': len(BYTES), 'current': True,
                    'sha256': hashlib.sha256(BYTES).hexdigest(), 'maybe_stale': False}
        }).encode()
    if url == MIRROR + '2026/1.pdf':
        return BYTES
    raise AssertionError(f'Unexpected URL: {url}')


class MirrorSyncTests(unittest.TestCase):
    def test_published_mirror_excerpts_and_original_links(self):
        with TemporaryDirectory() as folder:
            dest = sitegen.build(Path(folder))
            html = (dest / 'index.html').read_text()
            for p in sitegen.read_json('publications.json'):
                check = p.get('abstract_pdf', {})
                mirror = check.get('mirror')
                if not mirror:
                    continue
                with self.subTest(pid=p['id']):
                    self.assertEqual(check['sha256'], mirror['sha256'])
                    self.assertEqual(p['abstract_source'], mirror['url'])
                    article = html.split(f'id="{p["id"]}"', 1)[1].split('</article>', 1)[0]
                    self.assertEqual(article.count('class="paper-link '), 1)
                    self.assertIn(sitegen.render_pdf_link(p), article)
                    self.assertNotIn(mirror['url'], article)
                    if check['status'] == 'excerpt':
                        image = Path('assets') / p['abstract_image']
                        self.assertIn(check['sha256'][:12], image.name)
                        self.assertIn(f'src="{image.as_posix()}"', article)
                        self.assertEqual((dest / image).read_bytes(), (sitegen.ROOT / image).read_bytes())

    def test_eligibility(self):
        unmarked = paper()
        del unmarked['abstract_origin']
        arxiv = {'label': 'arXiv', 'url': 'https://arxiv.org/abs/2601.12345'}
        ignored = [
            unmarked, paper(abstract_origin='manual'), paper(kind='thesis'), paper(authors=['Someone else']),
            paper(links=[arxiv]), paper(links=[dict(paper()['links'][0], label='Part I')]),
            paper(links=paper()['links'] + paper(2)['links']),
            paper(links=[arxiv] + paper()['links'], arxiv_categories=['quant-ph']),
            paper(links=[dict(paper()['links'][0], url='https://eprint.iacr.org/2026/list')]),
        ]
        proposed, checks, _ = preprints.sync_mirrors(ignored, {}, {}, fetch=self.fail)
        self.assertEqual((proposed, checks), (ignored, {}))
        self.assertIsNotNone(preprints.pending_mirror_link(paper(kind='manuscript')))
        self.assertIsNotNone(preprints.pending_mirror_link(paper(abstract_origin=None, abstract='')))
        self.assertIsNotNone(preprints.pending_mirror_link(paper(links=[arxiv] + paper()['links'])))

    def test_every_pending_report_is_checked_on_every_run_without_delay_or_commit_churn(self):
        papers = [paper(n) for n in range(1, 138)]
        missing = Mock(side_effect=urllib.error.HTTPError('url', 404, 'Missing', {}, None))
        expected = [MIRROR + 'api/papers/2026/' + str(i) for i in range(1, len(papers) + 1)]

        def run(checks, day):
            missing.reset_mock()
            with patch('preprints.time.sleep', side_effect=AssertionError('Unexpected delay')):
                result, deferred, _ = preprints.sync_mirrors(papers, checks, {}, day, missing)
            self.assertEqual(result, papers)
            self.assertEqual([call.args[0] for call in missing.call_args_list], expected)
            self.assertEqual(len(deferred), len(papers))
            return deferred

        checks = run({}, TODAY)
        self.assertEqual(run(checks, TODAY), checks)
        self.assertEqual(run(checks, date(2027, 1, 1)), checks)

    def test_successful_batch_over_100_then_no_downloads(self):
        records = [paper(n) for n in range(1, 138)]
        metadata = fixture(MIRROR + 'api/papers/2026/1', 2_000_000)

        def response(url, max_bytes):
            report = url.removeprefix(MIRROR + 'api/papers/')
            if url.startswith(MIRROR + 'api/papers/'):
                return metadata.replace(b'2026/1', report.encode())
            if url.startswith(MIRROR + '2026/') and url.endswith('.pdf'):
                return BYTES
            self.fail(url)

        page = f'Example report\nAlex Lombardi\nAbstract\n{ABSTRACT}\n1 Introduction'
        fetch = Mock(side_effect=response)
        with patch('pdf_abstracts.pdf_text', return_value=page):
            result, checks, _ = preprints.sync_mirrors(records, {}, {}, TODAY, fetch)
        self.assertEqual(fetch.call_count, 2 * len(records))
        self.assertEqual(checks, {})
        self.assertEqual([p['abstract_source'] for p in result],
                         [MIRROR + f'2026/{n}.pdf' for n in range(1, 138)])
        self.assertEqual(preprints.sync_mirrors(result, checks, {}, TODAY, self.fail), (result, {}, []))

    def test_approval_is_not_a_new_pdf_revision(self):
        history = preprints.EprintHistory()
        history.feed('<dt>History</dt><dd>2026-05-31: received</dd><dd>2026-06-02: approved</dd>')
        self.assertEqual(history.revision_date(), '2026-05-31')
        history.feed('<dd>2026-06-09: revised</dd><dd>2026-06-10: approved</dd>')
        self.assertEqual(history.revision_date(), '2026-06-09')
        self.assertEqual(history.original_date(), '2026-05-31')

    def test_undated_archive_matches_only_with_corroborating_prose_and_byline(self):
        prose = 'These printed words describe enough details about this example publication for comparison with archived copies.'
        record = paper(abstract=prose)
        with patch('preprints.pdf_text', return_value='Example report\nAlex Lombardi\nAbstract\n') as header, \
             patch('preprints.excerpt_rectangle', return_value=(1, (), prose)) as region:
            evidence = preprints.check_archived_copy(BYTES, record, TODAY.isoformat())
            self.assertFalse(evidence['printed_date_checked'])
            self.assertEqual(evidence['abstract_prose_similarity'], 1.0)
            region.return_value = (1, (), 'Unrelated content.')
            with self.assertRaisesRegex(ValueError, 'corroborate'):
                preprints.check_archived_copy(BYTES, record, TODAY.isoformat())
            region.return_value = (1, (), prose)
            header.return_value = 'Example report\nSomeone else\nAbstract\nAlex Lombardi'
            with self.assertRaisesRegex(ValueError, 'byline'):
                preprints.check_archived_copy(BYTES, record, TODAY.isoformat())

    def test_author_note_excluded_from_image_and_text_despite_tex_control_bytes(self):
        def line(y, text):
            return f'<line xMin="30" yMin="{y}" xMax="430" yMax="{y+10}"><word>{text}</word></line>'

        prose = ABSTRACT + ' This is the final sentence of the abstract.'
        for marker in ('\x03', '∗', '†'):
            bbox = ('<doc><page>' + line(50, 'Abstract') + line(68, prose)
                    + line(600, marker + ' Author funding details.') + '</page></doc>')
            self.assertEqual(preprints.excerpt_rectangle(bbox), (1, (27, 47, 433, 81), prose))

    def test_prior_success_and_later_failures_survive_rate_limit_partway_through(self):
        records = [paper(1), paper(2), paper(3)]
        previous = {'test-3': {'url': records[-1]['links'][0]['url'], 'revision': '2026-12-31',
                               'status': 'review', 'rejected_sha256': 'a' * 64}}
        def fetch(url, max_bytes):
            if url == MIRROR + 'api/papers/2026/2':
                raise urllib.error.HTTPError(url, 429, 'Rate limited', {}, None)
            return fixture(url, max_bytes)
        page = f'Example report\nAlex Lombardi\nAbstract\n{ABSTRACT}\n1 Introduction'
        with patch('pdf_abstracts.pdf_text', return_value=page):
            proposed, checks, notes = preprints.sync_mirrors(records, previous, {}, TODAY, fetch)
        self.assertEqual(proposed[0]['abstract_origin'], 'pdf_verified_metadata')
        self.assertEqual(proposed[1:], records[1:])
        self.assertEqual(checks, previous)
        self.assertTrue(any('stopping' in note for note in notes))

    def test_stop_immediately_on_denial_rate_limit_or_connection_failure(self):
        failures = [urllib.error.HTTPError('url', code, '', {}, None) for code in (403, 429, 503)]
        for failure in failures + [TimeoutError(), urllib.error.URLError('offline')]:
            with self.subTest(error=failure):
                fetch = Mock(side_effect=failure)
                original = [paper(1), paper(2)]
                proposed, checks, notes = preprints.sync_mirrors(original, {}, {}, fetch=fetch)
                self.assertEqual((proposed, checks), (original, {}))
                fetch.assert_called_once()
                self.assertIn('stopping', notes[0])

    def test_verified_abstract_and_unchanged_digest_after_atom_update(self):
        page = f'Example report\nAlex Lombardi\nAbstract\n{ABSTRACT}\n1 Introduction'
        p = paper()
        with patch('pdf_abstracts.pdf_text', return_value=page):
            result, checks, _ = preprints.sync_mirrors([p], {}, {}, TODAY, fixture)
        edited = result[0]
        self.assertFalse(checks)
        self.assertEqual(edited['abstract_origin'], 'pdf_verified_metadata')
        self.assertEqual(edited['abstract_source'], MIRROR + '2026/1.pdf')
        self.assertEqual(edited['abstract_pdf']['mirror']['sha256'], hashlib.sha256(BYTES).hexdigest())
        self.assertEqual(sitegen.render_pdf_link(edited), sitegen.render_pdf_link(p))
        self.assertIsNone(preprints.pending_mirror_link(edited))
        edited['links'][0]['revision'] += 'T22:00:00Z'
        fetch = Mock(side_effect=fixture)
        updated, _, _ = preprints.sync_mirrors(result, checks, {}, TODAY, fetch)
        fetch.assert_called_once_with(MIRROR + 'api/papers/2026/1', 2_000_000)
        self.assertIsNone(preprints.pending_mirror_link(updated[0]))
        updated[0].update(abstract_origin='pdf_excerpt', abstract_image='abstracts/test-1-missing.png')
        updated[0]['abstract_pdf']['status'] = 'excerpt'
        self.assertIsNotNone(preprints.pending_mirror_link(updated[0]))

    def test_local_title_failure_leaves_abstract_and_assets_untouched(self):
        original = [paper()]
        assets = {}
        with patch('pdf_abstracts.pdf_text', return_value='Different title'):
            result, checks, _ = preprints.sync_mirrors(original, {}, assets, TODAY, fixture)
        self.assertEqual(result, original)
        self.assertEqual(assets, {})
        self.assertEqual(checks['test-1']['status'], 'review')
        self.assertEqual(checks['test-1']['rejected_sha256'], hashlib.sha256(BYTES).hexdigest())
        fetch = Mock(side_effect=fixture)
        result, updated, _ = preprints.sync_mirrors(original, checks, assets, date(2027, 1, 1), fetch)
        fetch.assert_called_once_with(MIRROR + 'api/papers/2026/1', 2_000_000)
        self.assertEqual(result, original)
        self.assertEqual(updated, checks)

    def test_vertical_arxiv_stamp_between_title_and_subtitle(self):
        record = paper(title='Example report (with a subtitle)',
                       links=[{'label': 'arXiv', 'url': 'https://arxiv.org/abs/2610.12345'}])
        stamp = 'arXiv:2610.12345v1 [cs.CR] 2 Oct 2026'
        reading_order = f'Example report\n{stamp}\nwith a subtitle'
        layout = f'Example report\nwith a subtitle\n{stamp}'
        with patch('pdf_abstracts.pdf_text', side_effect=[reading_order, layout]) as reader:
            updated, _ = preprints.sync_pdf_abstracts(
                [record], [], {}, fetch=lambda url: BYTES, extract=lambda data: ABSTRACT, local_only=True)
        self.assertEqual(reader.call_args.kwargs['options'], ('-layout',))
        self.assertEqual(updated[0]['abstract_origin'], 'pdf_verified_metadata')

    def test_pending_preferred_revision_survives_arxiv_pass(self):
        p = paper(abstract_origin='pdf_excerpt', abstract_image='abstracts/test-1-abc123abc123.png',
                  abstract_pdf={'url': 'https://eprint.iacr.org/2026/1.pdf', 'status': 'excerpt',
                                'revision': '2026-12-31', 'retrieval': 'independent Open Cryptology mirror'})
        p['links'].append({'label': 'arXiv', 'url': 'https://arxiv.org/abs/2601.12345'})
        for revision in ('2026-12-31T22:00:00Z', '2027-01-01'):
            with self.subTest(revision=revision):
                revised, _ = preprints.merge_preprints(
                    [p], [dict(p, url=p['links'][0]['url'], revision=revision)])
                updated, messages = preprints.sync_pdf_abstracts(revised, [], {}, fetch=self.fail, force=True)
                self.assertEqual((updated, messages), (revised, []))
                self.assertEqual(updated[0]['abstract_pdf'], p['abstract_pdf'])
                self.assertEqual(updated[0]['abstract_image'], p['abstract_image'])

    def test_unusable_metadata_never_fetches_a_pdf(self):
        base = json.loads(fixture(MIRROR + 'api/papers/2026/1', 2_000_000))
        for field, bad in (('authors', None), ('authors', [None]), ('title', None),
                           ('dates', {'withdrawn': '2026-12-31', 'updated': '2026-12-31'}),
                           ('pdf', 'malformed'), ('pdf', dict(base['pdf'], sha256=None)),
                           ('pdf', dict(base['pdf'], url='https://eprint.iacr.org/2026/1.pdf'))):
            with self.subTest(field=field, bad=bad):
                fetch = Mock(return_value=json.dumps(dict(base, **{field: bad})).encode())
                result, checks, _ = preprints.sync_mirrors([paper()], {}, {}, TODAY, fetch)
                self.assertEqual(result, [paper()])
                self.assertEqual(checks['test-1']['status'], 'review')
                fetch.assert_called_once_with(MIRROR + 'api/papers/2026/1', 2_000_000)

    def test_mirror_redirects_cannot_reach_eprint(self):
        redirect = preprints.MirrorRedirects()
        for dest in ('https://eprint.iacr.org/2026/1.pdf', 'http://opencryptology.org/2026/1.pdf',
                     'https://opencryptology.org.example.com/2026/1.pdf'):
            with self.subTest(url=dest), self.assertRaises(ValueError):
                redirect.redirect_request(None, None, 302, '', {}, dest)

    def test_mirror_cli_does_not_run_discovery_and_only_apply_writes_state(self):
        deferred = {'test-1': {'status': 'review'}}
        for apply in (False, True):
            args = ['preprints.py', '--sync-mirrors'] + (['--apply'] if apply else [])
            with patch('sys.argv', args), patch('sys.stdout', io.StringIO()), patch('shutil.which', return_value='ok'), \
                 patch('preprints.read_json', side_effect=lambda name: [paper()] if name == 'publications.json' else {}), \
                 patch('preprints.discover_arxiv', side_effect=AssertionError('arXiv request')), \
                 patch('preprints.discover_eprint', side_effect=AssertionError('ePrint request')), \
                 patch('preprints.sync_mirrors', return_value=([paper()], deferred, [])), \
                 patch('preprints.save_and_build') as rebuild, patch('preprints.write_json') as write:
                preprints.main()
                rebuild.assert_not_called()
                if apply:
                    write.assert_called_once_with('mirror_checks.json', deferred)
                else:
                    write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
