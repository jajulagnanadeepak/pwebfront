"use client"

import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query"

import {
  api,
  type AdminUser,
  type Analytics,
  type AuditPage,
  type BuildSettings,
  type Dashboard,
  type Deployment,
  type DeploymentDetail,
  type DeploymentStatus,
  type Detection,
  type Domain,
  type Environment,
  type GitHubBranch,
  type GitHubRepository,
  type GitHubStatus,
  type Hosting,
  type HostingInput,
  type Health,
  isActive,
  type LogPage,
  type Monitoring,
  type MonitoringWindow,
  type PlatformInfo,
  type PlatformStatus,
  type Project,
  type RepositoryInput,
  type User,
  type UserSession,
  type Variable,
  type WebhookSecret,
} from "@/lib/api"

const BUILD_POLL_MS = 3000
/** How often the hosting view refreshes while it is open, so the live status stays current. */
const HOSTING_POLL_MS = 4000
/** Refresh while a build is waiting or running, so its status changes show up by themselves. */
const pending = (status: DeploymentStatus | undefined) =>
  status !== undefined && (status === "queued" || isActive(status))
/** Refresh while a ready build's files are still being unpacked for serving. */
const publishing = (deployment: Deployment | undefined) =>
  deployment !== undefined &&
  (pending(deployment.status) || deployment.release_status === "pending")

export const keys = {
  me: ["me"],
  info: ["platform-info"],
  dashboard: ["dashboard"],
  projects: ["projects"],
  project: (slug: string) => ["projects", slug],
  variables: (slug: string) => ["projects", slug, "variables"],
  domains: (slug: string) => ["projects", slug, "domains"],
  hosting: (slug: string) => ["projects", slug, "hosting"],
  deployments: ["deployments"],
  deployment: (id: string) => ["deployments", id],
  analytics: ["analytics"],
  admin: ["admin"],
  github: ["github"],
} as const

const get =
  <T>(path: string) =>
  ({ signal }: { signal: AbortSignal }) =>
    api<T>(path, { signal })

const project = (slug: string) => `/projects/${encodeURIComponent(slug)}`

export const useMe = () => useQuery({ queryKey: keys.me, queryFn: get<User>("/users/me") })

export const usePlatformInfo = () =>
  useQuery({
    queryKey: keys.info,
    queryFn: get<PlatformInfo>("/platform/info"),
    staleTime: 5 * 60_000,
  })

export const useDashboard = () =>
  useQuery({ queryKey: keys.dashboard, queryFn: get<Dashboard>("/dashboard") })

export const useProjects = () =>
  useQuery({ queryKey: keys.projects, queryFn: get<Project[]>("/projects") })

export const useProject = (slug: string) =>
  useQuery({ queryKey: keys.project(slug), queryFn: get<Project>(project(slug)) })

export interface DeploymentFilters {
  project?: string
  status?: string
  environment?: string
  limit?: number
  offset?: number
}

export function useDeployments(filters: DeploymentFilters) {
  const params = new URLSearchParams()
  for (const [name, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "") params.set(name, String(value))
  }
  return useQuery({
    queryKey: [...keys.deployments, "list", params.toString()],
    queryFn: get<{ items: Deployment[]; total: number }>(`/deployments?${params}`),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) =>
      state.data?.items.some((item) => publishing(item)) ? BUILD_POLL_MS : false,
  })
}

export const useDeployment = (id: string) =>
  useQuery({
    queryKey: keys.deployment(id),
    queryFn: get<DeploymentDetail>(`/deployments/${encodeURIComponent(id)}`),
    refetchInterval: ({ state }) => (publishing(state.data) ? BUILD_POLL_MS : false),
  })

export const useHosting = (slug: string) =>
  useQuery({
    queryKey: keys.hosting(slug),
    queryFn: get<Hosting>(`${project(slug)}/hosting`),
    refetchInterval: HOSTING_POLL_MS,
  })

export const useBuildLogs = (id: string) =>
  useInfiniteQuery({
    queryKey: [...keys.deployment(id), "logs"],
    queryFn: ({ pageParam, signal }) =>
      api<LogPage>(`/deployments/${encodeURIComponent(id)}/logs?after=${pageParam}`, { signal }),
    initialPageParam: -1,
    getNextPageParam: (page) => page.next_after,
    refetchInterval: ({ state }) =>
      pending(state.data?.pages.at(-1)?.status) ? BUILD_POLL_MS : false,
  })

export const useVariables = (slug: string) =>
  useQuery({
    queryKey: keys.variables(slug),
    queryFn: get<Variable[]>(`${project(slug)}/variables`),
  })

export const useDomains = (slug: string) =>
  useQuery({ queryKey: keys.domains(slug), queryFn: get<Domain[]>(`${project(slug)}/domains`) })

export const useAnalytics = (days: string) =>
  useQuery({
    queryKey: [...keys.analytics, days],
    queryFn: get<Analytics>(`/analytics?days=${days}`),
    placeholderData: keepPreviousData,
  })

