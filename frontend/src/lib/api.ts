/** Typed client for the PWeb API. The shapes mirror backend/app/schemas/api.py. */

export type DeploymentStatus =
  "queued" | "cloning" | "installing" | "building" | "packaging" | "ready" | "failed" | "cancelled"
export type Environment = "production" | "preview"
export type DeploymentTrigger = "manual" | "redeploy" | "webhook" | "local"
/** Whether a ready build's files are unpacked where the web server can serve them. */
export type ReleaseStatus = "pending" | "available" | "failed" | "removed"
export type BuildStep = "setup" | "clone" | "detect" | "install" | "build" | "package"

/** A worker holds a deployment in one of these. */
export const ACTIVE_STATUSES: readonly DeploymentStatus[] = [
  "cloning",
  "installing",
  "building",
  "packaging",
]
export const isActive = (status: DeploymentStatus) => ACTIVE_STATUSES.includes(status)
export const isFinished = (status: DeploymentStatus) =>
  status === "ready" || status === "failed" || status === "cancelled"

export interface User {
  id: string
  email: string
  full_name: string
  role: "admin" | "member"
  is_active: boolean
  last_login_at: string | null
  created_at: string
}

export interface Repository {
  provider: "github" | "gitlab" | "bitbucket" | "other"
  url: string
  default_branch: string
  root_directory: string
  full_name: string | null
  is_private: boolean
  github_app_access: boolean
  updated_at: string
}

export interface DeploymentRef {
  id: string
  number: number
  status: DeploymentStatus
  environment: Environment
  created_at: string
  duration_seconds: number | null
}

export interface BuildSettings {
  framework: string
  install_command: string | null
  build_command: string | null
  /** With framework "auto", null means "detect it". */
  output_directory: string | null
  node_version: string | null
}

export interface Project extends BuildSettings {
  id: string
  name: string
  slug: string
  is_fixture: boolean
  created_at: string
  updated_at: string
  repository: Repository | null
  default_hostname: string
  subdomain: string
  /** Where visitors open the live deployment. */
  production_url: string
  production_http_url: string
  auto_publish: boolean
  spa_fallback: boolean
  auto_deploy: boolean
  is_live: boolean
  live_deployment: DeploymentRef | null
  recent_builds: DeploymentRef[]
}

export type RepositoryInput = Pick<Repository, "url" | "default_branch" | "root_directory">

export interface ProjectRef {
  id: string
  name: string
  slug: string
  is_fixture: boolean
}

export interface Deployment extends DeploymentRef {
  project: ProjectRef
  branch: string
  commit_sha: string | null
  commit_message: string | null
  commit_author: string | null
  error_message: string | null
  /** The step a failed build stopped in. */
  failed_step?: BuildStep | null
  is_live: boolean
  started_at: string | null
  finished_at: string | null
  attempt: number
  cancel_requested: boolean
  trigger: DeploymentTrigger
  release_status: ReleaseStatus | null
  release_error: string | null
  /** Served at its own deployment address. */
  is_published: boolean
  published_at: string | null
  /** When it last went live. */
  activated_at: string | null
  /** Its own address, while published. */
  url: string | null
}

export interface Artifact {
  id: string
  kind: "static_bundle" | "container_image"
  size_bytes: number
  content_bytes: number
  file_count: number
  sha256: string
  created_at: string
}

export type PlanSource = "detected" | "project" | "none"

/** What the worker decided to run, and where each value came from. */
export interface BuildPlan {
  framework: string
  framework_label: string
  package_manager: string | null
  install_command: string | null
  install_directory: string
  build_command: string | null
  output_directory: string
  node_version: string
  root_directory: string
  sources: Partial<
    Record<"install_command" | "build_command" | "output_directory" | "node_version", PlanSource>
  >
  warnings: string[]
  unsupported: string | null
}

export interface DeploymentDetail extends Deployment {
  artifacts: Artifact[]
  log_line_count: number
  build_plan: BuildPlan | null
}

export interface LogLine {
  sequence: number
  stream: "stdout" | "stderr" | "system"
  step: BuildStep | null
  message: string
  created_at: string
}

export interface LogPage {
  lines: LogLine[]
  next_after: number | null
  status: DeploymentStatus
}

export interface Variable {
  id: string
  key: string
  environment: Environment
  created_at: string
  updated_at: string
}

export interface Domain {
  id: string
  hostname: string
  status: "pending" | "verified"
  record_name: string
  record_value: string
  last_checked_at: string | null
  last_error: string | null
  verified_at: string | null
  created_at: string
}

export interface Route {
  hostname: string
  url: string
  http_url: string
  kind: "production" | "domain" | "deployment"
  deployment_id: string
  deployment_number: number
}

export interface Hosting {
  subdomain: string
  production_hostname: string
  production_url: string
  production_http_url: string
  live: Deployment | null
  auto_publish: boolean
  spa_fallback: boolean
  webhook: {
    enabled: boolean
    has_secret: boolean
    url: string
    branch: string | null
    app_webhooks: boolean
  }
  routes: Route[]
  history: Activity[]
  /** A hosting agent reported in the last minute. */
  agent_available: boolean
  https: boolean
  /** Addresses only resolve on this computer. */
  local: boolean
}

export interface HostingInput {
  subdomain?: string
  auto_publish?: boolean
  spa_fallback?: boolean
  auto_deploy?: boolean
}

export interface WebhookSecret {
  url: string
  secret: string
  content_type: string
  events: string[]
}

export interface Activity {
  id: number
  action: string
  summary: string
  created_at: string
}

