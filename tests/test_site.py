import argparse
import copy
import re
from html import unescape
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import manage
import sitegen


class SiteTests(unittest.TestCase):
    def setUp(self):
        # Independent fixtures so later legitimate publications and venue changes
        # do not break the test suite or prevent deployment.
        self.papers = [
            {"id": "lazy-sampling", "title": "Quantum Lazy Sampling and Path Recording for Any Group",
             "authors": ["Ben Foxman", "Alex Lombardi", "Fermi Ma", "Barak Nehoran", "John Wright"],
             "year": 2026, "kind": "paper", "venues": [],
             "links": [{"label": "arXiv", "url": "https://arxiv.org/abs/2606.30281"}]},
            {"id": "one-query-lower-bound", "title": "A One-Query Lower Bound for Unitary Synthesis and Breaking Quantum Cryptography",
             "authors": ["Alex Lombardi", "Fermi Ma", "John Wright"], "year": 2024, "kind": "paper",
             "venues": ["STOC 2024", "QIP 2024"], "links": [{"label": "ePrint", "url": "https://eprint.iacr.org/2023/1602"}]},
            {"id": "strong-random-unitaries", "title": "Strong Random Unitaries and Fast Scrambling",
             "authors": ["Thomas Schuster", "Fermi Ma", "Alex Lombardi", "Fernando Brandão", "Hsin-Yuan Huang"],
             "year": 2026, "kind": "paper", "venues": ["QIP 2026 (Plenary Talk)"],
             "links": [{"label": "arXiv", "url": "https://arxiv.org/abs/2509.26310"}]},
        ]

    def test_migrated_database_and_build(self):
        actual_papers = sitegen.read_json("publications.json")
        sitegen.validate(actual_papers)
        self.assertTrue(actual_papers)
        self.assertTrue(sitegen.read_json("teaching.json"))
        self.assertTrue(sitegen.read_json("service.json"))
        with tempfile.TemporaryDirectory() as tmp:
            dest = sitegen.build(Path(tmp))
            result = (dest / "index.html").read_text()
            self.assertEqual(result.count('<article class="paper"'), len(actual_papers))
            self.assertIn(sitegen.e(actual_papers[0]["title"]), result)
            self.assertIn('id="publications"', result)
            self.assertNotIn('id="paper-count"', result)
            self.assertIn('id="teaching"', result)
            self.assertIn('id="service"', result)
            self.assertTrue((dest / "assets" / "portrait.png").exists())

    def test_bio_preserves_text_and_links(self):
        for paragraph in sitegen.read_json("profile.json")["bio"]:
            html = sitegen.render_bio_paragraph(paragraph)
            self.assertEqual(unescape(re.sub(r"<[^>]+>", "", html)), paragraph["text"])
            for label, url in paragraph.get("links", {}).items():
                self.assertIn(sitegen.anchor(label, url), html)

    def test_duplicate_id(self):
        with self.assertRaisesRegex(ValueError, "Duplicate paper ID"):
            sitegen.validate(self.papers + [self.papers[0]])

    def test_link_normalization(self):
        self.assertEqual(manage.canonical_url("https://arxiv.org/pdf/2606.30281v2.pdf"), "https://arxiv.org/abs/2606.30281")
        self.assertEqual(manage.canonical_url("https://eprint.iacr.org/2023/1602.pdf"), "https://eprint.iacr.org/2023/1602")
        self.assertEqual(manage.canonical_url("10.1145/example"), "https://doi.org/10.1145/example")

    def test_citation_parser(self):
        result = manage.parse_citation("""
        <meta name="citation_title" content="A &amp; B">
        <meta name="citation_author" content="Lombardi, Alex">
        <meta name="citation_author" content="Example Author">
        <meta name="citation_date" content="2026/12/31">""")
        self.assertEqual(result, {"title": "A & B", "authors": ["Alex Lombardi", "Example Author"], "year": 2026})

    def test_dblp_named_entity(self):
        records = manage.parse_dblp("""<dblpperson><r><inproceedings key="conf/test/x">
           <title>Example.</title><author>Alex Lombardi</author><author>Fernando Brand&atilde;o</author>
           <year>2027</year><booktitle>TEST</booktitle><ee>https://example.org/paper</ee>
           </inproceedings></r></dblpperson>""")
        self.assertEqual(records[0]["authors"], ["Alex Lombardi", "Fernando Brandão"])

    def test_add_paper(self):
        args = argparse.Namespace(url="https://arxiv.org/abs/9999.99999", title="Example test publication",
           authors="Example Author|Alex Lombardi", year=2027, venue=[], kind="paper", note=None, preview=False)
        with patch("manage.read_json", return_value=copy.deepcopy(self.papers)), patch("manage.save_and_build") as save:
            manage.add(args)
        inserted = save.call_args.args[0][0]
        self.assertEqual(inserted["title"], args.title)
        self.assertEqual(inserted["venues"], [])
        self.assertEqual(inserted["authors"], ["Example Author", "Alex Lombardi"])

    def test_venue_update_and_year(self):
        args = argparse.Namespace(paper="lazy-sampling", venue="STOC 2027", replace=False, remove=False, year=None)
        with patch("manage.read_json", return_value=copy.deepcopy(self.papers)), patch("manage.save_and_build") as save:
            manage.venue(args)
        updated = save.call_args.args[0][0]
        self.assertEqual(updated["venues"], ["STOC 2027"])
        self.assertEqual(updated["year"], 2027)
        self.assertEqual(self.papers[0]["venues"], [])

    def test_multiple_venues_preserved(self):
        args = argparse.Namespace(paper="one-query-lower-bound", venue="Example 2027", replace=False, remove=False, year=None)
        with patch("manage.read_json", return_value=copy.deepcopy(self.papers)), patch("manage.save_and_build") as save:
            manage.venue(args)
        updated = manage.locate(save.call_args.args[0], "one-query-lower-bound")
        self.assertEqual(updated["venues"], ["STOC 2024", "QIP 2024", "Example 2027"])

    def test_dblp_proposals(self):
        xml = """<dblpperson>
        <r><inproceedings key="conf/example/test"><author>Ben Foxman</author><author>Alex Lombardi</author>
          <author>Fermi Ma</author><author>Barak Nehoran</author><author>John Wright</author>
          <title>Quantum Lazy Sampling and Path Recording for Any Group.</title><booktitle>STOC</booktitle>
          <year>2027</year><ee>https://doi.org/example</ee></inproceedings></r>
        <r><article key="journals/corr/abs-test"><author>Alex Lombardi</author><title>Example of a new preprint.</title>
          <year>2027</year><ee>https://arxiv.org/abs/example</ee></article></r></dblpperson>"""
        records = manage.parse_dblp(xml)
        proposed, messages = manage.propose_dblp(self.papers, records, since=2026)
        self.assertEqual(len(proposed), len(self.papers))
        self.assertEqual(proposed[0]["venues"], ["STOC 2027"])
        self.assertIn("VENUE:", messages[0])
        self.assertIn("NEW", messages[1])
        self.assertEqual(self.papers[0]["venues"], [])
        proposed, _ = manage.propose_dblp(self.papers, records, since=2026, include_new=True)
        self.assertEqual(len(proposed), len(self.papers) + 1)

    def test_dblp_no_duplicate_venue_note(self):
        current = manage.locate(self.papers, "strong-random-unitaries")
        record = {"title": current["title"], "authors": current["authors"], "year": 2026, "venue": "QIP 2026", "url": "https://example.org"}
        proposed, messages = manage.propose_dblp(self.papers, [record])
        self.assertEqual(proposed, self.papers)
        self.assertEqual(messages, [])

    def test_dblp_author_mismatch_not_modified(self):
        current = manage.locate(self.papers, "lazy-sampling")
        record = {"title": current["title"], "authors": ["Alex Lombardi", "Unexpected Author"], "year": 2027, "venue": "STOC 2027", "url": "https://example.org"}
        proposed, messages = manage.propose_dblp(self.papers, [record])
        self.assertEqual(proposed, self.papers)
        self.assertIn("author mismatch", messages[0])


if __name__ == "__main__":
    unittest.main()
