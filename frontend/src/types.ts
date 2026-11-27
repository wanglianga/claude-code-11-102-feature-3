export type Role =
  | 'DISPATCHER'
  | 'REVIEWER'
  | 'ADJUDICATOR'
  | 'PUBLICATION_REVIEWER'
  | 'CANDIDATE'

export interface SessionUser {
  id: number
  username: string
  display_name: string
  role: Role
  capabilities: string[]
}

export interface DemoAccount {
  username: string
  label?: string
  role?: string
  candidate_no?: string
}

export interface PointSpec {
  point_key: string
  title: string
  criteria: string
  max_score: string
  step: string
  estimated_minutes?: number
}

export interface PointState {
  point_key: string
  title: string
  max_score: string
  step: string
  criteria?: string
  estimated_minutes?: number
  status: string
  source: string | null
  mean_exact: string | null
  effective_score: string | null
  dispute_id: number | null
}

export interface TaskSummary {
  task_id: number
  task_no?: number
  slot: string
  mode: string
  point_key: string | null
  covered_points: string[]
  status: string
  status_label?: string
  reviewer_user_id?: number | null
  reviewer_name?: string | null
  estimated_minutes: number
  replaces_task_id?: number | null
  cancel_reason?: string | null
}

export interface ScriptRow {
  script_id: number
  script_ref: string
  subject: string
  rubric: string
  mode: string | null
  status: string
  status_label: string
  ready: boolean
  unresolved: string[]
}

export interface Estimate {
  mode: string
  mode_label: string
  task_count: number
  reviewer_slots: number
  completion_minutes: number
  per_task_minutes: number | Record<string, number>
  point_estimates: Record<string, number>
  point_titles?: Record<string, string>
  eligible_shortfalls: string[]
}

export interface ScriptDetail {
  script_id: number
  script_ref: string
  subject: string
  subject_id: number
  rubric: { id: number; name: string; diff_threshold: string; points: PointSpec[] }
  status: string
  state: { points: PointState[]; unresolved: string[]; ready: boolean }
  plan: { id: number; mode: string; estimate: Estimate } | null
  estimates: { whole: Estimate; split: Estimate } | null
  tasks: TaskSummary[]
  answer_excerpt: string
}

export interface ReviewerOption {
  user_id: number
  display_name: string
  person_id: number
  qualified_points: { subject_id: number; point_key: string }[]
  active_tasks: number
}

export interface AdjudicatorOption {
  user_id: number
  display_name: string
  role: string
  person_id: number
  qualified_points: string[]
}

export interface DisputeRow {
  dispute_id: number
  script_id: number
  script_ref: string
  point_key: string
  point_title: string | null
  status: string
  score_a: string
  score_b: string
  diff: string
  range_min: string
  range_max: string | null
  adjudicator_user_id: number | null
  created_at: string | null
}

export interface ReviewItemView extends PointSpec {
  excerpt: string
}

export interface TaskView {
  task_id: number
  status: string
  script_ref: string
  mode: string
  estimated_minutes: number
  items: ReviewItemView[]
  draft_items: { point_key: string; score: string | null; comment: string }[]
  submitted: boolean
  own_submission_status: string | null
  own_submission: { point_key: string; score: string; comment: string }[] | null
  peer_visibility: {
    point_key: string
    peer_visible: boolean
    peers: { anonymous_label: string; score: string; comment: string }[]
  }[]
  anonymous_labels: string[]
}

export interface PublicationOverviewRow {
  script_id: number
  script_ref: string
  ready: boolean
  unresolved: string[]
  publication: {
    id: number
    status: string
    exact_total: string
    published_score: number
    explanation: string
    approved_at: string | null
    invalidated_reason: string | null
  } | null
}

export interface Preview {
  script_id: number
  ready: boolean
  points?: PointState[]
  exact_total?: string
  published_score?: number
  rounding_note?: string
  snapshot_hash?: string
  unresolved?: string[]
  message?: string
  rule_change_notes?: RuleChangeNote[]
  release_note_suggestion?: string
  pending_rule_changes?: { change_id: number; point_key: string; change_code: string }[]
}

export interface RuleChangeNote {
  change_code: string | null
  change_id: number
  point_key: string
  status: string
  weight_change?: { old?: Record<string, string>; new?: Record<string, string> } | null
  old_exact_total: string | null
  recorded_new_exact_total: string | null
  current_exact_total: string | null
  release_note: string
}

