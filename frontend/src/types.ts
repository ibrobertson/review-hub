export type RolePermission = 'owner' | 'co_owner' | 'lead' | 'contributor' | 'trusted' | 'commenter' | 'viewer'
export type GrantPermission = 'co_owner' | 'lead' | 'contributor' | 'trusted' | 'commenter' | 'viewer'
export type GrantScopeType = 'project' | 'dept' | 'thread' | 'review'

export interface ClaimItem {
  id: number
  project_slug: string
  target_type: 'review' | 'ticket' | 'wo'
  target_id: string
  work_order: string
  dept: string
  claimed_by_user_id: number
  claimed_by_name: string
  agent_name: string
  branch: string
  pr_url: string
  paths: string[]
  note: string
  state: 'active' | 'in_review' | 'completed' | 'released' | 'expired'
  is_active: boolean
  claimed_at: string
  heartbeat_at: string
  expires_at: string
  remaining_seconds: number
  closed_at: string | null
}

export interface PathWarning {
  claim_id: number
  target_type: string
  target_id: string
  work_order: string
  claimed_by_user_id: number
  claimed_by_name: string
  branch: string
  pr_url: string
  overlapping_paths: string[]
}

export interface DepartmentDef {
  id: string
  name: string
  agents: string[]
}

export interface ProjectSummary {
  slug: string
  name: string
  description: string
  departments: DepartmentDef[]
  milestone: string
  board_updated_at: string
  review_count: number
  needs_review_count: number
  pow_wow_count: number
  pending_decisions_count: number
  needs_you_count: number
  active_claims_count?: number
  latest_activity: string
  my_permission: RolePermission
  owner_user_id?: number | null
  owner_username?: string
  owner_display_name?: string
  storage_used_bytes?: number
  storage_quota_mb?: number
}

export interface ReviewQuestion {
  q: string
  options: string[]
  proposal: number
}

export interface AnswerItem {
  q_index: number
  question: string
  answer: string
  is_proposal: boolean
  pow_wow: boolean
  comment: string
}

export type ReplyTargetType = 'feedback' | 'redline' | 'ticket'

export interface ReplyItem {
  id: number
  target_type: ReplyTargetType
  target_id: string
  project_slug: string
  review_id: string
  body: string
  mentions: string[]
  author_name: string
  author_username: string
  author_user_id: number | null
  author_role: 'owner' | 'friend' | 'agent' | 'guest'
  forwarded_at: string | null
  collected_at: string | null
  collected_by: string
  created_at: string
  active_claim?: ClaimItem | null
}

export interface FeedbackEntry {
  replies?: ReplyItem[]
  id: number
  review_id: string
  answers: AnswerItem[]
  general_comment: string
  decision: string
  author_name?: string
  author_user_id?: number | null
  author_role?: 'owner' | 'friend' | 'guest'
  advisory?: boolean
  forwarded_at?: string | null
  collected_at: string | null
  collected_by: string
  created_at: string
  active_claim?: ClaimItem | null
}

export interface ReviewSummary {
  id: string
  project_slug: string
  thread_key: string
  round_label: string
  thread_count: number
  title: string
  dept: string
  agent: string
  work_order: string
  note: string
  status: string
  created_by_user_id?: number | null
  branch?: string
  pr_url?: string
  active_claim?: ClaimItem | null
  questions: ReviewQuestion[]
  question_count: number
  media_count: number
  attachment_count: number
  media_kinds: string[]
  thumb_url: string
  thumb_kind: string
  redline_count: number
  latest_feedback: FeedbackEntry | null
  created_at: string
  updated_at: string
}

export interface MediaItem {
  id: number
  review_id: string
  filename: string
  kind: 'image' | 'video' | 'audio' | 'model3d' | 'markdown' | 'code' | 'file'
  caption: string
  /** Images sharing a subject show as one card that opens a full-screen gallery of just them. */
  subject?: string
  sort_order: number
  width: number
  height: number
  is_attachment: boolean
  url: string
  thumb_url: string
  text_url: string
}

export interface VectorPoint {
  x: number
  y: number
}

export interface VectorMark {
  tool: 'pen' | 'highlight' | 'arrow' | 'box' | 'circle' | 'text' | 'pin'
  points: VectorPoint[]
  text?: string
  color?: string
  stroke_width?: 'sm' | 'md' | 'lg'
}

