import type {
  NotificationItem,
  NotificationPrefs,
  ReplyItem,
  ReplyTargetType,
  AdminProjectRecord,
  AnswerItem,
  ApiKeyRecord,
  AuthState,
  BackupOverview,
  CommunityFeed,
  CommunityPost,
  BoardPayload,
  ClaimItem,
  DecisionItem,
  DirectoryUser,
  FeedbackEntry,
  GrantPermission,
  GrantRecord,
  PathWarning,
  ProjectOverviewPayload,
  ProjectSummary,
  RedlineEntry,
  ReviewDetailPayload,
  ReviewSummary,
  ShareLinkRecord,
  TicketItem,
  UserRecord,
} from './types'

export class ApiError extends Error {
  status: number
  detail: string
  constructor(status: number, detail: string) {
    super(`${status}: ${detail}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

function parseErrorDetail(text: string, fallback: string): string {
  let msg = text || fallback
  try {
    const parsed = JSON.parse(text)
    if (parsed?.detail) {
      msg = typeof parsed.detail === 'string' ? parsed.detail : parsed.detail?.message || JSON.stringify(parsed.detail)
    }
  } catch {
    // keep raw text
  }
  return msg
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  })
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText)
    throw new ApiError(res.status, parseErrorDetail(text, res.statusText))
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

/** Multipart upload with progress (fetch can't report upload progress). */
function uploadWithProgress<T>(
  url: string,
  form: FormData,
  onProgress?: (pct: number) => void,
  signal?: AbortSignal,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.withCredentials = true
    const onAbortSignal = () => xhr.abort()
    if (signal) {
      if (signal.aborted) {
        reject(new DOMException('Upload aborted', 'AbortError'))
        return
      }
      signal.addEventListener('abort', onAbortSignal, { once: true })
    }
    const cleanup = () => signal?.removeEventListener('abort', onAbortSignal)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () => {
      cleanup()
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T)
        } catch {
          reject(new ApiError(xhr.status, 'Bad response from server'))
        }
        return
      }
      reject(new ApiError(xhr.status, parseErrorDetail(xhr.responseText, xhr.statusText)))
    }
    xhr.onerror = () => {
      cleanup()
      reject(new Error('Upload failed: network error'))
    }
    xhr.onabort = () => {
      cleanup()
      reject(new DOMException('Upload cancelled', 'AbortError'))
    }
    xhr.ontimeout = () => {
      cleanup()
      reject(new Error('Upload timed out'))
    }
    xhr.send(form)
  })
}

export interface DeviceSession {
  id: string
  user_agent: string
  created_at: string
  last_seen_at: string
  expires_at: string
  current: boolean
}

export const api = {
  // Community Hub
  listCommunity: (params: { kind?: string; author?: string; before?: string } = {}) => {
    const qs = new URLSearchParams()
    if (params.kind) qs.set('kind', params.kind)
    if (params.author) qs.set('author', params.author)
    if (params.before) qs.set('before', params.before)
    return req<CommunityFeed>(`/api/community/posts${qs.toString() ? `?${qs}` : ''}`)
  },
  getCommunityPost: (id: string) => req<{ post: CommunityPost }>(`/api/community/posts/${encodeURIComponent(id)}`),
  createCommunityPost: (
    meta: {
      title: string
      body: string
      game: string
      link_url: string
      review_media_ids?: number[]
      review_redline_ids?: number[]
    },
    files: File[],
    onProgress?: (pct: number) => void,
  ) => {
    const form = new FormData()
    form.append('metadata', JSON.stringify(meta))
    files.forEach((f) => form.append('files', f, f.name))
    return uploadWithProgress<{ post: CommunityPost }>('/api/community/posts', form, onProgress)
  },
  updateCommunityPost: (id: string, patch: { title?: string; body?: string; game?: string; link_url?: string }) =>
    req<{ post: CommunityPost }>(`/api/community/posts/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteCommunityPost: (id: string) =>
    req<{ deleted: string }>(`/api/community/posts/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  addCommunityComment: (id: string, body: string) =>
    req<{ post: CommunityPost }>(`/api/community/posts/${encodeURIComponent(id)}/comments`, {
      method: 'POST',
      body: JSON.stringify({ body }),
    }),
  deleteCommunityComment: (commentId: number) =>
    req<{ post: CommunityPost }>(`/api/community/comments/${commentId}`, { method: 'DELETE' }),

  // Auth & sessions
  getMe: () => req<AuthState>('/api/auth/me'),
  setupOwner: (payload: { username: string; display_name: string; password: string }) =>
    req<{ actor: AuthState; api_key: string; api_key_meta: ApiKeyRecord }>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  login: (payload: { username: string; password: string }) =>
    req<{ actor: AuthState }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  logout: () => req<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  changePassword: (payload: { current_password: string; new_password: string }) =>
    req<{ ok: boolean }>('/api/auth/password', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listSessions: () => req<{ sessions: DeviceSession[] }>('/api/auth/sessions'),
  revokeSession: (id: string) =>
    req<{ ok: boolean; signed_out_current: boolean }>(`/api/auth/sessions/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  revokeOtherSessions: () =>
    req<{ ok: boolean; signed_out: number }>('/api/auth/sessions/sign-out-others', { method: 'POST' }),
  redeemShare: (token: string) =>
    req<{
      actor: AuthState
      target: { scope_type: string; project_slug: string; review_id: string; thread_key: string }
    }>('/api/auth/share-session', {
      method: 'POST',
      body: JSON.stringify({ token }),
    }),

  // Admin & Creator: Users, Directory, Projects, Grants, Share Links, API Keys
  listDirectoryUsers: () => req<{ users: DirectoryUser[] }>('/api/directory/users'),
  listUsers: () => req<{ users: UserRecord[] }>('/api/admin/users'),
  createUser: (payload: {
    username: string
    display_name: string
    password: string
    can_create_projects?: boolean
    grants?: Array<{ scope_type: string; project_slug: string; scope_value: string; permission: string }>
  }) =>
    req<{ user: UserRecord }>('/api/admin/users', { method: 'POST', body: JSON.stringify(payload) }),
  updateUser: (
    userId: number,
    payload: { display_name?: string; active?: boolean; password?: string; can_create_projects?: boolean },
  ) =>
    req<{ user: UserRecord }>(`/api/admin/users/${userId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteUser: (userId: number) =>
    req<{ deleted: number }>(`/api/admin/users/${userId}`, { method: 'DELETE' }),
  listAdminProjects: () =>
    req<{
      projects: AdminProjectRecord[]
      total_storage_bytes: number
      default_quota_mb: number
      max_file_mb: number
    }>('/api/admin/projects'),
  listProjectGrants: (slug: string) =>
    req<{ grants: GrantRecord[] }>(`/api/projects/${encodeURIComponent(slug)}/grants`),
  addGrant: (
    userId: number,
    payload: { scope_type: string; project_slug: string; scope_value: string; permission: string },
  ) =>
    req<{ grant: GrantRecord }>(`/api/admin/users/${userId}/grants`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteGrant: (grantId: number) =>
    req<{ deleted: number }>(`/api/admin/grants/${grantId}`, { method: 'DELETE' }),

  listShares: (params?: { review_id?: string; project?: string }) => {
    const qs = new URLSearchParams()
    if (params?.review_id) qs.set('review_id', params.review_id)
    if (params?.project) qs.set('project', params.project)
    return req<{ shares: ShareLinkRecord[] }>(`/api/admin/shares${qs.toString() ? `?${qs}` : ''}`)
  },
  createShare: (payload: {
    label: string
    scope_type: 'project' | 'thread' | 'review'
    project_slug: string
    scope_value: string
    permission: 'viewer' | 'commenter'
    expires_in_days?: number | null
  }) => req<{ share: ShareLinkRecord }>('/api/admin/shares', { method: 'POST', body: JSON.stringify(payload) }),
  revokeShare: (shareId: number) =>
    req<{ revoked: number }>(`/api/admin/shares/${shareId}`, { method: 'DELETE' }),

  getBackups: () => req<BackupOverview>('/api/admin/backups'),
  runBackup: () => req<BackupOverview>('/api/admin/backups', { method: 'POST' }),
  listApiKeys: (allKeys = false) =>
    req<{ api_keys: ApiKeyRecord[]; unused_after_days?: number }>(`/api/admin/api-keys${allKeys ? '?all_keys=true' : ''}`),
  createApiKey: (name: string, projectSlug = '', expiresInDays: number | null = null) =>
    req<{ key: string; api_key: ApiKeyRecord }>('/api/admin/api-keys', {
      method: 'POST',
      body: JSON.stringify({ name, project_slug: projectSlug, expires_in_days: expiresInDays }),
    }),
  revokeApiKey: (keyId: number) =>
    req<{ revoked: number }>(`/api/admin/api-keys/${keyId}`, { method: 'DELETE' }),

  getProjects: () => req<{ projects: ProjectSummary[] }>('/api/projects'),
  createProject: (payload: { slug: string; name: string; description?: string }) =>
    req<{ slug: string; name: string; description: string; storage_quota_mb: number }>('/api/projects', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  patchProject: (
    slug: string,
    payload: { name?: string; description?: string; storage_quota_mb?: number; owner_user_id?: number },
  ) =>
    req<{ slug: string; name: string; description: string; storage_quota_mb: number; storage_used_bytes: number }>(
      `/api/projects/${encodeURIComponent(slug)}`,
      { method: 'PATCH', body: JSON.stringify(payload) },
    ),
  deleteProject: (slug: string) =>
    req<{ deleted: string }>(`/api/projects/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  getOverview: (slug: string, signal?: AbortSignal) =>
    req<ProjectOverviewPayload>(`/api/projects/${encodeURIComponent(slug)}/overview`, signal ? { signal } : undefined),
  getReviews: (
    params: { project?: string; dept?: string; status?: string; agent?: string; q?: string },
    signal?: AbortSignal,
  ) => {
    const qs = new URLSearchParams()
    if (params.project) qs.set('project', params.project)
    if (params.dept) qs.set('dept', params.dept)
    if (params.status) qs.set('status', params.status)
    if (params.agent) qs.set('agent', params.agent)
    if (params.q) qs.set('q', params.q)
    const q = qs.toString()
    return req<{ reviews: ReviewSummary[]; total: number }>(`/api/reviews${q ? `?${q}` : ''}`, signal ? { signal } : undefined)
  },
  getReview: (id: string, signal?: AbortSignal) =>
    req<ReviewDetailPayload>(`/api/reviews/${encodeURIComponent(id)}`, signal ? { signal } : undefined),
  updateReview: (id: string, body: Record<string, unknown>) =>
    req<{ review: ReviewSummary }>(`/api/reviews/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  submitFeedback: (
    reviewId: string,
    payload: { answers: AnswerItem[]; general_comment: string; decision: string; author_name?: string },
  ) =>
    req<{ feedback: FeedbackEntry; review_status: string }>(
      `/api/reviews/${encodeURIComponent(reviewId)}/feedback`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  listNotifications: () =>
    req<{ notifications: NotificationItem[]; unread: number; enabled: boolean }>('/api/notifications'),
  markNotificationsRead: (payload: { ids?: number[]; all?: boolean }) =>
    req<{ ok: boolean; unread: number }>('/api/notifications/read', { method: 'POST', body: JSON.stringify(payload) }),
  getNotificationPrefs: () => req<NotificationPrefs>('/api/notifications/prefs'),
  saveNotificationPrefs: (change: { enabled?: boolean; kinds?: Record<string, boolean> }) =>
    req<NotificationPrefs>('/api/notifications/prefs', { method: 'PUT', body: JSON.stringify(change) }),
  createReply: (payload: { target_type: ReplyTargetType; target_id: string; body: string; author_name?: string }) =>
    req<{ reply: ReplyItem }>('/api/replies', { method: 'POST', body: JSON.stringify(payload) }),
  deleteReply: (replyId: number) => req<{ deleted: number }>(`/api/replies/${replyId}`, { method: 'DELETE' }),
  forwardReply: (replyId: number) => req<{ reply: ReplyItem }>(`/api/replies/${replyId}/forward`, { method: 'POST' }),
  forwardFeedback: (reviewId: string, feedbackId: number) =>
    req<{ feedback: FeedbackEntry }>(
      `/api/reviews/${encodeURIComponent(reviewId)}/feedback/${feedbackId}/forward`,
      { method: 'POST' },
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
      author_name?: string
    },
  ) =>
    req<{ redline: RedlineEntry }>(`/api/reviews/${encodeURIComponent(reviewId)}/redlines`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  forwardRedline: (reviewId: string, redlineId: number) =>
    req<{ redline: RedlineEntry }>(
      `/api/reviews/${encodeURIComponent(reviewId)}/redlines/${redlineId}/forward`,
      { method: 'POST' },
    ),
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
    author_name?: string
  }) =>
    req<{ ticket: TicketItem }>('/api/tickets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  forwardTicket: (ticketId: string) =>
    req<{ ticket: TicketItem }>(`/api/tickets/${encodeURIComponent(ticketId)}/forward`, {
      method: 'POST',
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

  // Team Checkouts / Claims & WO minting
  listClaims: (project = 'all', state = 'active') =>
    req<{ claims: ClaimItem[] }>(`/api/claims?project=${encodeURIComponent(project)}&state=${encodeURIComponent(state)}`),
  createClaim: (payload: {
    project_slug: string
    target_type: 'review' | 'ticket' | 'wo'
    target_id: string
    work_order?: string
    dept?: string
    agent_name?: string
    branch?: string
    pr_url?: string
    paths?: string[]
    note?: string
    lease_hours?: number
  }) =>
    req<{ claim: ClaimItem; path_warnings: PathWarning[] }>('/api/claims', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  heartbeatClaim: (
    claimId: number,
    payload: {
      branch?: string
      pr_url?: string
      paths?: string[]
      note?: string
      agent_name?: string
      state?: 'active' | 'in_review'
      lease_hours?: number
    },
  ) =>
    req<{ claim: ClaimItem; path_warnings: PathWarning[] }>(`/api/claims/${claimId}/heartbeat`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  releaseClaim: (claimId: number) =>
    req<{ claim: ClaimItem }>(`/api/claims/${claimId}/release`, { method: 'POST' }),
  completeClaim: (claimId: number) =>
    req<{ claim: ClaimItem }>(`/api/claims/${claimId}/complete`, { method: 'POST' }),
  reassignClaim: (claimId: number, userId: number, note = '') =>
    req<{ claim: ClaimItem }>(`/api/claims/${claimId}/reassign`, {
      method: 'POST',
      body: JSON.stringify({ user_id: userId, note }),
    }),
  nextWorkOrder: (slug: string) =>
    req<{ project_slug: string; work_order: string; number: number }>(
      `/api/projects/${encodeURIComponent(slug)}/next-wo`,
      { method: 'POST' },
    ),
}

export const ROLE_DESCRIPTIONS: Record<
  GrantPermission,
  { label: string; short: string; human: string; agent: string }
> = {
  viewer: {
    label: 'Viewer',
    short: 'Read-only access',
    human: 'Can view reviews, media, and conversations in this scope.',
    agent: 'No agent API access.',
  },
  commenter: {
    label: 'Commenter',
    short: 'Advisory feedback & ideas',
    human: 'Can leave advisory feedback, redlines, replies, and ideas. A Lead or Owner chooses what to send to agents.',
    agent: 'No agent API access.',
  },
  trusted: {
    label: 'Trusted commenter',
    short: 'Advisory feedback straight to inbox',
    human: 'Feedback, redlines, and ideas go straight to the agent inbox without needing a forward click, but do not approve or close reviews.',
    agent: 'No agent API access.',
  },
  contributor: {
    label: 'Contributor',
    short: 'Team builder (agents + checkouts)',
    human: 'Can check out reviews, tickets, and work orders, link branches/PRs, and view the Studio Board. Human feedback stays advisory.',
    agent: 'Agent API keys can check out work, upload review rounds, mint WO numbers, reply, and collect feedback for their own/claimed items.',
  },
  lead: {
    label: 'Lead',
    short: 'Department or game decision-maker',
    human: 'Everything in Contributor, plus officially approving/requesting changes, answering questions, forwarding friends’ feedback, triaging tickets, and force-releasing checkouts in scope.',
    agent: 'Full Contributor agent powers plus publishing Studio Board updates.',
  },
  co_owner: {
    label: 'Co-owner',
    short: 'Co-director (whole game)',
    human: 'Project-wide Lead powers plus managing team roles, share links, and game settings. Only the original Owner or Site Admin can delete the game.',
    agent: 'Full project agent access.',
  },
}

const ROLE_RANK: Record<string, number> = {
  viewer: 1,
  commenter: 2,
  trusted: 3,
  contributor: 4,
  lead: 5,
  co_owner: 6,
  owner: 7,
}

export function canCommentPerm(perm?: string | null): boolean {
  return (ROLE_RANK[perm || ''] || 0) >= ROLE_RANK.commenter
}

export function canContributePerm(perm?: string | null): boolean {
  return (ROLE_RANK[perm || ''] || 0) >= ROLE_RANK.contributor
}

export function canDecidePerm(perm?: string | null): boolean {
  return (ROLE_RANK[perm || ''] || 0) >= ROLE_RANK.lead
}

export function canManageProjectPerm(perm?: string | null): boolean {
  return (ROLE_RANK[perm || ''] || 0) >= ROLE_RANK.co_owner
}

export function formatRoleLabel(perm?: string | null): string {
  if (!perm) return ''
  if (perm === 'owner') return 'Owner'
  return ROLE_DESCRIPTIONS[perm as GrantPermission]?.label || perm.replace(/_/g, ' ')
}

export function formatLeaseRemaining(seconds: number): string {
  if (seconds <= 0) return 'expired'
  const hrs = Math.floor(seconds / 3600)
  const mins = Math.floor((seconds % 3600) / 60)
  if (hrs >= 1) return `${hrs}h ${mins}m left`
  return `${Math.max(1, mins)}m left`
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

export function normReviewId(s: string | undefined | null): string {
  let out = String(s || '').trim().replace(/^`|`$/g, '').trim()
  if (out.startsWith('reviews/')) out = out.slice('reviews/'.length)
  return out.replace(/^\/+|\/+$/g, '')
}

export function formatRelativeTime(iso: string): string {
  if (!iso) return ''
  let norm = iso.trim()
  if (!norm.includes('T') && norm.includes(' ')) norm = norm.replace(' ', 'T')
  // SQLite UTC timestamps without explicit timezone offset must be parsed as UTC
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(norm) && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(norm)) {
    norm += 'Z'
  }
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