export interface MappingOpinion {
  origin_item_id: number
  origin_submission_id: number
  task_id: number
  reviewer_user_id: number
  reviewer_name: string | null
  old_score: string
  old_findings: Record<string, boolean | number | null> | null
  comment: string
  has_detail: boolean
  mapping: { eligible: boolean; new_score: string | null; reason: string | null }
  retrial: { needed_new_tasks: number; independent_reviewer_required: boolean; note: string }
}

export interface PlanScript {
  script_id: number
  script_ref: string
  opinion_count: number
  opinions: MappingOpinion[]
  mapping_route: { new_scores: (string | null)[]; new_review_tasks: number; note: string }
  retrial_route: { new_review_tasks: number; note: string }
}

export interface MigrationItemView {
  migration_item_id: number
  origin_item_id: number
  origin_submission_id: number
  reviewer_name: string | null
  old_score: string
  old_findings: Record<string, boolean | number | null> | null
  has_detail: boolean
  mappable: boolean
  unmappable_reason: string | null
  mapping_score: string | null
  route: 'MAPPING' | 'RETRIAL'
  route_label: string
  state: string
  candidate_score: string | null
  candidate_submission_id: number | null
  retrial_task_id: number | null
  retrial_task_status: string | null
  block_reason: string | null
}

export interface CaseBoard {
  case_id: number
  script_id: number
  script_ref: string
  point_key: string
  status: string
  old_exact_total: string | null
  new_exact_total: string | null
  score_delta: string | null
  release_note: string | null
  point_state: PointState | null
  script_ready: boolean
  items: MigrationItemView[]
}

export interface TrialOpinionView {
  score: string
  findings: Record<string, boolean | number | null>
  comment: string
  created_at?: string | null
}

export interface TrialTaskView {
  trial_task_id: number
  script_id: number
  script_ref: string
  reviewer_user_id: number
  reviewer_name: string | null
  status: string
  opinion: TrialOpinionView | null
}

export interface TrialRoundView {
  round_id: number
  round_no: number
  status: string
  return_reason: string | null
  tasks: TrialTaskView[]
}

export interface RuleChangeDetail {
  id: number
  code: string
  title: string
  status: string
  status_label: string
  subject_id: number
  subject_name: string | null
  rubric_id: number
  point_key: string
  change_summary: string
  changed_conditions: string[]
  weight_change: { old?: Record<string, string>; new?: Record<string, string> } | null
  effective_scope: string
  scope_session_ids: number[]
  scope_scripts: { script_id: number; script_ref: string }[]
  old_rule: Record<string, any>
  new_rule: Record<string, any>
  mapping_spec: Record<string, any> | null
  mapping_approved: boolean
  trial_summary: string | null
  approval_note: string | null
  approved_at: string | null
  rounds: TrialRoundView[]
  plan_preview: {
    mapping_global_valid: boolean
    mapping_global_reason: string | null
    opinion_count: number
    mappable_count: number
    unmappable_count: number
    all_mapping_possible: boolean
    retrial_tasks_if_retrial_for_unmappable: number
    retrial_tasks_if_full_retrial: number
    scripts: PlanScript[]
  }
  cases: CaseBoard[]
}

export interface RuleChangeRow {
  id: number
  code: string
  title: string
  status: string
  status_label: string
  point_key: string
  subject_id: number
  scope_count: number
  case_count: number
  done_count: number
  mapping_approved: boolean
}

export interface SupervisorOptions {
  subjects: {
    id: number
    code: string
    name: string
    rubrics: {
      id: number
      code: string
      name: string
      diff_threshold: string
      points: { point_key: string; title: string; criteria: string; max_score: string; step: string }[]
    }[]
  }[]
  scripts: { script_id: number; script_ref: string; subject_id: number; rubric_id: number; point_keys: string[] }[]
  reviewers: { user_id: number; display_name: string }[]
}

export interface SupervisorBoard {
  changes: RuleChangeRow[]
  pending_count: number
  todos: {
    kind: string
    severity: string
    code: string
    change_id: number
    point_key: string
    message: string
    script_ref?: string
    case_id?: number
    script_id?: number
  }[]
}

export interface ReviewTrialTask {
  trial_task_id: number
  change_id: number
  change_code: string
  change_title: string
  script_id: number
  script_ref: string
  point_key: string
  status: string
  new_rule: { criteria?: string; max_score?: string; step?: string; weights?: Record<string, string> }
  answer_excerpt: string
  submitted_opinion: TrialOpinionView | null
}
