"""Synchronize publicly announced QIP plenary and contributed talks.

Uses the official QIP accepted-talk page format; preview by default. Unknown
formats fail closed. Unmatched or ambiguous talks are reported, not inserted.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import re
import sys
import urllib.error
from html.parser import HTMLParser

from manage import canonical_url, normalized, save_and_build
from preprints import author_key, clean, get, owner_name
from sitegen import read_json


class AcceptedTalks(HTMLParser):
    """Parse the official QIP 2027 accepted-papers markup."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.section = None
        self.heading = False
        self.record = None
        self.depth = 0
        self.field = None
        self.field_depth = 0
        self.records = []
        self.recognized = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if tag == 'h2':
            self.section = {'plenary-talks': 'plenary', 'contributed-talks': 'contributed'}.get(attrs.get('id'))
            self.recognized |= self.section is not None
        if tag == 'div' and 'paper-single' in classes:
            self.record = {'section': self.section, 'title': '', 'authors': '', 'urls': []}
            self.depth = 1
            return
        if self.record is None:
            return
        if tag == 'div':
            self.depth += 1
            if 'paper-title' in classes or 'paper-authors' in classes:
                self.field = 'title' if 'paper-title' in classes else 'authors'
                self.field_depth = self.depth
        if tag == 'a' and (url := attrs.get('href', '')).startswith(('https://arxiv.org/', 'https://eprint.iacr.org/')):
            self.record['urls'].append(canonical_url(url))

    def handle_data(self, data):
        if self.record is not None and self.field:
            self.record[self.field] += data

    def handle_endtag(self, tag):
        if tag != 'div' or self.record is None:
            return
        if self.depth == self.field_depth:
            self.field, self.field_depth = None, 0
        self.depth -= 1
        if not self.depth:
            r = self.record
            self.record = None
            r['title'] = clean(r['title'])
            r['authors'] = [clean(re.sub(r'\s*\(.*\)\s*$', '', a)) for a in r['authors'].split(';')]
            if r['section'] and r['title'] and any(owner_name(a) for a in r['authors']):
                self.records.append(r)


def parse_accepted(source, year):
    parser = AcceptedTalks()
    parser.feed(source.decode('utf-8', 'replace') if isinstance(source, bytes) else source)
    if not parser.recognized:
        raise ValueError('No recognized accepted-talk sections; check conference page format')
    return [{**r, 'year': year, 'venue': f'QIP {year}' + (' (Plenary Talk)' if r['section'] == 'plenary' else '')} for r in parser.records]


def merge_talks(papers, talks):
    result = copy.deepcopy(papers)
    messages = []
    for talk in talks:
        if not any(owner_name(a) for a in talk['authors']):
            continue
        urls = set(talk['urls'])
        by_url = [p for p in result if any(canonical_url(l['url']) in urls for l in p['links'])]
        by_title = [p for p in result if normalized(p['title']) == normalized(talk['title']) and author_key(p['authors']) == author_key(talk['authors'])]
        matches = by_url or by_title
        if len(matches) != 1:
            messages.append(f'REVIEW: {talk["venue"]}: {talk["title"]} (unmatched or ambiguous)')
            continue
        paper = matches[0]
        # Never remove a manually curated conference or plenary annotation.
        if any(re.match(rf'^QIP {talk["year"]}(?:\b|$)', v) for v in paper['venues']):
            continue
        if not paper['venues']:
            paper['year'] = talk['year']
        paper['venues'].append(talk['venue'])
        messages.append(f'VENUE: {paper["title"]} → {talk["venue"]}')
    return result, messages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--year', type=int, action='append', help='QIP year (repeatable); defaults to current and next year, from 2027)')
    parser.add_argument('--url', help='Override the official accepted-talk page for one explicitly specified --year')
    args = parser.parse_args()
    if args.url and (not args.year or len(args.year) != 1):
        parser.error('--url requires one --year')
    now = datetime.date.today().year
    years = args.year or sorted({max(2027, now), max(2027, now + 1)})
    talks = []
    for year in years:
        url = args.url or f'https://qipconference.org/{year}/accepted-papers/'
        try:
            records = parse_accepted(get(url), year)
            talks.extend(records)
            print(f'QIP {year}: {len(records)} matching talks')
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print(f'WARNING: QIP {year}: {exc} ({url})', file=sys.stderr)
    papers = read_json('publications.json')
    proposed, messages = merge_talks(papers, talks)
    print('\n'.join(messages) if messages else 'No changes found.')
    if args.apply and proposed != papers:
        save_and_build(proposed)
    elif not args.apply:
        print('Preview only. Use --apply to save.')


if __name__ == '__main__':
    main()
