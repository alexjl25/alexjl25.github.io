(() => {
  const search = document.querySelector('#paper-search');
  const filter = document.querySelector('#paper-filter');
  const count = document.querySelector('#paper-count');
  const papers = [...document.querySelectorAll('.paper')];
  if (!search || !filter || !count) return;
  const normalize = text => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
  function update() {
    const terms = normalize(search.value).trim().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const paper of papers) {
      const text = normalize(paper.textContent + ' ' + paper.dataset.year);
      const kind = filter.value;
      const matches = terms.every(term => text.includes(term)) &&
        (kind === 'all' || kind === paper.dataset.kind ||
         (kind === 'preprint' && paper.dataset.kind === 'paper' && paper.dataset.preprint === 'true'));
      paper.hidden = !matches;
      if (matches) shown++;
    }
    for (const group of document.querySelectorAll('.year-group, .pub-group')) {
      group.hidden = !group.querySelector('.paper:not([hidden])');
    }
    count.textContent = shown === papers.length ? `${shown} entries` : `${shown} of ${papers.length} entries`;
    document.querySelector('#no-results').hidden = shown > 0;
  }
  search.addEventListener('input', update);
  filter.addEventListener('change', update);
  document.querySelector('.pub-controls').hidden = false;
  update();
})();

// Typeset mathematical abstracts only when expanded. Keep the original TeX
// readable if the CDN is unavailable or a paper uses an unsupported macro.
(() => {
  function typeset(details) {
    if (!details.open || !window.katex) return;
    for (const formula of details.querySelectorAll('.abstract-math:not([data-typeset])')) {
      const rendered = document.createElement('span');
      try {
        window.katex.render(formula.dataset.tex, rendered, {
          displayMode: formula.dataset.display === 'true',
          throwOnError: true,
          trust: false,
          maxExpand: 1000,
          maxSize: 20,
        });
        formula.replaceChildren(...rendered.childNodes);
        formula.dataset.typeset = 'true';
      } catch (error) {
        // Leave the original source intact instead of substituting incorrect math.
        formula.dataset.typeset = 'failed';
      }
    }
  }
  for (const details of document.querySelectorAll('.paper-abstract')) {
    details.addEventListener('toggle', () => typeset(details));
    typeset(details);
  }
})();