export interface RedlineEntry {
  replies?: ReplyItem[]
  id: number
  review_id: string
  media_id: number | null
  media_filename: string
  kind: 'image_redline' | 'video_frame_redline' | 'video_comments' | 'audio_comments' | 'model3d_redline'
  timestamp_sec: number | null
  annotations: Array<VectorMark & { t?: number; s?: string }>
  overall_comment: string
  image_url: string
  base_frame_url?: string
  author_name?: string
  author_user_id?: number | null
  author_role?: 'owner' | 'friend' | 'guest'
  advisory?: boolean
  forwarded_at?: string | null
  collected_at: string | null
  collected_by: string
  created_at: string
  active_claim?: ClaimItem | null
}

export interface DecisionItem {
  id: number
  project_slug: string
  item_key: string
  kind: 'decision' | 'proposal' | 'pow_wow' | 'stuck' | 'review'
  ref_id: string
  title: string
  why: string
  review_id: string
  options: string[]
  proposal_index: number
  status: 'pending' | 'answered' | 'pow_wow' | 'resolved'
  answer: string
  comment: string
  collected_at: string | null
  collected_by: string
  created_at: string
  updated_at: string
}

export interface TicketItem {
  replies?: ReplyItem[]
  id: string
  project_slug: string
  title: string
  type: string
  area: string
  priority: string
  milestone: string
  details: string
  review_id: string
  media_filename: string
  attachment_url?: string
  status: string
  filed_as: string
  author_name?: string
  author_user_id?: number | null
  author_role?: 'owner' | 'friend' | 'guest'
  advisory?: boolean
  forwarded_at?: string | null
  collected_at: string | null
  collected_by: string
  created_at: string
  active_claim?: ClaimItem | null
}

export interface ThreadRound {
  id: string
  title: string
  round_label: string
  status: string
  created_at: string
}

export interface ReviewDetailPayload {
  my_permission?: RolePermission
  can_decide?: boolean
  can_contribute?: boolean
  active_claim?: ClaimItem | null
  path_warnings?: PathWarning[]
  review: {
    id: string
    project_slug: string
    thread_key: string
    round_label: string
    title: string
    dept: string
    agent: string
    work_order: string
    note: string
    status: string
    created_by_user_id?: number | null
    branch?: string
    pr_url?: string
    questions: ReviewQuestion[]
    created_at: string
    updated_at: string
  }
  media: MediaItem[]
  attachments: MediaItem[]
  feedback_history: FeedbackEntry[]
  redlines: RedlineEntry[]
  tickets: TicketItem[]
  /** Whether this viewer may reply under feedback and redlines (owner, commenter, trusted). */
  can_reply?: boolean
  thread_rounds: ThreadRound[]
  nav: {
    older_id: string | null
    newer_id: string | null
    position: number
    total_in_dept: number
  }
}

export interface DeptBoardData {
  total?: number
  open?: number
  done?: number
  cur_open?: number
  in_progress?: number
  waiting?: number
  by_milestone?: Record<string, number>
  orders?: Array<{ id: string; title: string; status: string; owner?: string; review?: string }>
  backlog_html?: string
}

export interface DeptOverviewCard {
  id: string
  name: string
  agents: string[]
  review_count: number
  waiting_reviews: number
  pow_wow_reviews: number
  approved_reviews: number
  latest_time: string
  thumb_url: string
  board: DeptBoardData
}

export interface RecentSubmission {
  kind: string
  id: number | string
  review_id: string
  project_slug: string
  title: string
  dept: string
  work_order: string
  decision: string
  author_name?: string
  advisory?: boolean
  forwarded_at?: string | null
  collected_at: string | null
  collected_by: string
  created_at: string
  active_claim?: ClaimItem | null
}

export interface ProjectOverviewPayload {
  project: {
    slug: string
    name: string
    milestone: string
    board_updated_at: string
    my_permission?: RolePermission
    storage_used_bytes?: number
    storage_quota_mb?: number
    owner_display_name?: string
  }
  counts: {
    total_reviews: number
    reviews_waiting: number
    pow_wow: number
    quick_decisions: number
    needs_you: number
  }
  pow_wow_reviews: ReviewSummary[]
  pow_wow_decisions: DecisionItem[]
  reviews_waiting: ReviewSummary[]
  quick_decisions: DecisionItem[]
  recent_submissions: RecentSubmission[]
  departments: DeptOverviewCard[]
}

export interface BoardPayload {
  project_slug: string
  project_name: string
  departments: DepartmentDef[]
  board: {
    milestone?: string
    updated?: string
    depts?: Record<string, DeptBoardData>
    attention?: Array<Record<string, unknown>>
  }
  roadmap_html: string
  board_updated_at: string
  tickets: TicketItem[]
  active_claims?: ClaimItem[]
}

export interface GrantRecord {
  id?: number
  user_id?: number
  username?: string
  display_name?: string
  scope_type: GrantScopeType
  project_slug: string
  scope_value: string
  permission: GrantPermission
  created_at?: string
}

