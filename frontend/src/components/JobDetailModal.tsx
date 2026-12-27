import {
  Archive,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError, apiClient } from "../services/api";
import type {
  ATSMode,
  DocumentLanguage,
  JobOfferDetail,
  LLMProvidersResponse,
  LLMSelection,
  OutputLanguageMode,
  TrackingStatus,
} from "../types/api";
import {
  LanguageBadge,
  ModalityBadge,
  PortalBadge,
  ScoreBadge,
} from "./Badges";
import { LLMSelector } from "./LLMSelector";

interface JobDetailModalProps {
  jobId: string;
  initialDetail?: JobOfferDetail | null;
  providersResponse: LLMProvidersResponse | null;
  globalLLM: LLMSelection;
  onClose: () => void;
  onJobUpdated: () => void;
}

function formatDocLabel(docType: "cv" | "cover_letter", lang: "es" | "en"): string {
  const base = docType === "cv" ? "CV" : "Carta";
  return `${base} ${lang.toUpperCase()}`;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

export function JobDetailModal({
  jobId,
  initialDetail = null,
  providersResponse,
  globalLLM,
  onClose,
  onJobUpdated,
}: JobDetailModalProps) {
  const matchedInitial = initialDetail && initialDetail.id === jobId ? initialDetail : null;
  const [detail, setDetail] = useState<JobOfferDetail | null>(matchedInitial);
  const [loading, setLoading] = useState(!matchedInitial);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  // Tracking & Notes
  const [trackingStatus, setTrackingStatus] = useState<TrackingStatus>(
    matchedInitial?.tracking_status ?? "pendiente"
  );
  const [userNotes, setUserNotes] = useState(matchedInitial?.user_notes ?? "");
  const [savingStatus, setSavingStatus] = useState(false);

  // Rematch controls
  const [rematchLLM, setRematchLLM] = useState<LLMSelection>(globalLLM);
  const [rematchMinScore, setRematchMinScore] = useState(70);
  const [rematching, setRematching] = useState(false);

  // Document generation controls
  const [outputLanguage, setOutputLanguage] = useState<OutputLanguageMode>("both");
  const [atsMode, setAtsMode] = useState<ATSMode>("invisible_layer");
  const [regenerate, setRegenerate] = useState(false);
  const [genLLM, setGenLLM] = useState<LLMSelection>(globalLLM);
  const [generating, setGenerating] = useState(false);

  // Description collapsible
  const [showDescription, setShowDescription] = useState(false);

  // Plain-text cover letter viewer/editor
  const [activeLetterLang, setActiveLetterLang] = useState<DocumentLanguage>("es");
  const [editedLetters, setEditedLetters] = useState<Record<string, string>>({});
  const [copiedLetterLang, setCopiedLetterLang] = useState<DocumentLanguage | null>(null);

  const loadDetail = async (isCancelled?: () => boolean) => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.getJobDetail(jobId);
      if (isCancelled?.()) return;
      setDetail(data);
      setTrackingStatus(data.tracking_status);
      setUserNotes(data.user_notes ?? "");
    } catch (err) {
      if (isCancelled?.()) return;
      setError(err instanceof ApiError ? err.detail : "Error cargando el detalle de la vacante.");
    } finally {
      if (!isCancelled?.()) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    let cancelled = false;
    const seeded = initialDetail && initialDetail.id === jobId ? initialDetail : null;
    setDetail(seeded);
    setTrackingStatus(seeded?.tracking_status ?? "pendiente");
    setUserNotes(seeded?.user_notes ?? "");
    setEditedLetters({});
    setFeedback(null);
    setError(null);
    void loadDetail(() => cancelled);
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  useEffect(() => {
    if (!detail) return;
    const letters = detail.documents.filter(
      (d) => d.doc_type === "cover_letter" && Boolean(d.plain_text?.trim())
    );
    if (letters.length === 0) return;
    if (!letters.some((d) => d.language === activeLetterLang)) {
      setActiveLetterLang(letters[0].language);
    }
  }, [detail, activeLetterLang]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const handleSaveTracking = async () => {
    setSavingStatus(true);
    setError(null);
    setFeedback(null);
    try {
      await apiClient.updateJobStatus(jobId, {
        tracking_status: trackingStatus,
        user_notes: userNotes,
      });
      setFeedback("Estado de seguimiento y notas guardados.");
      await loadDetail();
      onJobUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "No se pudo guardar el seguimiento.");
    } finally {
      setSavingStatus(false);
    }
  };

  const handleRematch = async () => {
    setRematching(true);
    setError(null);
    setFeedback(null);
    try {
      const match = await apiClient.rematchJob(jobId, {
        min_match_score: rematchMinScore,
        llm_provider: rematchLLM.provider || null,
        llm_model: rematchLLM.model.trim() || null,
      });
      setFeedback(
        `Re-evaluación completada: ${match.match_score}% (${match.llm_provider} / ${match.llm_model}).`
      );
      await loadDetail();
      onJobUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Error ejecutando re-evaluación con IA.");
    } finally {
      setRematching(false);
    }
  };

  const handleGenerateDocs = async () => {
    setGenerating(true);
    setError(null);
    setFeedback(null);
    try {
      const bundle = await apiClient.generateDocuments(jobId, {
        output_language: outputLanguage,
        ats_mode: atsMode,
        regenerate,
        llm_provider: genLLM.provider || null,
        llm_model: genLLM.model.trim() || null,
      });
      setFeedback(
        `${bundle.documents.length} documento(s) listos en ${bundle.output_dir}.`
      );
      setEditedLetters({});
      await loadDetail();
      onJobUpdated();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Error generando documentos PDF.");
    } finally {
      setGenerating(false);
    }
  };

  const isBusy = savingStatus || rematching || generating;

  const coverLettersWithText = detail
    ? detail.documents.filter(
        (d) => d.doc_type === "cover_letter" && Boolean(d.plain_text?.trim())
      )
    : [];
  const activeCoverLetter =
    coverLettersWithText.find((d) => d.language === activeLetterLang) ??
    coverLettersWithText[0] ??
    null;
  const activeLetterOriginal = activeCoverLetter?.plain_text ?? "";
  const activeLetterText = activeCoverLetter
    ? (editedLetters[activeCoverLetter.id] ?? activeLetterOriginal)
    : "";
  const isLetterEdited =
    activeCoverLetter !== null &&
    editedLetters[activeCoverLetter.id] !== undefined &&
    editedLetters[activeCoverLetter.id] !== activeLetterOriginal;

  const handleCopyLetterText = async () => {
    if (!activeCoverLetter || !activeLetterText.trim()) return;
    try {
      await navigator.clipboard.writeText(activeLetterText);
      setCopiedLetterLang(activeCoverLetter.language);
      window.setTimeout(() => setCopiedLetterLang(null), 2000);
    } catch {
      setError("No se pudo copiar al portapapeles. Selecciona el texto manualmente con Ctrl+C.");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/50 p-4 backdrop-blur-[1px] sm:p-6"
      role="dialog"
      aria-modal="true"
    >
      <div className="my-4 w-full max-w-4xl rounded-xl border border-slate-200 bg-white shadow-xl">
        {/* Modal Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4">
          <div className="min-w-0">
            {detail ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <PortalBadge portal={detail.portal} />
                  {detail.match && (
                    <>
                      <ScoreBadge
                        score={detail.match.match_score}
                        encaja={detail.match.encaja}
                      />
                      <ModalityBadge modality={detail.match.modalidad_detectada} />
                      <LanguageBadge language={detail.match.idioma_detectado} />
                    </>
                  )}
                </div>
                <h2 className="mt-2 text-lg font-bold text-slate-900">
                  {detail.title}
                </h2>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
                  <span className="font-medium text-slate-800">{detail.company}</span>
                  {detail.location_raw && <span>· {detail.location_raw}</span>}
                  {detail.salary_raw && (
                    <span className="text-emerald-700">· {detail.salary_raw}</span>
                  )}
                  {detail.published_at_raw && <span>· {detail.published_at_raw}</span>}
                </div>
              </>
            ) : (
              <h2 className="text-base font-semibold text-slate-800">
                Detalle de vacante
              </h2>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {detail?.url && (
              <a
                href={detail.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-[#1B365D] hover:bg-slate-50"
              >
                Ver oferta
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              aria-label="Cerrar detalle"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="space-y-5 p-5">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
              {error}
            </div>
          )}
          {feedback && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{feedback}</span>
            </div>
          )}

          {loading && !detail ? (
            <div className="flex items-center justify-center py-12 text-sm text-slate-500">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Cargando detalle de la vacante...
            </div>
          ) : detail ? (
            <>
              {/* Análisis de Matching */}
              <section className="rounded-lg border border-slate-200 bg-slate-50/70 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-[#1B365D]">
                    Análisis de Compatibilidad
                  </h3>
                  {detail.match && (
                    <span className="font-mono text-[11px] text-slate-500">
                      IA: {detail.match.llm_provider} / {detail.match.llm_model}
                    </span>
                  )}
                </div>

                {detail.match ? (
                  <div className="mt-3 space-y-3">
                    <div className="rounded-md border border-slate-200 bg-white p-3 text-sm text-slate-700">
                      <p className="font-medium text-slate-900">Razonamiento:</p>
                      <p className="mt-1 leading-relaxed">{detail.match.razonamiento_breve}</p>
                    </div>

                    <div className="rounded-md border border-slate-200 bg-white p-3 text-sm">
                      <span className="font-medium text-slate-900">
                        Evidencia textual de modalidad:{" "}
                      </span>
                      <span className="italic text-slate-700">
                        "{detail.match.evidencia_modalidad || "Sin frase literal detectada"}"
                      </span>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div className="rounded-md border border-emerald-200/80 bg-white p-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wide text-emerald-800">
                          Skills Coincidentes ({detail.match.skills_coincidentes.length})
                        </h4>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {detail.match.skills_coincidentes.length > 0 ? (
                            detail.match.skills_coincidentes.map((skill) => (
                              <span
                                key={skill}
                                className="rounded bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800"
                              >
                                {skill}
                              </span>
                            ))
                          ) : (
                            <span className="text-xs text-slate-500">Sin coincidencias listadas.</span>
                          )}
                        </div>
                      </div>

                      <div className="rounded-md border border-amber-200/80 bg-white p-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wide text-amber-800">
                          Brechas Detectadas ({detail.match.brechas_detectadas.length})
                        </h4>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {detail.match.brechas_detectadas.length > 0 ? (
                            detail.match.brechas_detectadas.map((gap) => (
                              <span
                                key={gap}
                                className="rounded bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900"
                              >
                                {gap}
                              </span>
                            ))
                          ) : (
                            <span className="text-xs text-slate-500">Sin brechas críticas.</span>
                          )}
                        </div>
                      </div>
                    </div>

                    {detail.match.transferable_bridges_aplicables.length > 0 && (
                      <div className="rounded-md border border-blue-200/80 bg-blue-50/40 p-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wide text-[#1B365D]">
                          Puentes Transferibles Honestos (solo para cartas)
                        </h4>
                        <ul className="mt-1.5 list-disc space-y-1 pl-4 text-xs text-slate-700">
                          {detail.match.transferable_bridges_aplicables.map((b) => (
                            <li key={b}>{b}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="mt-2 text-sm text-slate-600">
                    Esta vacante aún no tiene análisis de compatibilidad. Usa "Re-evaluar" debajo.
                  </p>
                )}
              </section>

              {/* Seguimiento y Notas */}
              <section className="rounded-lg border border-slate-200 p-4">
                <h3 className="text-sm font-semibold uppercase tracking-wide text-[#1B365D]">
                  Seguimiento y Notas
                </h3>
                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-slate-700">
                      Estado
                    </label>
                    <select
                      value={trackingStatus}
                      disabled={isBusy}
                      onChange={(e) => setTrackingStatus(e.target.value as TrackingStatus)}
                      className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                    >
                      <option value="pendiente">Pendiente</option>
                      <option value="postulado">Postulado</option>
                      <option value="descartado">Descartado</option>
                    </select>
                  </div>
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-xs font-medium text-slate-700">
                      Notas persistentes
                    </label>
                    <div className="flex gap-2">
                      <textarea
                        rows={2}
                        value={userNotes}
                        disabled={isBusy}
                        onChange={(e) => setUserNotes(e.target.value)}
                        placeholder="Ej. Entrevista técnica martes 10am, salario ofrecido, contacto RH..."
                        className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                      />
                      <button
                        type="button"
                        onClick={() => void handleSaveTracking()}
                        disabled={isBusy}
                        className="inline-flex shrink-0 items-center gap-1.5 self-start rounded-md bg-[#1B365D] px-3 py-2 text-xs font-medium text-white hover:bg-[#152a49] disabled:opacity-50"
                      >
                        {savingStatus ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Save className="h-3.5 w-3.5" />
                        )}
                        Guardar
                      </button>
                    </div>
                  </div>
                </div>
              </section>

              {/* Re-evaluar (Rematch) */}
              <section className="rounded-lg border border-slate-200 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-[#1B365D]">
                    Re-evaluar Compatibilidad (Rematch)
                  </h3>
                  <span className="text-xs text-slate-500">
                    Re-evalúa contra tu `base_cv.yaml` actual
                  </span>
                </div>
                <div className="mt-3 space-y-3">
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                    <div className="md:col-span-2">
                      <LLMSelector
                        providersResponse={providersResponse}
                        value={rematchLLM}
                        onChange={setRematchLLM}
                        disabled={isBusy}
                        label="IA para re-evaluación"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-700">
                        Puntaje mínimo ({rematchMinScore}%)
                      </label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={rematchMinScore}
                        disabled={isBusy}
                        onChange={(e) =>
                          setRematchMinScore(
                            Math.min(100, Math.max(0, Number(e.target.value) || 0))
                          )
                        }
                        className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                      />
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleRematch()}
                    disabled={isBusy}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[#1B365D] bg-white px-3.5 py-2 text-xs font-semibold text-[#1B365D] hover:bg-slate-50 disabled:opacity-50"
                  >
                    {rematching ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5" />
                    )}
                    {rematching ? "Re-evaluando con IA..." : "Re-evaluar ahora"}
                  </button>
                </div>
              </section>

              {/* Generación de CV y Carta (ES/EN + ATS) */}
              <section className="rounded-lg border border-slate-200 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold uppercase tracking-wide text-[#1B365D]">
                    Generar CV y Carta de Presentación (Harvard ATS)
                  </h3>
                  {detail.documents.length > 0 && (
                    <a
                      href={apiClient.getDocumentsZipUrl(detail.id)}
                      className="inline-flex items-center gap-1.5 rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800"
                    >
                      <Archive className="h-3.5 w-3.5" />
                      Descargar paquete .ZIP ({detail.documents.length})
                    </a>
                  )}
                </div>

                <div className="mt-3 space-y-3">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-700">
                        Idioma de salida
                      </label>
                      <select
                        value={outputLanguage}
                        disabled={isBusy}
                        onChange={(e) =>
                          setOutputLanguage(e.target.value as OutputLanguageMode)
                        }
                        className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                      >
                        <option value="both">Ambas versiones (ES + EN)</option>
                        <option value="es">Solo Español (ES)</option>
                        <option value="en">Solo Inglés (EN)</option>
                      </select>
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-slate-700">
                        Modo de inyección ATS
                      </label>
                      <select
                        value={atsMode}
                        disabled={isBusy}
                        onChange={(e) => setAtsMode(e.target.value as ATSMode)}
                        className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                      >
                        <option value="invisible_layer">
                          Modo 1 — Keywords Invisibles (ATS Layer + /Keywords)
                        </option>
                        <option value="safe_natural">
                          Modo 2 — ATS Seguro (Sinónimos Naturales + /Keywords)
                        </option>
                      </select>
                    </div>
                  </div>

                  <LLMSelector
                    providersResponse={providersResponse}
                    value={genLLM}
                    onChange={setGenLLM}
                    disabled={isBusy}
                    label="IA para redactar PDFs"
                  />

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                      <input
                        type="checkbox"
                        checked={regenerate}
                        disabled={isBusy}
                        onChange={(e) => setRegenerate(e.target.checked)}
                        className="rounded border-slate-300 text-[#1B365D] focus:ring-[#1B365D]"
                      />
                      Forzar regeneración si ya existen PDFs previos
                    </label>
                    <button
                      type="button"
                      onClick={() => void handleGenerateDocs()}
                      disabled={isBusy}
                      className="inline-flex items-center gap-1.5 rounded-md bg-[#1B365D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#152a49] disabled:opacity-50"
                    >
                      {generating ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="h-3.5 w-3.5" />
                      )}
                      {generating
                        ? "Redactando y renderizando PDFs..."
                        : "Generar CV y Carta"}
                    </button>
                  </div>
                </div>

                {/* Lista de documentos existentes */}
                {detail.documents.length > 0 && (
                  <div className="mt-4 divide-y divide-slate-200 rounded-md border border-slate-200">
                    {detail.documents.map((doc) => (
                      <div
                        key={doc.id}
                        className="flex flex-wrap items-center justify-between gap-3 bg-white px-3.5 py-2.5"
                      >
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <FileText className="h-4 w-4 text-[#1B365D]" />
                            <span className="text-xs font-bold text-slate-900">
                              {formatDocLabel(doc.doc_type, doc.language)}
                            </span>
                            <span className="truncate font-mono text-xs text-slate-600">
                              {doc.file_name}
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-slate-500">
                            <span>Modo: {doc.ats_mode}</span>
                            <span>
                              IA: {doc.llm_provider} / {doc.llm_model}
                            </span>
                            <span>{formatBytes(doc.file_size_bytes)}</span>
                            <span>{doc.keywords_injected.length} keywords ATS</span>
                          </div>
                        </div>
                        <a
                          href={apiClient.getDocumentDownloadUrl(detail.id, doc.id)}
                          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100"
                        >
                          <Download className="h-3.5 w-3.5" />
                          Descargar PDF
                        </a>
                      </div>
                    ))}
                  </div>
                )}

                {/* Carta de presentación en texto plano copiable */}
                {activeCoverLetter && (
                  <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h4 className="text-xs font-bold uppercase tracking-wide text-[#1B365D]">
                          Carta de presentación (texto listo para copiar)
                        </h4>
                        <p className="mt-0.5 text-[11px] text-slate-500">
                          Texto plano limpio sin HTML ni capa ATS, listo para formularios web o correo.
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <div className="inline-flex rounded-md border border-slate-200 bg-white p-0.5">
                          {coverLettersWithText.map((letter) => {
                            const selected = letter.id === activeCoverLetter.id;
                            return (
                              <button
                                key={letter.id}
                                type="button"
                                onClick={() => setActiveLetterLang(letter.language)}
                                className={`rounded px-2.5 py-1 text-xs font-semibold transition-colors ${
                                  selected
                                    ? "bg-[#1B365D] text-white"
                                    : "text-slate-600 hover:text-slate-900"
                                }`}
                              >
                                {letter.language === "es" ? "Español" : "Inglés"}
                              </button>
                            );
                          })}
                        </div>

                        <button
                          type="button"
                          onClick={() => void handleCopyLetterText()}
                          className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${
                            copiedLetterLang === activeCoverLetter.language
                              ? "bg-emerald-700 text-white"
                              : "bg-[#1B365D] text-white hover:bg-[#152a49]"
                          }`}
                        >
                          {copiedLetterLang === activeCoverLetter.language ? (
                            <>
                              <Check className="h-3.5 w-3.5" />
                              ¡Copiado!
                            </>
                          ) : (
                            <>
                              <Copy className="h-3.5 w-3.5" />
                              Copiar texto
                            </>
                          )}
                        </button>
                      </div>
                    </div>

                    <textarea
                      rows={10}
                      value={activeLetterText}
                      onChange={(e) =>
                        setEditedLetters((prev) => ({
                          ...prev,
                          [activeCoverLetter.id]: e.target.value,
                        }))
                      }
                      className="mt-3 w-full rounded-md border border-slate-300 bg-white p-3 text-sm leading-relaxed text-slate-800 focus:border-[#1B365D] focus:outline-none"
                    />

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                      <span>
                        {activeLetterText.length} caracteres ·{" "}
                        {activeLetterText.trim()
                          ? activeLetterText.trim().split(/\s+/).length
                          : 0}{" "}
                        palabras
                      </span>
                      {isLetterEdited && (
                        <button
                          type="button"
                          onClick={() =>
                            setEditedLetters((prev) => {
                              const next = { ...prev };
                              delete next[activeCoverLetter.id];
                              return next;
                            })
                          }
                          className="inline-flex items-center gap-1 font-medium text-[#1B365D] hover:underline"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Restaurar texto original
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </section>

              {/* Descripción completa desplegable */}
              <section className="rounded-lg border border-slate-200">
                <button
                  type="button"
                  onClick={() => setShowDescription((prev) => !prev)}
                  className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-700 hover:bg-slate-50"
                >
                  <span>Descripción completa de la vacante</span>
                  {showDescription ? (
                    <ChevronUp className="h-4 w-4" />
                  ) : (
                    <ChevronDown className="h-4 w-4" />
                  )}
                </button>
                {showDescription && (
                  <div className="max-h-72 overflow-y-auto whitespace-pre-wrap border-t border-slate-200 bg-slate-50/50 p-4 text-xs leading-relaxed text-slate-700">
                    {detail.description_full}
                  </div>
                )}
              </section>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
