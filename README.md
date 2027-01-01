# Alex Lombardi — Academic website

A portable static website migrated from the existing academic homepage on Google Sites. The website is built entirely from local JSON, HTML, CSS and a small amount of JavaScript. **No CMS, database server, Google Sites account, or API key is required to host the site.**

## Preview locally

Requires Python 3.9 or later.

```sh
make serve
```

Open <http://127.0.0.1:8000>. Alternatively, run `python3 manage.py build` and open `public/index.html` directly in a browser.

## Publication updates

All entries are stored in `data/publications.json`. The other content is in `data/profile.json`, `data/authors.json`, `data/teaching.json` and `data/service.json`. Generated files in `public/` should not be edited directly.

### Add a preprint

```sh
python3 manage.py add 'https://arxiv.org/abs/YYMM.NNNNN' --preview
python3 manage.py add 'https://arxiv.org/abs/YYMM.NNNNN'
```

For arXiv, IACR ePrint or a Crossref DOI, the script attempts to get the public title, author list and year from the paper's landing page / metadata. You can override any field. If retrieval is blocked, manually supply them:

```sh
python3 manage.py add 'https://eprint.iacr.org/YYYY/NNN' \
  --title 'Title of paper' --authors 'First Author|Alex Lombardi|Other Author' --year 2027
```

The script checks for duplicate URLs and titles, verifies that Alex is an author, and rebuilds the site. Use `--kind manuscript` for a manuscript and `--venue 'STOC 2027'` if already accepted. Use `--note` for an optional note.

### Add a conference or award

```sh
python3 manage.py list
python3 manage.py venue lazy-sampling 'STOC 2027'
```

The above conference is an **example, not a claimed decision**. Use the paper's ID or a uniquely matching title fragment; the new venue is appended, preserving other conferences (e.g. STOC and QIP). A first venue changes a preprint to a conference paper. You can use `--replace`, `--remove`, or `--year` to correct a record. For awards or special presentation notes, the publication's optional `note` field or the venue label can be edited directly.

### Find updates automatically