export interface AuthState {
  needs_setup: boolean
  authenticated: boolean
  kind: 'owner' | 'agent' | 'friend' | 'share' | 'setup_open' | 'anonymous'
  is_owner: boolean
  is_site_admin: boolean
  is_privileged: boolean
  can_create_projects: boolean
  can_use_api_keys?: boolean
  owned_projects: string[]
  manageable_projects?: string[]
  team_projects?: string[]
  default_quota_mb?: number
  max_file_mb?: number
  user: {
    id: number | null
    username: string
    display_name: string
    role: string
    can_create_projects?: boolean
    must_change_password?: boolean
  } | null
  share: {
    id: number
    label: string
    scope_type: 'project' | 'thread' | 'review'
    project_slug: string
    scope_value: string
    permission: 'viewer' | 'commenter'
  } | null
  grants: GrantRecord[]
}

export interface UserRecord {
  id: number
  username: string
  display_name: string
  role: 'owner' | 'friend'
  can_create_projects: boolean
  active: boolean
  created_at: string
  owned_projects?: string[]
  storage_used_bytes?: number
  grants: GrantRecord[]
}

export interface DirectoryUser {
  id: number
  username: string
  display_name: string
  role: 'owner' | 'friend'
}

export interface AdminProjectRecord {
  slug: string
  name: string
  description: string
  owner_user_id: number | null
  owner_username: string
  owner_display_name: string
  storage_used_bytes: number
  storage_quota_mb: number
  review_count: number
  grant_count: number
  created_at: string
}

export interface ShareLinkRecord {
  id: number
  token: string
  label: string
  scope_type: 'project' | 'thread' | 'review'
  project_slug: string
  scope_value: string
  permission: 'viewer' | 'commenter'
  expires_at: string
  revoked: boolean
  use_count: number
  created_at: string
  share_path: string
}

export interface ApiKeyRecord {
  id: number
  name: string
  key_prefix: string
  project_slug?: string
  created_by?: number | null
  owner_username?: string
  owner_display_name?: string
  last_used_at: string
  revoked: boolean
  created_at: string
  /** '' = never expires */
  expires_at?: string
  expired?: boolean
  /** Not used (or never used) for 60+ days */
  unused?: boolean
}

export interface BackupStatus {
  ok: boolean
  reason: string
  name?: string
  started_at: string
  finished_at?: string
  files?: number
  files_linked?: number
  bytes_copied?: number
  removed?: string[]
  seconds?: number
  error?: string
}

export interface BackupOverview {
  enabled: boolean
  dir?: string
  hour?: number
  keep_daily?: number
  keep_weekly?: number
  running?: boolean
  last: BackupStatus | null
  backups: { name: string }[]
  total_bytes?: number
}

export interface CommunityFile {
  id: number
  kind: 'image' | 'video' | 'demo' | 'audio' | 'model' | 'doc' | 'code'
  filename: string
  width: number
  height: number
  size_bytes: number
  url: string
  thumb_url: string
  demo_url?: string
}

export interface CommunityComment {
  id: number
  body: string
  author_name: string
  author_username: string
  created_at: string
  can_delete: boolean
}

export interface CommunityPost {
  id: string
  title: string
  body: string
  game: string
  link_url: string
  author_user_id: number | null
  author_name: string
  author_username: string
  via_agent: string
  created_at: string
  updated_at: string
  files: CommunityFile[]
  kinds: string[]
  comment_count: number
  can_edit: boolean
  comments?: CommunityComment[]
}

export interface CommunityFeed {
  posts: CommunityPost[]
  has_more: boolean
  next_cursor?: string
  my_used_bytes: number
  my_quota_bytes: number | null
  max_file_mb: number
}

/** A review item (media, attachment or drawn redline) a game owner can post to the Community Hub. */
export interface ShareableMedia {
  id: number
  source: 'media' | 'redline'
  filename: string
  kind: string
  thumb_url: string
}

export interface CommunitySeed {
  title?: string
  game?: string
  body?: string
  reviewMedia?: ShareableMedia[]
  /** Keys (`media:<id>` / `redline:<id>`) ticked when the composer opens; default all. */
  selected?: string[]
}

export interface NotificationItem {
  id: number
  kind: 'mention' | 'reply' | 'new_review' | 'new_round' | 'friend_activity' | 'sent_to_agent'
  title: string
  body: string
  actor_name: string
  project_slug: string
  review_id: string
  target_type: string
  target_id: string
  created_at: string
  read: boolean
}

export interface NotificationPrefs {
  enabled: boolean
  kinds: { key: string; label: string; description: string; on: boolean }[]
}
