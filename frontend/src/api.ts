export type Page<T> = { items: T[]; next_cursor: string | null }
export type User = { id: string; display_name: string; is_instance_operator: boolean }
export type Session =
  | { authenticated: false; login_enabled: boolean }
  | { authenticated: true; login_enabled: true; csrf_token: string; expires_at: string; user: User }
export type Role = 'viewer' | 'qa_author' | 'qa_reviewer' | 'project_admin'
export type Project = { id: string; slug: string; name: string; role: Role | null }
export type Group = { id: string; key: string; name: string; archived: boolean }
export type TestCase = {
  id: string; key: string; project_id: string; description: string; priority: string; category: string
  latest_revision_id: string; approved_revision_id: string | null; feature_id: string
  archived: boolean; review_state: string
}
export type CaseRevision = {
  id: string; case_id: string; feature_id: string; description: string; preconditions: string
  expected_result: string; priority: string; category: string; origin: string; revision_number: number
  steps: { position: number; instruction: string; expected_result: string | null }[]
  source_quote?: string | null; criterion_ids: string[]
}
export type Review = {
  id: string; target_id: string; target_type: string; state: string
  requested_by: string; decided_at: string | null; rationale: string | null
}
export type Run = {
  id: string; environment_revision_id: string; state: string; queued_at: string
  started_at: string | null; finished_at: string | null; requested_by: string; counts: Record<string, number>
}
export type Dashboard = {
  role: Role; active_cases: number; approved_cases: number; pending_reviews: number
  run_total: number; recent_runs: Run[]
}
export type Environment = { id: string; name: string; slug: string; enabled: boolean; target: string; browser: string }
export type Binding = { id: string; binding_version: number; review_state: string; steps: object[] }
export type RunItem = {
  id: string; case_id: string; case_revision_id: string; binding_id: string; priority: string
  status: string; reason: string | null; attempt_id: string | null
}
export type Summary = {
  state: string; counts: Record<string, number>; pass_rate: number | null; failure_rate: number | null
  required_coverage: number | null; exercised_coverage: number | null; critical_failures: RunItem[]
}
export type Artifact = { id: string; kind: string; byte_size: number; content_url: string }
export type Attempt = {
  id: string; status: string; duration_ms: number; error_code: string | null; detail: string | null
  steps: { position: number; action: string; status: string; duration_ms: number; detail: string | null }[]
  artifacts: Artifact[]
}
export type Citation = { id: string; source_title: string; version: number; anchor: string; excerpt: string }
export type Requirement = { id: string; key: string; title: string; latest_revision_id: string }
export type Criterion = { id: string; key: string; description: string }
export type RequirementRevision = {
  id: string; requirement_id: string; revision_number: number; title: string; text: string
  acceptance_criteria: Criterion[]
}
export type Workflow = {
  id: string; requirement_id: string; requirement_revision_id: string; state: string
  pause_id: string | null; error_code: string | null
  analyses: { requirement_revision_id: string; questions: { question: string; blocking: boolean; source_quote: string }[]
    citations: Citation[] }[]
  drafts: { case_id: string; case_revision_id: string; review_id: string | null; review_state: string }[]
}
export type Source = {
  id: string; title: string; kind: string; active_version: number | null; retired: boolean
  revisions: { id: string; version: number; state: string; error_code: string | null }[]
}
export type Finding = {
  id: string; state: string; version: number; citations: Citation[]
  result: { category: string; rationale: string; verification: string; evidence_ids: string[] } | null
  review: { decision: string; category: string | null; note: string } | null
}
export type Report = {
  id: string; run_id: string; version: number; state: string; error_code: string | null
  snapshot: { generated_at: string; summary: Summary; recommendations: { case_key: string; action: string }[] } | null
}
export type Export = { id: string; format: string; state: string; content_url: string; byte_size: number | null }
export type JiraDraft = { id: string; attempt_id: string; latest_revision_id: string; summary: string }
export type Submission = { id: string; state: string; issue_key: string | null; issue_url: string | null; error_code: string | null }
export type ImportBatch = { id: string; file_name: string; state: string; row_count: number; error_count: number }
export type ImportRow = { row_number: number; draft: { key?: string } | null; errors: { field: string; code: string }[]; proposed_action: string }

let csrfToken: string | undefined

export function installSession(session: Session) {
  csrfToken = session.authenticated ? session.csrf_token : undefined
}

type Options = { method?: string; body?: FormData | object; version?: string | null; idempotent?: boolean }

async function response(path: string, options: Options = {}) {
  const method = options.method ?? 'GET'
  const headers = new Headers({ Accept: 'application/json' })
  let body: BodyInit | undefined
  if (options.body instanceof FormData) body = options.body
  else if (options.body) {
    body = JSON.stringify(options.body)
    headers.set('Content-Type', 'application/json')
  }
  if (method !== 'GET' && csrfToken) headers.set('X-CSRF-Token', csrfToken)
  if (options.version) headers.set('If-Match', options.version)
  if (options.idempotent) headers.set('Idempotency-Key', crypto.randomUUID())
  const result = await fetch(path, { method, headers, body, credentials: 'same-origin' })
  if (!result.ok) {
    let details: { detail?: string; errors?: { path: (string | number)[] }[] } = {}
    try { details = await result.json() } catch { details = {} }
    const fields = details.errors?.map(item => item.path.filter(part => part !== 'body').join('.')).filter(Boolean)
    const message = details.detail ?? `The request returned HTTP ${result.status}.`
    if (result.status === 401 && csrfToken) window.dispatchEvent(new Event('qa-session-expired'))
    throw new Error(fields?.length ? `${message} (${fields.join(', ')})` : message)
  }
  return result
}

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const result = await response(path, options)
  return result.status === 204 ? undefined as T : result.json() as Promise<T>
}

export async function versioned<T>(path: string) {
  const result = await response(path)
  return { data: await result.json() as T, etag: result.headers.get('ETag') }
}

export async function items<T>(path: string, maxPages = 5) {
  const collected: T[] = []
  let cursor: string | null = null
  for (let page = 0; page < maxPages; page++) {
    const url = new URL(path, window.location.origin)
    if (!url.searchParams.has('limit')) url.searchParams.set('limit', '100')
    if (cursor) url.searchParams.set('cursor', cursor)
    const collection: Page<T> = await api<Page<T>>(url.pathname + url.search)
    collected.push(...collection.items)
    cursor = collection.next_cursor
    if (!cursor) break
  }
  return collected
}

export async function download(path: string, name: string) {
  const result = await response(path)
  const url = URL.createObjectURL(await result.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = name
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const apiPrefix = '/api/v1'
export const projectPath = (id: string) => `${apiPrefix}/projects/${id}`
export const canEdit = (role: Role | null) => role !== null && role !== 'viewer'
export const canReview = (role: Role | null) => role === 'qa_reviewer' || role === 'project_admin'
