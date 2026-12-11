import {
  AlertCircle,
  ExternalLink,
  FileText,
  Filter,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  LanguageBadge,
  ModalityBadge,
  PortalBadge,
  ScoreBadge,
} from "../components/Badges";
import { ApiError, apiClient } from "../services/api";
import type {
  JobLanguageType,
  JobOfferListItem,
  JobSortBy,
  ModalityType,
  PortalType,
  TrackingStatus,
} from "../types/api";

interface ResultsPageProps {
  searchRunIdFilter: string | null;
  onClearSearchRunFilter: () => void;
  refreshKey: number;
  onSelectJob: (jobId: string) => void;
}

export function ResultsPage({
  searchRunIdFilter,
  onClearSearchRunFilter,
  refreshKey,
  onSelectJob,
}: ResultsPageProps) {
  const [jobs, setJobs] = useState<JobOfferListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [q, setQ] = useState("");
  const [minScore, setMinScore] = useState<string>("");
  const [portal, setPortal] = useState<PortalType | "">("");
  const [modality, setModality] = useState<ModalityType | "">("");
  const [language, setLanguage] = useState<JobLanguageType | "">("");
  const [trackingStatus, setTrackingStatus] = useState<TrackingStatus | "">("");
  const [sortBy, setSortBy] = useState<JobSortBy>("match_score");

  // Per-row busy state
  const [busyJobId, setBusyJobId] = useState<string | null>(null);

  const loadJobs = async () => {
    setLoading(true);
    setError(null);
    try {
      const parsedMinScore =
        minScore.trim() !== "" ? Math.min(100, Math.max(0, Number(minScore))) : undefined;
      const resp = await apiClient.listJobs({
        q: q.trim() || undefined,
        min_score: Number.isNaN(parsedMinScore) ? undefined : parsedMinScore,
        portal: portal || undefined,
        modality: modality || undefined,
        language: language || undefined,
        tracking_status: trackingStatus || undefined,
        search_run_id: searchRunIdFilter || undefined,
        sort_by: sortBy,
      });
      setJobs(resp.items);
      setTotal(resp.total);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "Error cargando el listado de vacantes."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadJobs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [portal, modality, language, trackingStatus, sortBy, searchRunIdFilter, refreshKey]);

  const handleQuickStatusChange = async (
    job: JobOfferListItem,
    nextStatus: TrackingStatus
  ) => {
    setBusyJobId(job.id);
    setError(null);
    try {
      const updated = await apiClient.updateJobStatus(job.id, {
        tracking_status: nextStatus,
        user_notes: job.user_notes,
      });
      setJobs((prev) => prev.map((item) => (item.id === job.id ? updated : item)));
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "No se pudo actualizar el estado de seguimiento."
      );
    } finally {
      setBusyJobId(null);
    }
  };

  const handleDelete = async (job: JobOfferListItem) => {
    const ok = window.confirm(
      `¿Eliminar la vacante "${job.title}" (${job.company}) de SQLite?`
    );
    if (!ok) return;
    setBusyJobId(job.id);
    setError(null);
    try {
      await apiClient.deleteJob(job.id);
      setJobs((prev) => prev.filter((item) => item.id !== job.id));
      setTotal((prev) => Math.max(0, prev - 1));
    } catch (err) {
      setError(
        err instanceof ApiError ? err.detail : "No se pudo eliminar la vacante."
      );
    } finally {
      setBusyJobId(null);
    }
  };

  const handleResetFilters = () => {
    setQ("");
    setMinScore("");
    setPortal("");
    setModality("");
    setLanguage("");
    setTrackingStatus("");
    setSortBy("match_score");
    if (searchRunIdFilter) onClearSearchRunFilter();
  };

  return (
    <div className="space-y-4">
      {/* Barra de filtros */}
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
          <div className="flex flex-wrap items-center gap-2">
            <Filter className="h-4 w-4 text-[#1B365D]" />
            <h2 className="text-sm font-bold uppercase tracking-wide text-[#1B365D]">
              Resultados y Seguimiento ({total})
            </h2>
            {searchRunIdFilter && (
              <span className="inline-flex items-center gap-1 rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-800">
                Corrida: {searchRunIdFilter.slice(0, 8)}
                <button
                  type="button"
                  onClick={onClearSearchRunFilter}
                  className="rounded-full p-0.5 hover:bg-blue-200/60"
                  title="Quitar filtro de corrida"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleResetFilters}
              className="text-xs font-medium text-slate-500 hover:text-slate-800"
            >
              Limpiar filtros
            </button>
            <button
              type="button"
              onClick={() => void loadJobs()}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Actualizar
            </button>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void loadJobs();
          }}
          className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-7"
        >
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Buscar título, empresa o texto..."
              className="w-full rounded-md border border-slate-300 py-1.5 pr-2.5 pl-8 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
            />
          </div>

          <input
            type="number"
            min={0}
            max={100}
            value={minScore}
            onChange={(e) => setMinScore(e.target.value)}
            onBlur={() => void loadJobs()}
            placeholder="Score mín. (0-100)"
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
          />

          <select
            value={portal}
            onChange={(e) => setPortal(e.target.value as PortalType | "")}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
          >
            <option value="">Todos los portales</option>
            <option value="occ">OCCMundial</option>
            <option value="computrabajo">Computrabajo</option>
            <option value="talenteca">Talenteca</option>
            <option value="indeed">Indeed MX</option>
            <option value="manual">Manual</option>
          </select>

          <select
            value={modality}
            onChange={(e) => setModality(e.target.value as ModalityType | "")}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
          >
            <option value="">Todas modalidades</option>
            <option value="remoto">Remoto</option>
            <option value="hibrido">Híbrido</option>
            <option value="presencial">Presencial</option>
            <option value="no_especificado">No especificado</option>
          </select>

          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value as JobLanguageType | "")}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
          >
            <option value="">Todos idiomas</option>
            <option value="es">Español</option>
            <option value="en">Inglés</option>
            <option value="bilingue">Bilingüe</option>
          </select>

          <div className="flex gap-2">
            <select
              value={trackingStatus}
              onChange={(e) =>
                setTrackingStatus(e.target.value as TrackingStatus | "")
              }
              className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
            >
              <option value="">Todo estado</option>
              <option value="pendiente">Pendiente</option>
              <option value="postulado">Postulado</option>
              <option value="descartado">Descartado</option>
            </select>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as JobSortBy)}
              title="Ordenar resultados"
              className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
            >
              <option value="match_score">Por Match</option>
              <option value="created_at">Más recientes</option>
            </select>
          </div>
        </form>
      </section>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Tabla de resultados */}
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xs">
        {loading && jobs.length === 0 ? (
          <div className="flex items-center justify-center py-14 text-sm text-slate-500">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            Cargando vacantes...
          </div>
        ) : jobs.length === 0 ? (
          <div className="py-14 text-center text-sm text-slate-500">
            No se encontraron vacantes con los filtros seleccionados.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                  <th className="px-4 py-3 font-semibold">Match</th>
                  <th className="px-4 py-3 font-semibold">Vacante / Empresa</th>
                  <th className="px-3 py-3 font-semibold">Portal</th>
                  <th className="px-3 py-3 font-semibold">Modalidad y Evidencia</th>
                  <th className="px-3 py-3 font-semibold">Idioma</th>
                  <th className="px-3 py-3 font-semibold">Seguimiento</th>
                  <th className="px-4 py-3 text-right font-semibold">Acciones</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {jobs.map((job) => {
                  const rowBusy = busyJobId === job.id;
                  return (
                    <tr
                      key={job.id}
                      className="align-top transition-colors hover:bg-slate-50/70"
                    >
                      <td className="whitespace-nowrap px-4 py-3">
                        {job.match ? (
                          <div className="flex flex-col items-start gap-1">
                            <ScoreBadge
                              score={job.match.match_score}
                              encaja={job.match.encaja}
                            />
                            <span className="font-mono text-[10px] text-slate-400">
                              {job.match.llm_provider}
                            </span>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="max-w-xs px-4 py-3">
                        <button
                          type="button"
                          onClick={() => onSelectJob(job.id)}
                          className="text-left text-sm font-semibold text-slate-900 hover:text-[#1B365D] hover:underline"
                        >
                          {job.title}
                        </button>
                        <div className="mt-0.5 text-xs text-slate-600">
                          <span className="font-medium">{job.company}</span>
                          {job.location_raw && <span> · {job.location_raw}</span>}
                        </div>
                        {job.salary_raw && (
                          <div className="mt-0.5 text-[11px] font-medium text-emerald-700">
                            {job.salary_raw}
                          </div>
                        )}
                        {job.user_notes && (
                          <div className="mt-1 truncate text-[11px] italic text-slate-500">
                            Nota: {job.user_notes}
                          </div>
                        )}
                      </td>

                      <td className="whitespace-nowrap px-3 py-3">
                        <div className="flex items-center gap-1.5">
                          <PortalBadge portal={job.portal} />
                          {job.url && (
                            <a
                              href={job.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="text-slate-400 hover:text-[#1B365D]"
                              title="Abrir oferta original"
                            >
                              <ExternalLink className="h-3.5 w-3.5" />
                            </a>
                          )}
                        </div>
                      </td>

                      <td className="max-w-xs px-3 py-3">
                        {job.match ? (
                          <div className="space-y-1">
                            <ModalityBadge
                              modality={job.match.modalidad_detectada}
                            />
                            {job.match.evidencia_modalidad && (
                              <p
                                className="line-clamp-2 text-[11px] italic text-slate-500"
                                title={job.match.evidencia_modalidad}
                              >
                                "{job.match.evidencia_modalidad}"
                              </p>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="whitespace-nowrap px-3 py-3">
                        {job.match ? (
                          <LanguageBadge language={job.match.idioma_detectado} />
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="whitespace-nowrap px-3 py-3">
                        <select
                          value={job.tracking_status}
                          disabled={rowBusy}
                          onChange={(e) =>
                            void handleQuickStatusChange(
                              job,
                              e.target.value as TrackingStatus
                            )
                          }
                          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                        >
                          <option value="pendiente">Pendiente</option>
                          <option value="postulado">Postulado</option>
                          <option value="descartado">Descartado</option>
                        </select>
                      </td>

                      <td className="whitespace-nowrap px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onSelectJob(job.id)}
                            className="inline-flex items-center gap-1 rounded-md bg-[#1B365D] px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-[#152a49]"
                          >
                            <FileText className="h-3.5 w-3.5" />
                            Detalle / PDFs
                            {job.documents_count > 0 && (
                              <span className="ml-0.5 rounded bg-white/20 px-1 text-[10px]">
                                {job.documents_count}
                              </span>
                            )}
                          </button>
                          <button
                            type="button"
                            disabled={rowBusy}
                            onClick={() => void handleDelete(job)}
                            className="rounded-md border border-slate-200 p-1.5 text-slate-400 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50"
                            title="Eliminar vacante"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
