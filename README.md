# Alex Lombardi — Academic website

A portable static website migrated from the existing academic homepage on Google Sites. The website is built entirely from local JSON, HTML, CSS and a small amount of JavaScript. **No CMS, database server, Google Sites account, API key or external frontend dependency is required to host the site.**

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

The source is the verified DBLP profile, <https://dblp.org/pid/198/8376.html>. It is useful once public bibliographic records exist, but **it cannot detect a confidential acceptance or reliably see a decision before proceedings metadata appears**.

```sh
python3 manage.py sync-dblp --since 2026
python3 manage.py sync-dblp --since 2026 --include-new --apply
```

Without `--apply`, synchronization only prints suggestions. Exact normalized-title and author matches can receive a new venue; unfamiliar titles remain suggestions unless `--include-new` is used. Review the resulting changes (especially renamed papers, missing or reordered metadata, manuscripts, and conference/workshop names) before deploying. The script intentionally does not replace existing ePrint/arXiv links, manually curated notes, or coauthors automatically.

An optional GitHub workflow `.github/workflows/dblp.yml` runs weekly and opens a pull request containing proposed changes, rather than automatically publishing them. It requires a GitHub repository with Actions and PR creation by Actions permitted. The workflow can also be manually run. No repository, publishing credentials, or hosting have been configured yet.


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
