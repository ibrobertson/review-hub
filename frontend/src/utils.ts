/** Shared frontend security, formatting, and UX helpers. */

export const MIN_PASSWORD_LEN = 15
export const MAX_PASSWORD_LEN = 256

export const DEFAULT_DEPARTMENTS = [
  { id: 'design', name: 'Design', agents: ['designer'] },
  { id: 'engineering', name: 'Engineering', agents: ['gameplay-engineer'] },
  { id: 'systems', name: 'Systems', agents: ['systems-engineer'] },
  { id: 'art', name: 'Art', agents: ['artist', 'art-director'] },
  { id: 'tech-art', name: 'Tech art', agents: ['tech-artist'] },
  { id: 'audio', name: 'Audio', agents: ['sound-designer'] },
  { id: 'qa', name: 'QA', agents: ['qa', 'code-reviewer'] },
  { id: 'pipeline', name: 'Pipeline', agents: [] },
  { id: 'release', name: 'Release', agents: ['producer'] },
]

/** Allow only http:// or https:// URLs in rendered href attributes (blocks javascript:/data:). */
export function safeHttpUrl(raw?: string | null): string {
  const s = (raw || '').trim()
  if (!s) return ''
  try {
    const u = new URL(s)
    if (u.protocol === 'http:' || u.protocol === 'https:') return u.toString()
  } catch {
    // invalid URL
  }
  return ''
}

/** Extract a clean, human-readable message from ApiError or Error. */
export function errorMessage(ex: unknown, fallback = 'Something went wrong.'): string {
  if (ex && typeof ex === 'object' && 'detail' in ex && typeof (ex as { detail?: unknown }).detail === 'string') {
    const d = ((ex as { detail: string }).detail || '').trim()
    if (d) return d
  }
  if (ex instanceof Error) {
    const cleaned = ex.message.replace(/^(?:Error:\s*)?\d{3}:\s*/, '').trim()
    return cleaned || fallback
  }
  const s = String(ex || '').replace(/^(?:Error:\s*)?\d{3}:\s*/, '').trim()
  return s || fallback
}

/** Copy text with fallback for non-HTTPS LAN origins where navigator.clipboard is undefined. */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // fall through to textarea fallback
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    ta.style.pointerEvents = 'none'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}

const ALLOWED_HTML_TAGS = new Set([
  'a', 'b', 'blockquote', 'br', 'code', 'dd', 'del', 'details', 'div', 'dl', 'dt',
  'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i', 'li', 'ol', 'p', 'pre',
  's', 'small', 'span', 'strong', 'sub', 'summary', 'sup', 'table', 'tbody',
  'td', 'tfoot', 'th', 'thead', 'tr', 'u', 'ul',
])
const DROP_CONTENT_TAGS = new Set(['script', 'style', 'iframe', 'object', 'embed', 'svg', 'math', 'template', 'noscript'])
const ALLOWED_ATTRS: Record<string, Set<string>> = {
  a: new Set(['href', 'title', 'target', 'rel']),
  th: new Set(['colspan', 'rowspan', 'align']),
  td: new Set(['colspan', 'rowspan', 'align']),
  details: new Set(['open']),
}
const GLOBAL_ATTRS = new Set(['id', 'class', 'title'])

/** Client-side defense-in-depth HTML allowlist sanitizer (paired with backend sanitization). */
export function sanitizeHtml(raw?: string | null): string {
  if (!raw) return ''
  if (typeof DOMParser === 'undefined') return ''
  const doc = new DOMParser().parseFromString(raw, 'text/html')

  const cleanNode = (node: Node): void => {
    const children = Array.from(node.childNodes)
    for (const child of children) {
      if (child.nodeType === Node.ELEMENT_NODE) {
        const el = child as HTMLElement
        const tag = el.tagName.toLowerCase()
        if (DROP_CONTENT_TAGS.has(tag)) {
          el.remove()
          continue
        }
        if (!ALLOWED_HTML_TAGS.has(tag)) {
          cleanNode(el)
          while (el.firstChild) node.insertBefore(el.firstChild, el)
          el.remove()
          continue
        }
        const tagAllowed = ALLOWED_ATTRS[tag]
        for (const attr of Array.from(el.attributes)) {
          const name = attr.name.toLowerCase()
          if (name.startsWith('on') || (!GLOBAL_ATTRS.has(name) && !(tagAllowed && tagAllowed.has(name)))) {
            el.removeAttribute(attr.name)
            continue
          }
          if (name === 'href') {
            const val = attr.value.trim()
            if (val.startsWith('#')) continue
            const safe = safeHttpUrl(val)
            if (!safe) {
              el.removeAttribute('href')
            } else {
              el.setAttribute('href', safe)
              el.setAttribute('rel', 'noopener noreferrer')
            }
          }
        }
        cleanNode(el)
      } else if (child.nodeType === Node.COMMENT_NODE) {
        child.remove()
      }
    }
  }

  cleanNode(doc.body)
  return doc.body.innerHTML
}
