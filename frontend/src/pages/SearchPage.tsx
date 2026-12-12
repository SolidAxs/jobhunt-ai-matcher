import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Eye,
  EyeOff,
  Info,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Terminal,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ErrorTypeBadge,
  getPortalLabel,
  PortalBadge,
  RunStatusBadge,
} from "../components/Badges";
import { LLMSelector } from "../components/LLMSelector";
import { ApiError, apiClient } from "../services/api";
import type {
  IndeedCDPStatusResponse,
  LLMProvidersResponse,
  LLMSelection,
  ModalityType,
  SearchLanguageFilter,
  SearchPortalType,
  SearchRunDetail,
  SearchRunStatus,
  SearchRunSummary,
} from "../types/api";

interface SearchPageProps {
  providersResponse: LLMProvidersResponse | null;
  globalLLM: LLMSelection;
  onViewRunJobs: (runId: string) => void;
}

const PRESET_KEYWORDS = [".NET", "Software Engineer", "Backend", "Full Stack"];

const INDEED_CDP_POWERSHELL_CMD =
  '& "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\\Proyectos\\search_job\\jobhunt-ai-matcher\\storage\\browser_profiles\\indeed_cdp" "https://mx.indeed.com/jobs?q=.NET&l=M%C3%A9xico"';

const ALL_PORTALS: { id: SearchPortalType; label: string; domain: string }[] = [
  { id: "occ", label: "OCCMundial", domain: "occ.com.mx" },
  { id: "computrabajo", label: "Computrabajo", domain: "mx.computrabajo.com" },
  { id: "talenteca", label: "Talenteca", domain: "talenteca.com" },
  { id: "indeed", label: "Indeed MX", domain: "mx.indeed.com" },
];

const MODALITY_OPTIONS: { id: ModalityType; label: string }[] = [
  { id: "remoto", label: "Remoto" },
  { id: "hibrido", label: "Híbrido" },
  { id: "presencial", label: "Presencial" },
];

const TERMINAL_STATUSES: SearchRunStatus[] = [
  "completed",
  "partial_error",
  "failed",
];