When enabled, **Synchronize preprints and QIP talks** (`.github/workflows/publications.yml`) runs daily on `main`. It checks arXiv categories `quant-ph`, `cs.CR`, `cs.CC` and `cs.DS`, reads the [official ePrint Atom feed](https://eprint.iacr.org/rss/atom.xml) once, and checks official QIP talk lists. The updater filters the feed for Alex Lombardi locally. It makes **no direct ePrint PDF requests** and does not crawl search results or individual paper pages. The feed covers recent additions and revisions, so older ePrint-only papers may need to be added individually.

The updater adds new papers from 2026 onward by default and enriches existing records from any year. It preserves curated titles, venues and notes. Check the Actions logs for author mismatches, possible renamed papers, unmatched talks and abstract warnings. The workflow runs tests and builds the site before committing publication data, new excerpts in `assets/abstracts/` and any outstanding checks in `data/mirror_checks.json`. Only publication or excerpt changes trigger a Pages deployment.

The website shows one PDF icon per paper, preferring arXiv for `quant-ph` papers and ePrint otherwise, with a fallback to the available source. The abstract can come from a different copy of the same paper. Conference year takes precedence over preprint year. Within each year, the site sorts newest first using the earliest known posting date across linked archives. The Atom publication date fills a missing ePrint date while preserving an existing received date. Archive identifiers provide an approximate order when dates are missing.

Preview changes locally with the following commands. Append `--apply` to save changes and rebuild.

```sh
python3 preprints.py --source arxiv                 # arXiv discovery and eligible arXiv PDFs
python3 preprints.py --source arxiv --refresh-pdfs  # ignore the arXiv PDF check cache
python3 preprints.py --source eprint --skip-pdf     # one Atom metadata request
python3 preprints.py --sync-mirrors                 # all pending Open Cryptology reports
python3 qip.py
```

The default `python3 preprints.py` checks both archives. Follow [ePrint's once-daily feed guidance](https://eprint.iacr.org/rss) and use `--source arxiv` for extra runs. The `--source` option controls metadata discovery. Use `--skip-pdf` to also skip checking existing arXiv PDFs. Lowering `--since` changes the year cutoff for papers returned by the sources. It cannot extend the Atom feed's history.

Manual runs of the GitHub workflow normally check arXiv, Open Cryptology and QIP. The optional `refresh_pdfs` input ignores cached arXiv checks. Supplying `mirror_paper` limits the run to that publication ID. Manual runs apply changes. For a preview, use the local commands.

QIP checks the current and upcoming conference from 2027 onward and recognizes plenary and contributed talks, excluding posters. If a future conference changes the 2027 page format, set `--year YEAR --url URL` or adjust the parser.

### Import PDF abstracts

Install Poppler for local PDF imports (`pdftotext` for text and `pdftoppm` for typeset excerpts). GitHub Actions installs it automatically. Scheduled PDF imports use arXiv and [Open Cryptology](https://opencryptology.org/), an independent mirror.

**Automatic mirror checks.** Each scheduled or ordinary manual run checks all pending reports in sequence. The same operation runs locally with `python3 preprints.py --sync-mirrors --apply`. This command contacts Open Cryptology only. It checks publications already attributed to Alex Lombardi with a single preferred ePrint report. It skips `quant-ph`, theses, multi-part entries, manual abstracts and successfully processed copies with unchanged revisions and intact excerpts.

The importer preserves existing abstracts for missing or rejected reports and checks their metadata again on the next run. It records unresolved reports in `data/mirror_checks.json` and skips downloading a previously rejected PDF if the file hash and linked revision are unchanged. The single-paper command below can recheck a rejected file after a correction. Rate limits, access denials and network failures stop further requests for that run while preserving completed imports.

**Local files.** Put the published copies in a folder outside the website repository. Name each file after its archive identifier, preserving leading zeros, for example `eprint-2026-006.pdf` or `arxiv-2612.47498.pdf`. The importer checks the first-page title against the matching publication. If using an Overleaf export, verify the revision against the publicly released paper first. A matching title alone cannot distinguish a draft from the published version.

```sh
python3 preprints.py --pdf-dir "$HOME/PublishedPapers"
python3 preprints.py --pdf-dir "$HOME/PublishedPapers" --apply
```

This mode is entirely offline. Only the abstract data and any cropped images belong in the repository. Keep source PDFs and private drafts outside it.

**One mirrored paper.** Use the exact website publication ID from `manage.py list`. The example below selects one paper with a single ePrint identifier.

```sh
python3 manage.py list
python3 preprints.py --mirror-paper snargs-ns-pcps
python3 preprints.py --mirror-paper snargs-ns-pcps --apply
```

Both mirror commands check the report ID, original URL, title, authors, revision information and withdrawal status. They verify each PDF against the mirror's size and SHA-256. If freshness is unknown, the importer checks the capture date against the reported revision and rejects records older than the known ePrint revision. It verifies the byline and looks for the revision date on the first page. When a typesetting date differs or is absent, it compares the printed abstract with the existing prose. The comparison checks identity only. Formulas come from the printed excerpt. Such archived copies retain `current: null` in `abstract_pdf.mirror` because a newer version may exist. A missing, stale or rejected copy never triggers an ePrint PDF download.

**Verify the result.** Inspect the import log and the expanded abstract in your local preview. The updater compares the PDF wording against the archive text and can retain matching TeX. For difficult layouts it can show a cropped PNG of the typeset abstract. Review equations and crop boundaries, particularly on multi-column or multi-page abstracts. A failed extraction can leave a previously saved abstract or archive metadata in place. Check `abstract_origin`, `abstract_source`, `abstract_pdf` and any `abstract_image` in the publication record. The importer skips manually authored abstracts, theses and combined multi-part entries.

**Abstract formatting:** an abstract in `data/publications.json` can contain `$...$`, `\(...\)`, `$$...$$`, or `\[...\]` math, blank lines for paragraphs, common Markdown emphasis (`*italic*`, `**bold**`, `_italic_`), inline code, HTTP(S) links, and simple LaTeX prose commands (`\emph{...}`, `\textit{...}`, `\textbf{...}`, `\texttt{...}`). Escape backslashes in JSON strings. KaTeX is loaded from a version-pinned CDN with integrity verification and typesets math when the abstract is expanded. If it cannot load or a formula uses an unsupported macro, the original TeX stays visible. Imported HTML is escaped rather than executed.

### Review DBLP suggestions

DBLP is a separate weekly review workflow, using the verified profile <https://dblp.org/pid/198/8376.html>. It cannot detect confidential acceptances or reliably detect decisions before proceedings metadata appears.

```sh
python3 manage.py sync-dblp --since 2026
python3 manage.py sync-dblp --since 2026 --include-new --apply
```

Without `--apply`, synchronization only prints suggestions. Exact normalized-title and author matches can receive a new venue; unfamiliar titles remain suggestions unless `--include-new` is used. Review changes before deploying. The `.github/workflows/dblp.yml` workflow opens a pull request, rather than automatically publishing DBLP suggestions. It requires Actions and PR creation by Actions to be permitted in repository settings.

### Sync a local checkout with GitHub

Pull before editing, because automated publication updates may already have been committed remotely:

```sh
cd "$HOME/Documents/ChatGPT/Academic Web Site"
git pull --ff-only
```

After editing, commit and push:

```sh
git add .
git commit -m "Update academic website"
git pull --rebase
git push
```

If Git reports a merge conflict, stop and inspect it rather than force-pushing. GitHub Pages automatically deploys updates to `main`.


## Deploy to GitHub Pages (recommended)

1. Create an empty public GitHub repository named `YOUR_USERNAME.github.io` (substitute your GitHub username).
2. From this project directory, initialize the local repository and push its source files:

   ```sh
   git init -b main
   git add .
   git commit -m "Create academic website"
   git remote add origin https://github.com/YOUR_USERNAME/YOUR_USERNAME.github.io.git
   git push -u origin main
   ```

3. In the repository's **Settings → Pages**, choose **GitHub Actions** as the publishing source. In **Actions**, run the **Publish academic website** workflow if the initial push happened before Pages was enabled.
4. The site will appear at `https://YOUR_USERNAME.github.io`. Every subsequent push to `main` automatically tests, builds and deploys the website using the included `.github/workflows/deploy.yml`. There is no need to commit `public/`.

Use the GitHub web editor or your local Git workflow for future changes. For automatic DBLP proposals, enable pull request creation by Actions in repository settings if desired. Review and merge any DBLP suggestion PR before it is deployed.

## Host anywhere

Build once:

```sh
python3 manage.py build
```

Everything under `public/` is ready to serve on any static hosting platform or your own web server. For example, configure Nginx or Caddy to serve that directory, with HTTPS at your chosen domain. You can also build the included Dockerfile:

```sh
docker build -t academic-site .
docker run --rm -p 127.0.0.1:8080:80 academic-site
```

For a public deployment, configure a persistent container or a web server with HTTPS and point your domain to it. Git-based hosting is also possible—build on every merge and deploy the generated `public/` directory using the host's deployment integration.

## Migration notes

- 28 conference/preprint records, 4 manuscripts and 2 theses, with original paper links, coauthor links, venues and special notes. The main page, portrait, publication database, teaching index and service list are independent of Google Sites.
- Older courses link to their original course pages on Google Sites for now. Those course pages should be migrated individually before removing the old Google Sites account or homepage.
- The portrait is a 200×281 local copy of the original website's photo; replace `assets/portrait.png` if a higher-resolution original is available.
- The initial content reflects the public Google Sites page inspected December 31, 2026. A DBLP discrepancy check is deliberately not silently applied.
- The CLI, template, and local metadata parsing have unit tests, but network metadata endpoints and the GitHub workflows require testing after hosting/network access is available.

```sh
make test
```
