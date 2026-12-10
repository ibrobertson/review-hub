import type {
  AnswerItem,
  BoardPayload,
  DecisionItem,
  FeedbackEntry,
  ProjectOverviewPayload,
  ProjectSummary,
  RedlineEntry,
  ReviewDetailPayload,
  ReviewSummary,
  TicketItem,
} from './types'

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText)
    throw new Error(`${res.status}: ${text}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  getProjects: () => req<{ projects: ProjectSummary[] }>('/api/projects'),
  getOverview: (slug: string) => req<ProjectOverviewPayload>(`/api/projects/${encodeURIComponent(slug)}/overview`),
  getReviews: (params: { project?: string; dept?: string; status?: string; agent?: string; q?: string }) => {
    const qs = new URLSearchParams()
    if (params.project) qs.set('project', params.project)
    if (params.dept) qs.set('dept', params.dept)
    if (params.status) qs.set('status', params.status)
    if (params.agent) qs.set('agent', params.agent)
    if (params.q) qs.set('q', params.q)
    return req<{ reviews: ReviewSummary[]; total: number }>(`/api/reviews?${qs.toString()}`)
  },
  getReview: (id: string) => req<ReviewDetailPayload>(`/api/reviews/${encodeURIComponent(id)}`),
  updateReview: (id: string, body: Record<string, unknown>) =>
    req<{ review: ReviewSummary }>(`/api/reviews/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  submitFeedback: (
    reviewId: string,
    payload: { answers: AnswerItem[]; general_comment: string; decision: string },
  ) =>
    req<{ feedback: FeedbackEntry; review_status: string }>(
      `/api/reviews/${encodeURIComponent(reviewId)}/feedback`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  createRedline: (
    reviewId: string,
    payload: {
      media_id: number | null
      media_filename: string
      kind: 'image_redline' | 'video_frame_redline' | 'video_comments' | 'audio_comments' | 'model3d_redline'
      timestamp_sec?: number | null
      annotations: Array<Record<string, unknown>>
      overall_comment: string
      frame_data_url?: string | null
    },
  ) =>
    req<{ redline: RedlineEntry }>(`/api/reviews/${encodeURIComponent(reviewId)}/redlines`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateRedline: (
    reviewId: string,
    redlineId: number,
    payload: {
      annotations: Array<Record<string, unknown>>
      overall_comment: string
      timestamp_sec?: number | null
      frame_data_url?: string | null
    },
  ) =>
    req<{ redline: RedlineEntry }>(`/api/reviews/${encodeURIComponent(reviewId)}/redlines/${redlineId}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteRedline: (reviewId: string, redlineId: number) =>
    req<{ deleted: number }>(`/api/reviews/${encodeURIComponent(reviewId)}/redlines/${redlineId}`, {
      method: 'DELETE',
    }),
  getMediaText: (mediaId: number) =>
    req<{ filename: string; kind: string; text: string; truncated: boolean }>(`/api/media/${mediaId}/text`),
  answerDecision: (
    decisionId: number,
    payload: { answer: string; comment?: string; pow_wow?: boolean; resolve?: boolean },
  ) =>
    req<{ decision: DecisionItem }>(`/api/decisions/${decisionId}/answer`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getBoard: (slug: string) => req<BoardPayload>(`/api/projects/${encodeURIComponent(slug)}/board`),
  getTickets: (project: string) =>
    req<{ tickets: TicketItem[] }>(`/api/tickets?project=${encodeURIComponent(project)}`),
  createTicket: (payload: {
    project_slug: string
    title: string
    type: string
    area: string
    priority: string
    milestone: string
    details: string
    review_id?: string
    media_filename?: string
    attachment_data_url?: string | null
  }) =>
    req<{ ticket: TicketItem }>('/api/tickets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateTicket: (
    ticketId: string,
    payload: {
      title?: string
      details?: string
      type?: string
      status?: string
      filed_as?: string
      priority?: string
      area?: string
      milestone?: string
    },
  ) =>
    req<{ ticket: TicketItem }>(`/api/tickets/${encodeURIComponent(ticketId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteTicket: (ticketId: string) =>
    req<{ deleted: string }>(`/api/tickets/${encodeURIComponent(ticketId)}`, {
      method: 'DELETE',
    }),
}

export function normReviewId(s: string | undefined | null): string {
  let out = String(s || '').trim().replace(/^`|`$/g, '').trim()
  if (out.startsWith('reviews/')) out = out.slice('reviews/'.length)
  return out.replace(/^\/+|\/+$/g, '')
}

export function formatRelativeTime(iso: string): string {
  if (!iso) return ''
  const norm = iso.includes('T') ? iso : iso.replace(' ', 'T')
  const d = new Date(norm)
  if (Number.isNaN(d.getTime())) return iso
  const diff = (Date.now() - d.getTime()) / 1000
  if (diff < 60) return 'just now'
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)}d ago`
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
}

export function formatStatusLabel(status: string): string {
  const map: Record<string, string> = {
    needs_review: 'Needs Review',
    changes_requested: 'Changes Requested',
    pow_wow: 'Pow Wow',
    answered: 'Answered',
    approved: 'Approved',
    superseded: 'Superseded',
    pending: 'Needs Decision',
    resolved: 'Resolved',
  }
  return map[status] || status.replace(/_/g, ' ')
}

export function statusPillClass(status: string): string {
  if (status === 'needs_review' || status === 'changes_requested' || status === 'pending' || status === 'stuck') return 'red'
  if (status === 'pow_wow' || status === 'inbox') return 'amber'
  if (status === 'approved' || status === 'resolved' || status === 'filed') return 'green'
  if (status === 'answered' || status === 'collected' || status === 'redline') return 'blue'
  return ''
}
