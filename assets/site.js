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
