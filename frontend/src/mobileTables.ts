// On phones, tables are shown as stacked cards (see styles.css, "Mobile-friendly").
// Each cell then needs its column's name as a label, so copy every table's header
// text onto its cells as data-label. Runs whenever the page changes.
function labelTables(): void {
  document.querySelectorAll<HTMLTableElement>('table.table').forEach((table) => {
    const heads = Array.from(table.querySelectorAll('thead th')).map((th) => (th.textContent || '').trim())
    if (!heads.length) return
    table.querySelectorAll('tbody tr').forEach((tr) => {
      Array.from(tr.children).forEach((cell, i) => {
        const label = heads[i] || ''
        if ((cell as HTMLElement).dataset.label !== label) (cell as HTMLElement).dataset.label = label
      })
    })
  })
}

export function startMobileTableLabels(): void {
  let queued = false
  const run = () => {
    queued = false
    labelTables()
  }
  new MutationObserver(() => {
    if (!queued) {
      queued = true
      requestAnimationFrame(run)
    }
  }).observe(document.body, { childList: true, subtree: true })
  labelTables()
}
