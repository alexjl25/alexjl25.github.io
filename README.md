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

The daily **Synchronize preprints and QIP talks** workflow (`.github/workflows/publications.yml`) checks the public arXiv categories `quant-ph`, `cs.CR`, `cs.CC`, and `cs.DS`, the Cryptology ePrint Archive, and official QIP accepted-talk lists. It imports new papers from 2026 on, matches the author name, and fills missing abstracts and arXiv categories on existing records. It preserves curated venues, notes and titles. Multiple copies of the same paper remain in the data, but the site shows one PDF link: arXiv for `quant-ph` papers, ePrint otherwise, with fallback to whichever source exists. The workflow commits validated changes and triggers a Pages deploy. Abstracts use the original arXiv/ePrint metadata when available, retaining TeX and paragraph formatting; when metadata is missing, the workflow tries the associated PDF with Poppler. It accepts only clearly bounded text extracts and stores `abstract_source` and `abstract_origin` for provenance. PDF text extraction cannot reliably recover math or typography, so metadata is preferred and can later replace an automatic PDF fallback. A manually supplied abstract is not overwritten.

Preview updates locally (no writes by default):

```sh
python3 preprints.py
python3 preprints.py --pdf-fallback  # optional; requires pdftotext (Poppler)
python3 qip.py
```

Append `--apply` to write changes. `preprints.py --since 2020` can discover older papers as well. Possible renamed papers, mismatched authors, and unmatched QIP talks are logged for review, not blindly added. QIP uses the verified 2027 accepted-talk HTML format, including plenary and contributed talks but not posters. It checks the current and upcoming conference from 2027 onward; if a future conference uses a different site or format, set `--year YEAR --url URL` or adjust the parser. After publishing, use the GitHub Actions log to check whether the remote sources are responding and what was imported. Abstracts are shown only once metadata or a reliable PDF abstract has been fetched successfully.

**Abstract formatting:** an abstract in `data/publications.json` can contain `$...$`, `\(...\)`, `$$...$$`, or `\[...\]` math, blank lines for paragraphs, common Markdown emphasis (`*italic*`, `**bold**`, `_italic_`), inline code, HTTP(S) links, and simple LaTeX prose commands (`\emph{...}`, `\textit{...}`, `\textbf{...}`, `\texttt{...}`). Escape backslashes in JSON strings. KaTeX is loaded from a version-pinned CDN with integrity verification and typesets math when the abstract is expanded. If it cannot load or a formula uses an unsupported macro, the original TeX stays visible. Imported HTML is escaped rather than executed.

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