export const useGitHubStatus = () =>
  useQuery({ queryKey: [...keys.github, "status"], queryFn: get<GitHubStatus>("/github/status") })

export const useGitHubRepositories = (query: string, enabled: boolean) =>
  useQuery({
    queryKey: [...keys.github, "repositories", query],
    queryFn: get<{ items: GitHubRepository[]; total: number }>(
      `/github/repositories?query=${encodeURIComponent(query)}`,
    ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  })

export const useGitHubBranches = (fullName: string | null) =>
  useQuery({
    queryKey: [...keys.github, "branches", fullName],
    queryFn: get<GitHubBranch[]>(`/github/repositories/${fullName}/branches`),
    enabled: fullName !== null,
    staleTime: 60_000,
    retry: false,
  })

export const useDetect = () =>
  useMutation({
    mutationFn: (body: { url: string; branch: string | null; root_directory: string }) =>
      api<Detection>("/github/detect", { method: "POST", body }),
  })

export const useConnectGitHub = () =>
  useMutation({
    mutationFn: (next: string) =>
      api<{ authorize_url: string }>("/github/connect", { method: "POST", body: { next } }),
    onSuccess: ({ authorize_url }) => window.location.assign(authorize_url),
  })

export const useDisconnectGitHub = () =>
  useApiMutation(() => api<void>("/github/connection", { method: "DELETE" }), [keys.github])

export const useAdminStatus = () =>
  useQuery({ queryKey: [...keys.admin, "status"], queryFn: get<PlatformStatus>("/admin/status") })
export const useAdminUsers = () =>
  useQuery({ queryKey: [...keys.admin, "users"], queryFn: get<AdminUser[]>("/admin/users") })

export interface AuditFilters {
  action: string
  search: string
  offset: number
  limit: number
}

export function useAuditEvents(filters: AuditFilters) {
  const params = new URLSearchParams({
    limit: String(filters.limit),
    offset: String(filters.offset),
  })
  if (filters.action) params.set("action", filters.action)
  if (filters.search.trim()) params.set("search", filters.search.trim())
  return useQuery({
    queryKey: [...keys.admin, "audit", params.toString()],
    queryFn: get<AuditPage>(`/admin/audit?${params}`),
    placeholderData: keepPreviousData,
  })
}

/** Platform health for the sidebar: public, statuses only, refreshed every half minute. */
export const useHealth = () =>
  useQuery({
    queryKey: ["health"],
    queryFn: get<Health>("/health"),
    refetchInterval: 30_000,
    // 503 still carries the answer, but the client treats it as an error; keep the last one.
    retry: false,
  })

export const useMonitoring = (window: MonitoringWindow) =>
  useQuery({
    queryKey: [...keys.admin, "monitoring", window],
    queryFn: get<Monitoring>(`/admin/monitoring?window=${window}`),
    refetchInterval: 15_000,
    placeholderData: keepPreviousData,
  })

export const useSessions = () =>
  useQuery({
    queryKey: [...keys.me, "sessions"],
    queryFn: get<UserSession[]>("/users/me/sessions"),
  })

export const useEndSession = () =>
  useApiMutation(
    (id: string) => api<void>(`/users/me/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
    [[...keys.me, "sessions"]],
  )

/** A mutation that refreshes the given query keys once it succeeds. */
function useApiMutation<Input, Output>(
  run: (input: Input) => Promise<Output>,
  stale: readonly (readonly string[])[],
) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: run,
    onSuccess: () => Promise.all(stale.map((queryKey) => client.invalidateQueries({ queryKey }))),
  })
}

const PROJECT_DATA = [keys.projects, keys.dashboard, keys.deployments, keys.analytics]

export type ProjectInput = BuildSettings & { name: string }

export const useCreateProject = () =>
  useApiMutation(
    (body: ProjectInput & { repository: RepositoryInput | null }) =>
      api<Project>("/projects", { method: "POST", body }),
    PROJECT_DATA,
  )

export const useUpdateProject = (slug: string) =>
  useApiMutation(
    (body: ProjectInput) => api<Project>(project(slug), { method: "PUT", body }),
    PROJECT_DATA,
  )

export const useSetRepository = (slug: string) =>
  useApiMutation(
    (body: RepositoryInput) => api<Project>(`${project(slug)}/repository`, { method: "PUT", body }),
    [keys.projects, keys.dashboard],
  )

export const useRemoveRepository = (slug: string) =>
  useApiMutation(
    () => api<void>(`${project(slug)}/repository`, { method: "DELETE" }),
    [keys.projects, keys.dashboard],
  )

export const useCancelBuild = (id: string) =>
  useApiMutation(
    () => api<Deployment>(`/deployments/${id}/cancel`, { method: "POST" }),
    [keys.deployment(id), keys.deployments, keys.dashboard],
  )

export const useQueueDeployment = () =>
  useApiMutation(
    ({ slug, ...body }: { slug: string; environment: Environment; branch: string | null }) =>
      api<Deployment>(`${project(slug)}/deployments`, { method: "POST", body }),
    PROJECT_DATA,
  )

export const useCancelDeployment = () =>
  useApiMutation(
    (id: string) => api<Deployment>(`/deployments/${id}/cancel`, { method: "POST" }),
    PROJECT_DATA,
  )

// Hosting. Every change refreshes what shows what is served.

const HOSTING_DATA = (slug: string) => [keys.hosting(slug), ...PROJECT_DATA]

export const useActivate = (slug: string) =>
  useApiMutation(
    (id: string) => api<Deployment>(`/deployments/${id}/activate`, { method: "POST" }),
    HOSTING_DATA(slug),
  )

export const usePublish = (slug: string) =>
  useApiMutation(
    (id: string) => api<Deployment>(`/deployments/${id}/publish`, { method: "POST" }),
    HOSTING_DATA(slug),
  )

export const useUnpublish = (slug: string) =>
  useApiMutation(
    (id: string) => api<Deployment>(`/deployments/${id}/unpublish`, { method: "POST" }),
    HOSTING_DATA(slug),
  )

export const useDeleteArtifact = (slug: string) =>
  useApiMutation(
    (id: string) => api<void>(`/deployments/${id}/artifact`, { method: "DELETE" }),
    HOSTING_DATA(slug),
  )

export const useRedeploy = (slug: string) =>
  useApiMutation(
    (deploymentId: string | null) =>
      api<Deployment>(`${project(slug)}/redeploy`, {
        method: "POST",
        body: { deployment_id: deploymentId },
      }),
    HOSTING_DATA(slug),
  )

export const useTakeOffline = (slug: string) =>
  useApiMutation(
    () => api<Hosting>(`${project(slug)}/hosting/offline`, { method: "POST" }),
    HOSTING_DATA(slug),
  )

export const useUpdateHosting = (slug: string) =>
  useApiMutation(
    (body: HostingInput) => api<Hosting>(`${project(slug)}/hosting`, { method: "PATCH", body }),
    HOSTING_DATA(slug),
  )

export const useCreateWebhookSecret = (slug: string) =>
  useApiMutation(
    () => api<WebhookSecret>(`${project(slug)}/webhook/secret`, { method: "POST" }),
    HOSTING_DATA(slug),
  )

export const useRemoveWebhookSecret = (slug: string) =>
  useApiMutation(
    () => api<void>(`${project(slug)}/webhook/secret`, { method: "DELETE" }),
    HOSTING_DATA(slug),
  )

export const useCreateVariable = (slug: string) =>
  useApiMutation(
    (body: { key: string; value: string; environment: Environment }) =>
      api<Variable>(`${project(slug)}/variables`, { method: "POST", body }),
    [keys.variables(slug)],
  )

export const useUpdateVariable = (slug: string) =>
  useApiMutation(
    ({ id, value }: { id: string; value: string }) =>
      api<Variable>(`${project(slug)}/variables/${id}`, { method: "PUT", body: { value } }),
    [keys.variables(slug)],
  )

export const useDeleteVariable = (slug: string) =>
  useApiMutation(
    (id: string) => api<void>(`${project(slug)}/variables/${id}`, { method: "DELETE" }),
    [keys.variables(slug)],
  )

export const useAddDomain = (slug: string) =>
  useApiMutation(
    (hostname: string) =>
      api<Domain>(`${project(slug)}/domains`, { method: "POST", body: { hostname } }),
    [keys.domains(slug)],
  )

export const useVerifyDomain = (slug: string) =>
  useApiMutation(
    (id: string) => api<Domain>(`${project(slug)}/domains/${id}/verify`, { method: "POST" }),
    [keys.domains(slug)],
  )

export const useRemoveDomain = (slug: string) =>
  useApiMutation(
    (id: string) => api<void>(`${project(slug)}/domains/${id}`, { method: "DELETE" }),
    [keys.domains(slug)],
  )

export const useUpdateProfile = () =>
  useApiMutation(
    (full_name: string) => api<User>("/users/me", { method: "PATCH", body: { full_name } }),
    [keys.me],
  )

export const useChangePassword = () =>
  useApiMutation(
    (body: { current_password: string; new_password: string }) =>
      api<User>("/users/me/password", { method: "POST", body }),
    [],
  )

export const useRevokeSessions = () =>
  useApiMutation(
    () => api<User>("/users/me/revoke-sessions", { method: "POST" }),
    [[...keys.me, "sessions"]],
  )

export const useSetUserActive = () =>
  useApiMutation(
    ({ id, is_active }: { id: string; is_active: boolean }) =>
      api<User>(`/admin/users/${id}`, { method: "PATCH", body: { is_active } }),
    [keys.admin],
  )
