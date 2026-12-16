// On phones, tables are shown as stacked cards (see styles.css, "Mobile-friendly").
// Only runs while viewport <= 760px, handles colSpan, and cleans up on Vite HMR.
function labelTables(): void {
  document.querySelectorAll<HTMLTableElement>('table.table').forEach((table) => {
    const headerRow = table.tHead?.rows[0]
    if (!headerRow) return
    const heads = Array.from(headerRow.cells).map((th) => (th.textContent || '').trim())
    if (!heads.length) return
    for (const tbody of Array.from(table.tBodies)) {
      for (const tr of Array.from(tbody.rows)) {
        let col = 0
        for (const cell of Array.from(tr.cells)) {
          const label = heads[col] || ''
          if (cell.dataset.label !== label) cell.dataset.label = label
          col += Math.max(1, cell.colSpan || 1)
        }
      }
    }
  })
}

declare global {
  interface Window {
    __rhMobileTableCleanup?: () => void
  }
}

export function startMobileTableLabels(): () => void {
  window.__rhMobileTableCleanup?.()
  const mq = window.matchMedia('(max-width: 760px)')
  let observer: MutationObserver | null = null
  let queued = false

  const run = () => {
    queued = false
    if (mq.matches) labelTables()
  }

  const syncObserver = () => {
    if (mq.matches) {
      if (!observer) {
        observer = new MutationObserver(() => {
          if (!queued) {
            queued = true
            requestAnimationFrame(run)
          }
        })
        observer.observe(document.body, { childList: true, subtree: true })
      }
      labelTables()
    } else if (observer) {
      observer.disconnect()
      observer = null
    }
  }

  mq.addEventListener('change', syncObserver)
  syncObserver()

  const cleanup = () => {
    mq.removeEventListener('change', syncObserver)
    observer?.disconnect()
    observer = null
  }
  window.__rhMobileTableCleanup = cleanup
  return cleanup
}
