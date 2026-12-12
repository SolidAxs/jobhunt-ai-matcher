import type {
  CVConfigResponse,
  CVConfigUpdateRequest,
  DebugArtifactListResponse,
  GenerateDocumentsRequest,
  GenerationBundleResponse,
  HealthResponse,
  IndeedCDPStatusResponse,
  JobListFilters,
  JobListResponse,
  JobMatchDetail,
  JobOfferDetail,
  JobOfferListItem,
  LLMProvidersResponse,
  ManualJobRequest,
  RematchRequest,
  SearchRunAcceptedResponse,
  SearchRunDetail,
  SearchRunListResponse,
  SearchRunRequest,
  SynonymsResponse,
  SynonymsUpdateRequest,
  TrackingStatusUpdate,
} from "../types/api";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function formatFastApiErrorDetail(payload: unknown, fallbackStatusText: string): string {
  if (!payload || typeof payload !== "object") {
    return fallbackStatusText || "Error inesperado comunicándose con el backend.";
  }
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (item && typeof item === "object") {
          const loc = Array.isArray((item as { loc?: unknown }).loc)
            ? ((item as { loc: unknown[] }).loc.join("."))
            : "";
          const msg = String((item as { msg?: unknown }).msg ?? "");
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .filter(Boolean);
    if (messages.length > 0) {
      return messages.join(" | ");
    }
  }
  return fallbackStatusText || "Error inesperado comunicándose con el backend.";
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      `No se pudo conectar con el backend en ${API_BASE_URL}. Verifica que FastAPI esté ejecutándose.`
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") ?? "";
  let parsedBody: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }
  } else {
    const text = await response.text().catch(() => "");
    parsedBody = text ? { detail: text } : null;
  }

  if (!response.ok) {
    throw new ApiError(
      response.status,
      formatFastApiErrorDetail(parsedBody, `HTTP ${response.status} ${response.statusText}`)
    );
  }

  return parsedBody as T;
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      qs.set(key, String(value));
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

export const apiClient = {
  // Health & LLM
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/api/v1/health");
  },

  getLLMProviders(): Promise<LLMProvidersResponse> {
    return requestJson<LLMProvidersResponse>("/api/v1/llm/providers");
  },

  // Config
  getCVConfig(): Promise<CVConfigResponse> {
    return requestJson<CVConfigResponse>("/api/v1/config/cv");
  },

  updateCVConfig(payload: CVConfigUpdateRequest): Promise<CVConfigResponse> {
    return requestJson<CVConfigResponse>("/api/v1/config/cv", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  getSynonymsConfig(): Promise<SynonymsResponse> {
    return requestJson<SynonymsResponse>("/api/v1/config/synonyms");
  },

  updateSynonymsConfig(payload: SynonymsUpdateRequest): Promise<SynonymsResponse> {
    return requestJson<SynonymsResponse>("/api/v1/config/synonyms", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  // Jobs
  createManualJob(payload: ManualJobRequest): Promise<JobOfferDetail> {
    return requestJson<JobOfferDetail>("/api/v1/jobs/manual", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listJobs(filters: JobListFilters = {}): Promise<JobListResponse> {
    const query = buildQuery({
      min_score: filters.min_score,
      modality: filters.modality,
      language: filters.language,
      portal: filters.portal,
      tracking_status: filters.tracking_status,
      search_run_id: filters.search_run_id,
      q: filters.q?.trim(),
      sort_by: filters.sort_by,
    });
    return requestJson<JobListResponse>(`/api/v1/jobs${query}`);
  },

  getJobDetail(jobId: string): Promise<JobOfferDetail> {
    return requestJson<JobOfferDetail>(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
  },

  rematchJob(jobId: string, payload: RematchRequest): Promise<JobMatchDetail> {
    return requestJson<JobMatchDetail>(`/api/v1/jobs/${encodeURIComponent(jobId)}/rematch`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateJobStatus(jobId: string, payload: TrackingStatusUpdate): Promise<JobOfferListItem> {
    return requestJson<JobOfferListItem>(`/api/v1/jobs/${encodeURIComponent(jobId)}/status`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  deleteJob(jobId: string): Promise<void> {
    return requestJson<void>(`/api/v1/jobs/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
    });
  },

  // Documents
  generateDocuments(
    jobId: string,
    payload: GenerateDocumentsRequest
  ): Promise<GenerationBundleResponse> {
    return requestJson<GenerationBundleResponse>(
      `/api/v1/jobs/${encodeURIComponent(jobId)}/generate`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    );
  },

  getDocumentDownloadUrl(jobId: string, docId: string): string {
    return `${API_BASE_URL}/api/v1/jobs/${encodeURIComponent(jobId)}/documents/${encodeURIComponent(docId)}/download`;
  },

  getDocumentsZipUrl(jobId: string): string {
    return `${API_BASE_URL}/api/v1/jobs/${encodeURIComponent(jobId)}/documents/zip`;
  },

  // Search Runs
  createSearchRun(payload: SearchRunRequest): Promise<SearchRunAcceptedResponse> {
    return requestJson<SearchRunAcceptedResponse>("/api/v1/search/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listSearchRuns(limit = 20): Promise<SearchRunListResponse> {
    return requestJson<SearchRunListResponse>(`/api/v1/search/runs${buildQuery({ limit })}`);
  },

  getSearchRunDetail(runId: string): Promise<SearchRunDetail> {
    return requestJson<SearchRunDetail>(`/api/v1/search/runs/${encodeURIComponent(runId)}`);
  },

  getIndeedCDPStatus(): Promise<IndeedCDPStatusResponse> {
    return requestJson<IndeedCDPStatusResponse>("/api/v1/search/indeed-cdp/status");
  },

  // Debug Artifacts
  listDebugArtifacts(searchRunId?: string): Promise<DebugArtifactListResponse> {
    return requestJson<DebugArtifactListResponse>(
      `/api/v1/debug/artifacts${buildQuery({ search_run_id: searchRunId })}`
    );
  },

  getDebugArtifactScreenshotUrl(artifactId: string): string {
    return `${API_BASE_URL}/api/v1/debug/artifacts/${encodeURIComponent(artifactId)}/screenshot`;
  },
};
