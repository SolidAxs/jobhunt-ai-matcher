import { AlertTriangle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { JobDetailModal } from "./components/JobDetailModal";
import { type AppTab, TopBar } from "./components/TopBar";
import { ConfigDebugPage } from "./pages/ConfigDebugPage";
import { ManualJobPage } from "./pages/ManualJobPage";
import { ResultsPage } from "./pages/ResultsPage";
import { SearchPage } from "./pages/SearchPage";
import { API_BASE_URL, ApiError, apiClient } from "./services/api";
import type {
  HealthResponse,
  JobOfferDetail,
  LLMProvidersResponse,
  LLMSelection,
} from "./types/api";

export default function App() {
  const [activeTab, setActiveTab] = useState<AppTab>("search");

  // System health & LLM providers
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [healthLoading, setHealthLoading] = useState(false);

  const [providersResponse, setProvidersResponse] =
    useState<LLMProvidersResponse | null>(null);
  const [globalLLM, setGlobalLLM] = useState<LLMSelection>({
    provider: "",
    model: "",
  });

  // Cross-tab navigation & Job Detail modal
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [selectedJob, setSelectedJob] = useState<JobOfferDetail | null>(null);
  const [resultsSearchRunFilter, setResultsSearchRunFilter] = useState<
    string | null
  >(null);
  const [resultsRefreshKey, setResultsRefreshKey] = useState(0);

  const refreshSystem = useCallback(async () => {
    setHealthLoading(true);
    setHealthError(null);
    try {
      const [healthData, providersData] = await Promise.all([
        apiClient.getHealth(),
        apiClient.getLLMProviders(),
      ]);
      setHealth(healthData);
      setProvidersResponse(providersData);

      setGlobalLLM((prev) => {
        const configured = providersData.providers.filter((p) => p.configured);
        if (
          prev.provider &&
          configured.some((p) => p.provider === prev.provider)
        ) {
          return prev;
        }
        const defaultConfigured = configured.find(
          (p) => p.provider === providersData.default_provider
        );
        const chosen = defaultConfigured ?? configured[0];
        return {
          provider: chosen ? chosen.provider : "",
          model: "",
        };
      });
    } catch (err) {
      setHealth(null);
      setHealthError(
        err instanceof ApiError
          ? err.detail
          : `No se pudo conectar con ${API_BASE_URL}.`
      );
    } finally {
      setHealthLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshSystem();
  }, [refreshSystem]);

  const handleViewRunJobs = (runId: string) => {
    setResultsSearchRunFilter(runId);
    setResultsRefreshKey((k) => k + 1);
    setActiveTab("results");
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <TopBar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        health={health}
        healthError={healthError}
        healthLoading={healthLoading}
        onRefreshSystem={() => void refreshSystem()}
        providersResponse={providersResponse}
        globalLLM={globalLLM}
        onChangeGlobalLLM={setGlobalLLM}
      />

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {healthError && (
          <div className="mb-5 flex items-start gap-2.5 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <div>
              <p className="font-semibold">
                Backend FastAPI no disponible en {API_BASE_URL}
              </p>
              <p className="mt-0.5 text-xs text-amber-800">
                {healthError} Inicia el servidor en Windows con{" "}
                <code className="rounded bg-amber-100 px-1.5 py-0.5 font-mono">
                  backend\.venv\Scripts\python.exe backend\run_dev.py
                </code>{" "}
                y presiona el botón de actualizar en la barra superior.
              </p>
            </div>
          </div>
        )}

        {activeTab === "search" && (
          <SearchPage
            providersResponse={providersResponse}
            globalLLM={globalLLM}
            onViewRunJobs={handleViewRunJobs}
          />
        )}

        {activeTab === "manual" && (
          <ManualJobPage
            providersResponse={providersResponse}
            globalLLM={globalLLM}
            onJobCreated={(createdJob) => {
              setSelectedJob(createdJob);
              setResultsRefreshKey((k) => k + 1);
            }}
            onOpenJobDetail={(job) => {
              setSelectedJob(job);
              setSelectedJobId(job.id);
            }}
          />
        )}

        {activeTab === "results" && (
          <ResultsPage
            searchRunIdFilter={resultsSearchRunFilter}
            onClearSearchRunFilter={() => setResultsSearchRunFilter(null)}
            refreshKey={resultsRefreshKey}
            onSelectJob={(jobId) => {
              setSelectedJob((prev) => (prev?.id === jobId ? prev : null));
              setSelectedJobId(jobId);
            }}
          />
        )}

        {activeTab === "config" && <ConfigDebugPage />}
      </main>

      {selectedJobId && (
        <JobDetailModal
          key={`${selectedJobId}:${selectedJob?.id === selectedJobId ? selectedJob.updated_at : ""}`}
          jobId={selectedJobId}
          initialDetail={selectedJob?.id === selectedJobId ? selectedJob : null}
          providersResponse={providersResponse}
          globalLLM={globalLLM}
          onClose={() => {
            setSelectedJobId(null);
            setSelectedJob(null);
          }}
          onJobUpdated={() => setResultsRefreshKey((k) => k + 1)}
        />
      )}
    </div>
  );
}