function isTerminal(status: SearchRunStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

function formatDateTime(iso: string): string {
  try {
    return new Date(iso).toLocaleString("es-MX", {
      dateStyle: "short",
      timeStyle: "short",
    });
  } catch {
    return iso;
  }
}

export function SearchPage({
  providersResponse,
  globalLLM,
  onViewRunJobs,
}: SearchPageProps) {
  // Form state
  const [keywords, setKeywords] = useState<string[]>([".NET", "Backend"]);
  const [keywordInput, setKeywordInput] = useState("");
  const [portals, setPortals] = useState<SearchPortalType[]>([
    "occ",
    "computrabajo",
    "talenteca",
  ]);
  const [modalities, setModalities] = useState<ModalityType[]>([
    "remoto",
    "hibrido",
  ]);
  const [languageFilter, setLanguageFilter] =
    useState<SearchLanguageFilter>("both");
  const [minMatchScore, setMinMatchScore] = useState(70);
  const [maxPerPortal, setMaxPerPortal] = useState(10);
  const [headless, setHeadless] = useState(true);
  const previousHeadlessRef = useRef<boolean>(true);
  const [searchLLM, setSearchLLM] = useState<LLMSelection>(globalLLM);
  const llmTouchedRef = useRef(false);

  // Indeed CDP status & clipboard state
  const isIndeedSelected = portals.includes("indeed");
  const [cdpStatus, setCdpStatus] = useState<IndeedCDPStatusResponse | null>(null);
  const [checkingCdp, setCheckingCdp] = useState(false);
  const [copiedCdpCmd, setCopiedCdpCmd] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  const checkIndeedCDPStatus = useCallback(async () => {
    setCheckingCdp(true);
    try {
      const status = await apiClient.getIndeedCDPStatus();
      setCdpStatus(status);
    } catch {
      setCdpStatus({
        configured: false,
        connected: false,
        cdp_url: null,
        browser: null,
      });
    } finally {
      setCheckingCdp(false);
    }
  }, []);

  useEffect(() => {
    if (isIndeedSelected) {
      void checkIndeedCDPStatus();
    }
  }, [isIndeedSelected, checkIndeedCDPStatus]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleCopyCdpCommand = async () => {
    try {
      await navigator.clipboard.writeText(INDEED_CDP_POWERSHELL_CMD);
    } catch {
      const textarea = document.createElement("textarea");
      textarea.value = INDEED_CDP_POWERSHELL_CMD;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
    }
    setCopiedCdpCmd(true);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopiedCdpCmd(false);
      copyTimerRef.current = null;
    }, 2000);
  };

  // Sync default global LLM if user hasn't explicitly customized this form's LLM
  useEffect(() => {
    if (!llmTouchedRef.current && globalLLM.provider) {
      setSearchLLM(globalLLM);
    }
  }, [globalLLM]);

  // Run & polling state
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeRun, setActiveRun] = useState<SearchRunDetail | null>(null);
  const [runsHistory, setRunsHistory] = useState<SearchRunSummary[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const pollTimerRef = useRef<number | null>(null);

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  };

  const fetchHistory = async () => {
    setLoadingHistory(true);
    try {
      const resp = await apiClient.listSearchRuns(20);
      setRunsHistory(resp.items);
    } catch {
      // Silencioso; el banner de salud global ya informa si el backend está apagado
    } finally {
      setLoadingHistory(false);
    }
  };

  const fetchRunDetail = async (runId: string) => {
    try {
      const detail = await apiClient.getSearchRunDetail(runId);
      setActiveRun(detail);
      if (isTerminal(detail.status)) {
        stopPolling();
        void fetchHistory();
      }
    } catch (err) {
      stopPolling();
      setError(
        err instanceof ApiError
          ? err.detail
          : "Error consultando el progreso de la búsqueda."
      );
    }
  };

  const startPolling = (runId: string) => {
    stopPolling();
    void fetchRunDetail(runId);
    pollTimerRef.current = window.setInterval(() => {
      void fetchRunDetail(runId);
    }, 2500);
  };

  useEffect(() => {
    void fetchHistory();
    return () => {
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const addKeywordsFromText = (raw: string) => {
    const parts = raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (parts.length === 0) return;
    setKeywords((prev) => {
      const existing = new Set(prev.map((k) => k.toLowerCase()));
      const next = [...prev];
      for (const p of parts) {
        if (!existing.has(p.toLowerCase())) {
          existing.add(p.toLowerCase());
          next.push(p);
        }
      }
      return next;
    });
  };

  const handleRemoveKeyword = (kw: string) => {
    setKeywords((prev) => prev.filter((item) => item !== kw));
  };

  const togglePortal = (portalId: SearchPortalType) => {
    const wasIndeed = portals.includes("indeed");
    let nextPortals: SearchPortalType[];

    if (portalId === "indeed") {
      nextPortals = wasIndeed ? [] : ["indeed"];
    } else {
      const withoutIndeed = portals.filter((p) => p !== "indeed");
      nextPortals = withoutIndeed.includes(portalId)
        ? withoutIndeed.filter((p) => p !== portalId)
        : [...withoutIndeed, portalId];
    }

    const isNowIndeed = nextPortals.includes("indeed");
    setPortals(nextPortals);

    if (!wasIndeed && isNowIndeed) {
      previousHeadlessRef.current = headless;
      setHeadless(false);
    } else if (wasIndeed && !isNowIndeed) {
      setHeadless(previousHeadlessRef.current);
    }
  };

  const toggleModality = (modId: ModalityType) => {
    setModalities((prev) =>
      prev.includes(modId) ? prev.filter((m) => m !== modId) : [...prev, modId]
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    // Capturar texto pendiente en el input si el usuario no presionó Enter
    let effectiveKeywords = [...keywords];
    if (keywordInput.trim()) {
      const extra = keywordInput
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const existing = new Set(effectiveKeywords.map((k) => k.toLowerCase()));
      for (const item of extra) {
        if (!existing.has(item.toLowerCase())) {
          existing.add(item.toLowerCase());
          effectiveKeywords.push(item);
        }
      }
      setKeywords(effectiveKeywords);
      setKeywordInput("");
    }

    if (effectiveKeywords.length === 0) {
      setError("Agrega al menos una palabra clave para buscar.");
      return;
    }
    if (portals.length === 0) {
      setError("Selecciona al menos un portal de empleo.");
      return;
    }

    setSubmitting(true);
    try {
      const accepted = await apiClient.createSearchRun({
        keywords: effectiveKeywords,
        portals,
        language_filter: languageFilter,
        modalities,
        min_match_score: minMatchScore,
        max_per_portal: maxPerPortal,
        headless,
        llm_provider: searchLLM.provider || null,
        llm_model: searchLLM.model.trim() || null,
      });
      startPolling(accepted.run_id);
      void fetchHistory();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "No se pudo iniciar la búsqueda multi-portal."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const isRunning = activeRun !== null && !isTerminal(activeRun.status);

  return (
    <div className="space-y-6">
      {/* Formulario de búsqueda */}
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h2 className="text-base font-bold text-[#1B365D]">
              Búsqueda Automática Multi-Portal (Scraping en Vivo)
            </h2>
            <p className="text-xs text-slate-500">
              Extrae vacantes reales con Playwright, deduplica en SQLite y evalúa compatibilidad con tu CV base.
            </p>
          </div>
          {isRunning && (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-3 py-1 text-xs font-medium text-blue-700">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Corrida en progreso...
            </span>
          )}
        </div>

        {error && (
          <div className="mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="mt-4 space-y-5">
          {/* Keywords */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-700">
              Palabras clave
            </label>
            <div className="flex flex-wrap gap-1.5">
              {keywords.map((kw) => (
                <span
                  key={kw}
                  className="inline-flex items-center gap-1 rounded-full bg-[#1B365D] px-2.5 py-1 text-xs font-medium text-white"
                >
                  {kw}
                  <button
                    type="button"
                    onClick={() => handleRemoveKeyword(kw)}
                    className="rounded-full p-0.5 hover:bg-white/20"
                    aria-label={`Quitar ${kw}`}
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <input
                type="text"
                value={keywordInput}
                onChange={(e) => setKeywordInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === ",") {
                    e.preventDefault();
                    addKeywordsFromText(keywordInput);
                    setKeywordInput("");
                  }
                }}
                placeholder="Escribe puestos o tecnologías (Enter o coma para agregar)..."
                className="min-w-[240px] flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => {
                  addKeywordsFromText(keywordInput);
                  setKeywordInput("");
                }}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
              >
                <Plus className="h-3.5 w-3.5" />
                Agregar
              </button>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
              <span>Accesos rápidos:</span>
              {PRESET_KEYWORDS.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => addKeywordsFromText(preset)}
                  className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700 hover:border-[#1B365D] hover:text-[#1B365D]"
                >
                  + {preset}
                </button>
              ))}
            </div>
          </div>

          {/* Portales + Modalidades */}
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            <div>
              <span className="mb-2 block text-xs font-semibold uppercase tracking-wide text-slate-700">
                Portales objetivo
              </span>
              <div className="grid grid-cols-2 gap-2">
                {ALL_PORTALS.map((portal) => {
                  const checked = portals.includes(portal.id);
                  return (
                    <label
                      key={portal.id}
                      className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm transition-colors ${
                        checked
                          ? "border-[#1B365D] bg-[#1B365D]/5 text-slate-900"
                          : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => togglePortal(portal.id)}
                        className="rounded border-slate-300 text-[#1B365D] focus:ring-[#1B365D]"
                      />
                      <div className="min-w-0">
                        <div className="font-medium leading-tight">{portal.label}</div>
                        <div className="truncate text-[11px] text-slate-500">
                          {portal.domain}
                        </div>
                      </div>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="space-y-4">
              <div>
                <span className="mb-2 block text-xs font-semibold uppercase tracking-wide text-slate-700">
                  Modalidad permitida
                </span>
                <div className="flex flex-wrap gap-2">
                  {MODALITY_OPTIONS.map((mod) => {
                    const checked = modalities.includes(mod.id);
                    return (
                      <label
                        key={mod.id}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-sm ${
                          checked
                            ? "border-[#1B365D] bg-[#1B365D]/5 font-medium text-[#1B365D]"
                            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleModality(mod.id)}
                          className="rounded border-slate-300 text-[#1B365D]"
                        />
                        {mod.label}
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Idioma de la oferta
                  </label>
                  <select
                    value={languageFilter}
                    onChange={(e) =>
                      setLanguageFilter(e.target.value as SearchLanguageFilter)
                    }
                    className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none"
                  >
                    <option value="both">Ambos (ES + EN)</option>
                    <option value="es">Solo Español</option>
                    <option value="en">Solo Inglés</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Match mínimo:{" "}
                    <span className="font-bold text-[#1B365D]">
                      {minMatchScore}%
                    </span>
                  </label>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={minMatchScore}
                    onChange={(e) => setMinMatchScore(Number(e.target.value))}
                    className="mt-2 w-full accent-[#1B365D]"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Máx. por portal (1–50)
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={maxPerPortal}
                    onChange={(e) =>
                      setMaxPerPortal(
                        Math.min(50, Math.max(1, Number(e.target.value) || 1))
                      )
                    }
                    className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Tarjeta contextual de Chrome CDP (visible SOLO cuando Indeed está seleccionado) */}
          {isIndeedSelected && (
            <div className="rounded-xl border border-slate-200 bg-slate-50/90 p-4 shadow-2xs">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/80 pb-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Terminal className="h-4 w-4 text-[#1B365D]" />
                  <span className="text-xs font-bold uppercase tracking-wide text-[#1B365D]">
                    Modo Chrome CDP para Indeed MX
                  </span>
                  {checkingCdp ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-200/80 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      Verificando conexión...
                    </span>
                  ) : cdpStatus?.connected ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800">
                      <span className="h-2 w-2 rounded-full bg-emerald-500" />
                      Chrome CDP conectado y listo
                      {cdpStatus.browser ? (
                        <span className="font-normal text-emerald-700">
                          ({cdpStatus.browser})
                        </span>
                      ) : null}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
                      <span className="h-2 w-2 rounded-full bg-amber-500" />
                      Chrome CDP no detectado — ejecuta el comando en PowerShell antes de iniciar
                    </span>
                  )}
                </div>

                <button
                  type="button"
                  onClick={() => void checkIndeedCDPStatus()}
                  disabled={checkingCdp}
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${checkingCdp ? "animate-spin" : ""}`}
                  />
                  Verificar conexión
                </button>
              </div>

              {cdpStatus && !cdpStatus.configured && (
                <div className="mt-2.5 flex items-center gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs text-rose-800">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  <span>
                    Configura{" "}
                    <code className="rounded bg-rose-100 px-1 py-0.5 font-mono text-[11px]">
                      INDEED_CDP_URL=http://127.0.0.1:9222
                    </code>{" "}
                    en <code className="font-mono text-[11px]">backend/.env</code> y reinicia el backend para habilitar la conexión CDP.
                  </span>
                </div>
              )}

              <ol className="mt-3 list-decimal space-y-1 pl-5 text-xs text-slate-700">
                <li>Abre PowerShell y pega el comando de abajo.</li>
                <li>
                  Verifica que carguen las ofertas de Indeed en esa ventana de Chrome (no la cierres).
                </li>
                <li>
                  Haz clic en <strong>Verificar conexión</strong> y luego en{" "}
                  <strong>Iniciar Búsqueda</strong>.
                </li>
              </ol>

              <div className="mt-3 rounded-lg border border-slate-300 bg-slate-900 p-3 text-slate-100">
                <div className="mb-1.5 flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] uppercase tracking-wide text-slate-400">
                    PowerShell
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCopyCdpCommand()}
                    className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                      copiedCdpCmd
                        ? "bg-emerald-600 text-white"
                        : "bg-slate-800 text-slate-200 hover:bg-slate-700"
                    }`}
                  >
                    {copiedCdpCmd ? (
                      <>
                        <Check className="h-3.5 w-3.5" />
                        ¡Copiado!
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        Copiar comando
                      </>
                    )}
                  </button>
                </div>
                <pre className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-[11px] leading-relaxed text-emerald-300">
                  <code>{INDEED_CDP_POWERSHELL_CMD}</code>
                </pre>
              </div>

              <p className="mt-2.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                <Info className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <span>
                  Al elegir Indeed se desmarcan automáticamente los demás portales para evitar conflictos con el Modo Headless.
                </span>
              </p>
            </div>
          )}

          {/* IA + Headless toggle */}
          <div className="grid grid-cols-1 items-end gap-4 border-t border-slate-100 pt-4 md:grid-cols-3">
            <div className="md:col-span-2">
              <LLMSelector
                providersResponse={providersResponse}
                value={searchLLM}
                onChange={(next) => {
                  llmTouchedRef.current = true;
                  setSearchLLM(next);
                }}
                disabled={submitting}
                label="IA para matching de esta búsqueda"
              />
            </div>

            <div className="flex flex-col gap-2">
              <label
                className={`flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs ${
                  isIndeedSelected
                    ? "cursor-not-allowed opacity-60"
                    : "cursor-pointer"
                }`}
              >
                <span className="inline-flex items-center gap-1.5 font-medium text-slate-700">
                  {headless ? (
                    <EyeOff className="h-3.5 w-3.5 text-slate-500" />
                  ) : (
                    <Eye className="h-3.5 w-3.5 text-amber-600" />
                  )}
                  Modo Headless
                </span>
                <input
                  type="checkbox"
                  checked={headless}
                  disabled={isIndeedSelected}
                  onChange={(e) => {
                    if (isIndeedSelected) return;
                    previousHeadlessRef.current = e.target.checked;
                    setHeadless(e.target.checked);
                  }}
                  className="h-4 w-4 rounded border-slate-300 text-[#1B365D] disabled:cursor-not-allowed"
                />
              </label>
              <span className="text-[11px] text-slate-500">
                {isIndeedSelected
                  ? "Desactivado automáticamente en modo Indeed (CDP)"
                  : headless
                    ? "Segundo plano silencioso (recomendado)."
                    : "Abre Chromium visible para depurar o resolver CAPTCHA."}
              </span>
            </div>
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-lg bg-[#1B365D] px-5 py-2.5 text-sm font-semibold text-white shadow-2xs hover:bg-[#152a49] disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              {submitting ? "Iniciando corrida..." : "Iniciar búsqueda"}
            </button>
          </div>
        </div>
      </form>

      {/* Progreso en vivo de la corrida activa */}
      {activeRun && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-bold text-slate-900">
                  Estado en Vivo de Corrida
                </h3>
                <RunStatusBadge status={activeRun.status} />
                <span className="font-mono text-xs text-slate-400">
                  {activeRun.id.slice(0, 8)}
                </span>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Keywords: {activeRun.keywords.join(", ")} · Inicio:{" "}
                {formatDateTime(activeRun.started_at)}
                {activeRun.finished_at
                  ? ` · Fin: ${formatDateTime(activeRun.finished_at)}`
                  : ""}
              </p>
            </div>

            <div className="flex items-center gap-3">
              <div className="flex gap-3 text-center text-xs">
                <div className="rounded-md bg-slate-50 px-3 py-1.5">
                  <div className="font-bold text-slate-900 tabular-nums">
                    {activeRun.total_found}
                  </div>
                  <div className="text-[11px] text-slate-500">Encontradas</div>
                </div>
                <div className="rounded-md bg-slate-50 px-3 py-1.5">
                  <div className="font-bold text-blue-700 tabular-nums">
                    {activeRun.total_new}
                  </div>
                  <div className="text-[11px] text-slate-500">Nuevas</div>
                </div>
                <div className="rounded-md bg-emerald-50 px-3 py-1.5">
                  <div className="font-bold text-emerald-700 tabular-nums">
                    {activeRun.total_matched}
                  </div>
                  <div className="text-[11px] text-emerald-700">Compatibles</div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => onViewRunJobs(activeRun.id)}
                className="inline-flex items-center gap-1 rounded-md border border-[#1B365D] px-3 py-2 text-xs font-semibold text-[#1B365D] hover:bg-slate-50"
              >
                Ver vacantes
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* Tarjetas por portal */}
          <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {activeRun.portals.map((portalKey) => {
              const p = activeRun.portal_status[portalKey] ?? {
                status: "queued",
                found: 0,
                new: 0,
                matched: 0,
                error: null,
                error_type: null,
              };
              return (
                <div
                  key={portalKey}
                  className={`rounded-lg border p-3.5 ${
                    p.status === "error"
                      ? "border-rose-200 bg-rose-50/40"
                      : p.status === "completed"
                        ? "border-emerald-200 bg-emerald-50/30"
                        : "border-slate-200 bg-slate-50/50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      {getPortalLabel(portalKey)}
                    </span>
                    {p.status === "running" && (
                      <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                    )}
                    {p.status === "completed" && (
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                    )}
                    {p.status === "error" && (
                      <AlertCircle className="h-4 w-4 text-rose-600" />
                    )}
                    {p.status === "queued" && (
                      <Clock className="h-4 w-4 text-slate-400" />
                    )}
                  </div>

                  <div className="mt-2.5 grid grid-cols-3 gap-1 text-center text-xs">
                    <div className="rounded bg-white py-1">
                      <div className="font-bold text-slate-800 tabular-nums">
                        {p.found}
                      </div>
                      <div className="text-[10px] text-slate-500">Found</div>
                    </div>
                    <div className="rounded bg-white py-1">
                      <div className="font-bold text-blue-700 tabular-nums">
                        {p.new}
                      </div>
                      <div className="text-[10px] text-slate-500">New</div>
                    </div>
                    <div className="rounded bg-white py-1">
                      <div className="font-bold text-emerald-700 tabular-nums">
                        {p.matched}
                      </div>
                      <div className="text-[10px] text-slate-500">Match</div>
                    </div>
                  </div>

                  {p.error && (
                    <div className="mt-2 rounded border border-rose-200 bg-white p-2 text-[11px] text-rose-700">
                      {p.error_type && (
                        <span className="mr-1 font-mono font-semibold">
                          [{p.error_type}]
                        </span>
                      )}
                      {p.error}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Evidencias registradas en esta corrida */}
          {activeRun.debug_artifacts.length > 0 && (
            <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50/50 p-3">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-amber-900">
                Evidencias capturadas en esta corrida ({activeRun.debug_artifacts.length})
              </h4>
              <div className="mt-2 space-y-1.5 text-xs">
                {activeRun.debug_artifacts.map((art) => (
                  <div
                    key={art.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <PortalBadge portal={art.portal} />
                      <ErrorTypeBadge errorType={art.error_type} />
                      <span className="text-slate-700">{art.error_message}</span>
                    </div>
                    {art.screenshot_path && (
                      <span className="font-mono text-[11px] text-slate-500">
                        {art.screenshot_path}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Historial reciente */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
        <div className="flex items-center justify-between gap-2 pb-3">
          <h3 className="text-sm font-bold uppercase tracking-wide text-[#1B365D]">
            Historial Reciente de Corridas
          </h3>
          <button
            type="button"
            onClick={() => void fetchHistory()}
            disabled={loadingHistory}
            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loadingHistory ? "animate-spin" : ""}`}
            />
            Actualizar
          </button>
        </div>

        {runsHistory.length === 0 ? (
          <p className="py-6 text-center text-sm text-slate-500">
            Aún no hay búsquedas registradas. Lanza la primera desde el formulario superior.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3 font-semibold">Fecha</th>
                  <th className="py-2 pr-3 font-semibold">Estado</th>
                  <th className="py-2 pr-3 font-semibold">Keywords</th>
                  <th className="py-2 pr-3 font-semibold">Portales</th>
                  <th className="py-2 pr-3 font-semibold text-right">Found / New / Match</th>
                  <th className="py-2 text-right font-semibold">Acciones</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {runsHistory.map((run) => (
                  <tr key={run.id} className="hover:bg-slate-50/70">
                    <td className="whitespace-nowrap py-2.5 pr-3 text-slate-700">
                      {formatDateTime(run.started_at)}
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-3">
                      <RunStatusBadge status={run.status} />
                    </td>
                    <td className="py-2.5 pr-3 font-medium text-slate-800">
                      {run.keywords.join(", ")}
                    </td>
                    <td className="py-2.5 pr-3 text-slate-600">
                      {run.portals.map((p) => getPortalLabel(p)).join(", ")}
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-3 text-right font-mono text-slate-700">
                      {run.total_found} / {run.total_new} /{" "}
                      <span className="font-bold text-emerald-700">
                        {run.total_matched}
                      </span>
                    </td>
                    <td className="whitespace-nowrap py-2.5 text-right">
                      <div className="inline-flex gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            if (isTerminal(run.status)) {
                              void fetchRunDetail(run.id);
                            } else {
                              startPolling(run.id);
                            }
                          }}
                          className="rounded border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                        >
                          Ver progreso
                        </button>
                        <button
                          type="button"
                          onClick={() => onViewRunJobs(run.id)}
                          className="rounded border border-[#1B365D]/30 bg-[#1B365D]/5 px-2 py-1 text-[11px] font-semibold text-[#1B365D] hover:bg-[#1B365D]/10"
                        >
                          Vacantes
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
