import { useMemo } from 'react'

function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function inlineMd(s: string): string {
  let out = escapeHtml(s)
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>')
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>')
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
  return out
}

function renderMarkdown(md: string): string {
  const out: string[] = []
  let para: string[] = []
  let list: string[] = []
  let table: string[] = []
  let inCode = false
  let codeLines: string[] = []

  const flush = () => {
    if (para.length) {
      out.push(`<p>${inlineMd(para.join(' '))}</p>`)
      para = []
    }
    if (list.length) {
      out.push(`<ul>${list.map((x) => `<li>${inlineMd(x)}</li>`).join('')}</ul>`)
      list = []
    }
    if (table.length) {
      const rows = table
        .map((r) => r.trim())
        .filter((r) => !/^\|[\s:|-]+\|$/.test(r))
        .map((r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim()))
      if (rows.length) {
        const head = `<tr>${rows[0].map((c) => `<th>${inlineMd(c)}</th>`).join('')}</tr>`
        const body = rows.slice(1).map((r) => `<tr>${r.map((c) => `<td>${inlineMd(c)}</td>`).join('')}</tr>`).join('')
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
    if (line.trim().startsWith('|') && line.trim().endsWith('|')) {
      if (para.length || list.length) flush()
      table.push(line)
      continue
    }
    if (table.length) flush()
    const hm = line.match(/^(#{1,4})\s+(.*)$/)
    if (hm) {
      flush()
      const lvl = Math.min(4, hm[1].length + 1)
      out.push(`<h${lvl}>${inlineMd(hm[2])}</h${lvl}>`)
      continue
    }
    const lm = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/)
    if (lm) {
      if (para.length) flush()
      list.push(lm[1])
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

export function MarkdownView({ text }: { text: string }) {
  const html = useMemo(() => renderMarkdown(text), [text])
  return <div className="md-body" dangerouslySetInnerHTML={{ __html: html }} />
}