export interface Dashboard {
  stats: {
    total_projects: number
    successful_deployments: number
    failed_deployments: number
    running_websites: number
    fixture_projects: number
  }
  recent_deployments: Deployment[]
  activity: Activity[]
}

export interface DailyBuilds {
  day: string
  succeeded: number
  failed: number
}

export interface Analytics {
  days: number
  succeeded: number
  failed: number
  success_rate: number | null
  median_seconds: number | null
  daily: DailyBuilds[]
  projects: {
    project: ProjectRef
    succeeded: number
    failed: number
    median_seconds: number | null
  }[]
}

export interface FrameworkPreset {
  id: string
  name: string
  install_command: string | null
  build_command: string | null
  output_directory: string | null
}

export interface PlatformInfo {
  version: string
  registration_open: boolean
  needs_first_account: boolean
  build_engine_available: boolean
  github_configured: boolean
  sites_domain: string
  hosting_available: boolean
  frameworks: FrameworkPreset[]
}

export interface BuildWorker {
  id: string
  hostname: string
  version: string
  concurrency: number
  running: number
  last_seen_at: string
  created_at: string
}

export interface HostingAgent {
  id: string
  hostname: string
  version: string
  last_seen_at: string
  routes: number
  releases: number
  last_error: string | null
}

export interface PlatformStatus {
  environment: string
  database_version: string
  schema_revision: string | null
  session_hours: number
  cookie_secure: boolean
  registration_open: boolean
  allowed_origins: string[]
  sites_domain: string
  encryption_key_id: string
  variables_on_old_keys: number
  github_configured: boolean
  workers: BuildWorker[]
  hosting_agents: HostingAgent[]
  live_sites: number
  queued_deployments: number
  active_builds: number
  build_limits: {
    memory_mb: number
    cpus: number
    pids: number
    disk_mb: number
    timeout_seconds: number
    network_during_build: boolean
    max_output_mb: number
  }
}

export interface AdminUser extends User {
  project_count: number
}

export interface AuditEvent extends Activity {
  user_email: string | null
  project_name?: string | null
  ip_address?: string | null
}

export interface AuditPage {
  items: AuditEvent[]
  total: number
}

export interface UserSession {
  id: string
  created_at: string
  last_seen_at: string
  expires_at: string
  ip_address: string | null
  user_agent: string | null
  current: boolean
}

export type CheckStatus = "ok" | "warning" | "error"

export interface HealthCheck {
  name: string
  status: CheckStatus
  detail: string | null
  latency_ms: number | null
}

export interface Health {
  status: "ok" | "degraded" | "down"
  version: string
  checked_at: string
  checks: HealthCheck[]
}

export interface Container {
  name: string | null
  service: string | null
  image: string | null
  state: string | null
  health: string | null
  status: string | null
  cpu_percent: number | null
  memory_bytes: number | null
  memory_limit_bytes: number | null
  pids: number | null
}

export interface HostReport {
  worker_id: string
  reported_at: string
  compose_project: string | null
  engine: Record<string, string | number | null>
  build_containers: number
  containers: Container[]
}

export interface BuildPeriod {
  start: string
  succeeded: number
  failed: number
  cancelled: number
}

export interface BuildFailure {
  id: string
  number: number
  project: ProjectRef
  error_message: string | null
  failed_step: BuildStep | null
  finished_at: string | null
}

export interface BuildMetrics {
  window_hours: number
  finished: number
  succeeded: number
  failed: number
  cancelled: number
  success_rate: number | null
  queued: number
  active: number
  duration_p50: number | null
  duration_p95: number | null
  duration_max: number | null
  queue_wait_p50: number | null
  queue_wait_p95: number | null
  failures_by_step: { step: BuildStep | null; count: number }[]
  by_trigger: Record<string, number>
  series: BuildPeriod[]
  recent_failures: BuildFailure[]
}

export interface Storage {
  artifacts: number
  artifact_bytes: number
  content_bytes: number
  releases_available: number
  live_sites: number
  database_bytes: number
  log_lines: number
  open_sessions: number
}

export interface Monitoring {
  health: Health
  builds: BuildMetrics
  storage: Storage
  host: HostReport | null
  workers: BuildWorker[]
  hosting_agents: HostingAgent[]
  routes: { route: string; requests: number; mean_ms: number }[]
}

export type MonitoringWindow = "24h" | "7d" | "30d"

export interface GitHubStatus {
  configured: boolean
  connected: boolean
  login: string | null
  install_url: string | null
}

export interface GitHubRepository {
  id: number
  full_name: string
  name: string
  owner: string
  private: boolean
  default_branch: string
  url: string
  description: string
  pushed_at: string | null
  installation_id: number | null
}

export interface GitHubBranch {
  name: string
  sha: string
  protected: boolean
}

export interface Commit {
  sha: string
  message: string
  author: string | null
  committed_at: string | null
  url: string | null
}

export interface Detection {
  framework: string
  framework_label: string
  package_manager: string | null
  install_command: string | null
  build_command: string | null
  output_directory: string
  node_version: string
  warnings: string[]
  unsupported: string | null
  commit: Commit | null
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message)
    this.name = "ApiError"
  }
}

export async function api<T>(
  path: string,
  options: { method?: string; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? "GET",
      headers: options.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    })
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw new ApiError(0, "unreachable", "Could not reach the server. Check that it is running.")
  }
  if (response.status === 204) return undefined as T

  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const error = data?.error
    throw new ApiError(
      response.status,
      error?.code ?? "unavailable",
      error?.message ?? "The API is not responding. Check that the backend is running.",
      error?.fields,
    )
  }
  return data as T
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong."
}
