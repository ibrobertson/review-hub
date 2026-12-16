import { useMemo } from 'react'

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function inlineMd(s: string): string {
  // Protect inline code spans before running bold/italic/link regexes so code content is never mangled
  const codeSpans: string[] = []
  let out = escapeHtml(s).replace(/`([^`]+)`/g, (_m, code: string) => {
    const idx = codeSpans.push(`<code>${code}</code>`) - 1
    return `\u0000CODE${idx}\u0000`
  })
  // Protect markdown links before emphasis regexes so underscores/asterisks inside URLs stay intact
  const linkSpans: string[] = []
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)"'<>]+)\)/g, (_m, label: string, url: string) => {
    const idx = linkSpans.push(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`) - 1
    return `\u0000LINK${idx}\u0000`
  })
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/~~([^~]+)~~/g, '<del>$1</del>')
  out = out.replace(/(^|[^*])\*([^*]+)\*/g, '$1<em>$2</em>')
  out = out.replace(/\u0000LINK(\d+)\u0000/g, (_m, idx: string) => linkSpans[Number(idx)] || '')
  out = out.replace(/\u0000CODE(\d+)\u0000/g, (_m, idx: string) => codeSpans[Number(idx)] || '')
  return out
}

function slugifyHeading(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '') || 'section'
}

export interface MarkdownHeading {
  id: string
  level: number
  text: string
}

export function extractMarkdownHeadings(md: string): MarkdownHeading[] {
  const headings: MarkdownHeading[] = []
  const seen = new Map<string, number>()
  let inCode = false
  for (const raw of md.split('\n')) {
    const line = raw.replace(/\r$/, '')
    if (line.trim().startsWith('```')) {
      inCode = !inCode
      continue
    }
    if (inCode) continue
    const hm = line.match(/^(#{1,6})\s+(.*)$/)
    if (hm) {
      const base = slugifyHeading(hm[2])
      const count = seen.get(base) || 0
      seen.set(base, count + 1)
      const id = count === 0 ? `md-${base}` : `md-${base}-${count + 1}`
      headings.push({ id, level: hm[1].length, text: hm[2].replace(/[*_`]/g, '').trim() })
    }
  }
  return headings
}

function renderMarkdown(md: string): string {
  const out: string[] = []
  let para: string[] = []
  let list: Array<{ ordered: boolean; text: string; checked?: boolean }> = []
  let table: string[] = []
  let quote: string[] = []
  let inCode = false
  let codeLines: string[] = []
  const seenHeadings = new Map<string, number>()

  const flush = () => {
    if (para.length) {
      out.push(`<p>${inlineMd(para.join(' '))}</p>`)
      para = []
    }
    if (quote.length) {
      out.push(`<blockquote>${quote.map((q) => `<p>${inlineMd(q)}</p>`).join('')}</blockquote>`)
      quote = []
    }
    if (list.length) {
      const isOrdered = list[0].ordered
      const tag = isOrdered ? 'ol' : 'ul'
      const items = list
        .map((x) => {
          if (x.checked !== undefined) {
            return `<li class="md-task"><input type="checkbox" disabled ${x.checked ? 'checked' : ''} /> <span>${inlineMd(x.text)}</span></li>`
          }
          return `<li>${inlineMd(x.text)}</li>`
        })
        .join('')
      out.push(`<${tag}>${items}</${tag}>`)
      list = []
    }
    if (table.length) {
      const rows = table
        .map((r) => r.trim())
        .filter((r) => !/^\|[\s:|-]+\|$/.test(r))
        .map((r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim()))
      if (rows.length) {
        const head = `<tr>${rows[0].map((c) => `<th>${inlineMd(c)}</th>`).join('')}</tr>`
        const body = rows
          .slice(1)
          .map((r) => `<tr>${r.map((c) => `<td>${inlineMd(c)}</td>`).join('')}</tr>`)
          .join('')
        out.push(`<table><thead>${head}</thead><tbody>${body}</tbody></table>`)
      }
      table = []
    }
  }

  for (const raw of md.split('\n')) {
    const line = raw.replace(/\r$/, '')
    if (line.trim().startsWith('```')) {
      if (inCode) {
        out.push(`<pre class="code-block">${escapeHtml(codeLines.join('\n'))}</pre>`)
        codeLines = []
        inCode = false
      } else {
        flush()
        inCode = true
      }
      continue
    }
    if (inCode) {
      codeLines.push(line)
      continue
    }
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) {
      flush()
      out.push('<hr />')
      continue
    }
    if (line.trim().startsWith('|') && line.trim().endsWith('|')) {
      if (para.length || list.length || quote.length) flush()
      table.push(line)
      continue
    }
    if (table.length) flush()

    const qm = line.match(/^\s*>\s?(.*)$/)
    if (qm) {
      if (para.length || list.length) flush()
      quote.push(qm[1])
      continue
    }
    if (quote.length) flush()

    const hm = line.match(/^(#{1,6})\s+(.*)$/)
    if (hm) {
      flush()
      const lvl = Math.min(6, hm[1].length + 1)
      const base = slugifyHeading(hm[2])
      const count = seenHeadings.get(base) || 0
      seenHeadings.set(base, count + 1)
      const id = count === 0 ? `md-${base}` : `md-${base}-${count + 1}`
      out.push(`<h${lvl} id="${id}">${inlineMd(hm[2])}</h${lvl}>`)
      continue
    }

    const tm = line.match(/^\s*[-*]\s+\[([ xX])\]\s+(.*)$/)
    if (tm) {
      if (para.length || (list.length && list[0].ordered)) flush()
      list.push({ ordered: false, checked: tm[1].toLowerCase() === 'x', text: tm[2] })
      continue
    }
    const ulm = line.match(/^\s*[-*]\s+(.*)$/)
    if (ulm) {
      if (para.length || (list.length && list[0].ordered)) flush()
      list.push({ ordered: false, text: ulm[1] })
      continue
    }
    const olm = line.match(/^\s*\d+\.\s+(.*)$/)
    if (olm) {
      if (para.length || (list.length && !list[0].ordered)) flush()
      list.push({ ordered: true, text: olm[1] })
      continue
    }
    if (!line.trim()) {
      flush()
      continue
    }
    para.push(line.trim())
  }
  if (inCode && codeLines.length) {
    out.push(`<pre class="code-block">${escapeHtml(codeLines.join('\n'))}</pre>`)
  }
  flush()
  return out.join('\n')
}

export function MarkdownView({ text, className = '' }: { text: string; className?: string }) {
  const html = useMemo(() => renderMarkdown(text), [text])
  return <div className={`md-body ${className}`.trim()} dangerouslySetInnerHTML={{ __html: html }} />
}
