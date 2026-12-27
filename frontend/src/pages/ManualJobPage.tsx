import {
  AlertCircle,
  CheckCircle2,
  ExternalLink,
  FileText,
  Link2,
  Loader2,
  Sparkles,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import {
  LanguageBadge,
  ModalityBadge,
  PortalBadge,
  ScoreBadge,
} from "../components/Badges";
import { LLMSelector } from "../components/LLMSelector";
import { ApiError, apiClient } from "../services/api";
import type {
  JobOfferDetail,
  LLMProvidersResponse,
  LLMSelection,
} from "../types/api";

interface ManualJobPageProps {
  providersResponse: LLMProvidersResponse | null;
  globalLLM: LLMSelection;
  onJobCreated: (job: JobOfferDetail) => void;
  onOpenJobDetail: (job: JobOfferDetail) => void;
}

export function ManualJobPage({
  providersResponse,
  globalLLM,
  onJobCreated,
  onOpenJobDetail,
}: ManualJobPageProps) {
  const [mode, setMode] = useState<"text" | "url">("text");
  const [url, setUrl] = useState("");
  const [rawText, setRawText] = useState("");
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [location, setLocation] = useState("");
  const [salary, setSalary] = useState("");
  const [minMatchScore, setMinMatchScore] = useState(70);
  const [manualLLM, setManualLLM] = useState<LLMSelection>(globalLLM);
  const llmTouchedRef = useRef(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<JobOfferDetail | null>(null);

  useEffect(() => {
    if (!llmTouchedRef.current && globalLLM.provider) {
      setManualLLM(globalLLM);
    }
  }, [globalLLM]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (mode === "text" && !rawText.trim()) {
      setError("Pega la descripción completa de la vacante.");
      return;
    }
    if (mode === "url" && !url.trim()) {
      setError("Ingresa la URL directa de la vacante.");
      return;
    }

    setSubmitting(true);
    setResult(null);
    try {
      const created = await apiClient.createManualJob({
        mode,
        url: url.trim() || null,
        raw_text: mode === "text" ? rawText.trim() : null,
        title: title.trim() || null,
        company: company.trim() || null,
        location: location.trim() || null,
        salary: salary.trim() || null,
        min_match_score: minMatchScore,
        llm_provider: manualLLM.provider || null,
        llm_model: manualLLM.model.trim() || null,
      });
      setResult(created);
      setUrl("");
      setRawText("");
      setTitle("");
      setCompany("");
      setLocation("");
      setSalary("");
      onJobCreated(created);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "Error analizando la vacante manual."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs"
      >
        <div className="border-b border-slate-100 pb-3">
          <h2 className="text-base font-bold text-[#1B365D]">
            Carga Manual de Vacante (Fallback Texto o URL)
          </h2>
          <p className="text-xs text-slate-500">
            Ideal si un portal activa Cloudflare/CAPTCHA o si encontraste una oferta en LinkedIn/correo. Ejecuta exactamente el mismo motor de matching y generación PDF.
          </p>
        </div>

        {/* Selector de modo */}
        <div className="mt-4 inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1">
          <button
            type="button"
            disabled={submitting}
            onClick={() => setMode("text")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              mode === "text"
                ? "bg-[#1B365D] text-white shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <FileText className="h-3.5 w-3.5" />
            Pegar descripción (Texto)
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => setMode("url")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              mode === "url"
                ? "bg-[#1B365D] text-white shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Link2 className="h-3.5 w-3.5" />
            Extraer desde URL
          </button>
        </div>

        {error && (
          <div className="mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="mt-4 space-y-4">
          {mode === "url" ? (
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-700">
                URL de la vacante *
              </label>
              <input
                type="url"
                value={url}
                disabled={submitting}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://www.occ.com.mx/empleo/oferta/..."
                className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
              />
              <p className="mt-1 text-[11px] text-slate-500">
                Si la URL bloquea la descarga con Cloudflare/CAPTCHA, cambia a la pestaña "Pegar descripción (Texto)".
              </p>
            </div>
          ) : (
            <>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-700">
                  Descripción completa de la vacante *
                </label>
                <textarea
                  rows={8}
                  value={rawText}
                  disabled={submitting}
                  onChange={(e) => setRawText(e.target.value)}
                  placeholder="Pega aquí el texto completo de la oferta (requisitos, stack, modalidad, prestaciones)..."
                  className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  URL original (opcional, útil para deduplicar y abrir luego)
                </label>
                <input
                  type="url"
                  value={url}
                  disabled={submitting}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
                />
              </div>
            </>
          )}

          {/* Metadatos opcionales */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">
                Título del puesto (opcional)
              </label>
              <input
                type="text"
                value={title}
                disabled={submitting}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Ej. Senior .NET Engineer"
                className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">
                Empresa (opcional)
              </label>
              <input
                type="text"
                value={company}
                disabled={submitting}
                onChange={(e) => setCompany(e.target.value)}
                placeholder="Ej. Fintech MX"
                className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">
                Ubicación (opcional)
              </label>
              <input
                type="text"
                value={location}
                disabled={submitting}
                onChange={(e) => setLocation(e.target.value)}
                placeholder="Ej. Remoto México"
                className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">
                Salario (opcional)
              </label>
              <input
                type="text"
                value={salary}
                disabled={submitting}
                onChange={(e) => setSalary(e.target.value)}
                placeholder="Ej. $65,000 MXN"
                className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 items-end gap-4 border-t border-slate-100 pt-4 md:grid-cols-3">
            <div className="md:col-span-2">
              <LLMSelector
                providersResponse={providersResponse}
                value={manualLLM}
                onChange={(next) => {
                  llmTouchedRef.current = true;
                  setManualLLM(next);
                }}
                disabled={submitting}
                label="IA para análisis manual"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">
                Match mínimo:{" "}
                <span className="font-bold text-[#1B365D]">{minMatchScore}%</span>
              </label>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={minMatchScore}
                disabled={submitting}
                onChange={(e) => setMinMatchScore(Number(e.target.value))}
                className="mt-2 w-full accent-[#1B365D]"
              />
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
                <Sparkles className="h-4 w-4" />
              )}
              {submitting ? "Analizando vacante con IA..." : "Analizar y Guardar"}
            </button>
          </div>
        </div>
      </form>

      {/* Resultado inmediato */}
      {result && (
        <section className="rounded-xl border border-emerald-200 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                <span className="text-xs font-semibold uppercase tracking-wide text-emerald-800">
                  Vacante analizada y guardada
                </span>
                <PortalBadge portal={result.portal} />
                {result.match && (
                  <>
                    <ScoreBadge
                      score={result.match.match_score}
                      encaja={result.match.encaja}
                    />
                    <ModalityBadge modality={result.match.modalidad_detectada} />
                    <LanguageBadge language={result.match.idioma_detectado} />
                  </>
                )}
              </div>
              <h3 className="mt-2 text-lg font-bold text-slate-900">
                {result.title}
              </h3>
              <p className="text-sm text-slate-600">
                {result.company}
                {result.location_raw ? ` · ${result.location_raw}` : ""}
                {result.salary_raw ? ` · ${result.salary_raw}` : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {result.url && (
                <a
                  href={result.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Oferta original
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
              <button
                type="button"
                onClick={() => onOpenJobDetail(result)}
                className="inline-flex items-center gap-1.5 rounded-md bg-[#1B365D] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#152a49]"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Abrir detalle y generar CV / Carta
              </button>
            </div>
          </div>

          {result.match && (
            <div className="mt-4 space-y-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                <span>
                  Evidencia modalidad:{" "}
                  <strong className="italic text-slate-700">
                    "{result.match.evidencia_modalidad || "No especificada"}"
                  </strong>
                </span>
                <span className="font-mono">
                  IA: {result.match.llm_provider} / {result.match.llm_model}
                </span>
              </div>
              <p className="rounded-md bg-slate-50 p-3 text-slate-700">
                {result.match.razonamiento_breve}
              </p>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <div>
                  <div className="text-xs font-semibold text-emerald-800">
                    Skills coincidentes ({result.match.skills_coincidentes.length})
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {result.match.skills_coincidentes.map((s) => (
                      <span
                        key={s}
                        className="rounded bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800"
                      >
                        {s}
                      </span>
                    ))}
                  </div>
                </div>
                <div>
                  <div className="text-xs font-semibold text-amber-800">
                    Brechas detectadas ({result.match.brechas_detectadas.length})
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {result.match.brechas_detectadas.length > 0 ? (
                      result.match.brechas_detectadas.map((g) => (
                        <span
                          key={g}
                          className="rounded bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900"
                        >
                          {g}
                        </span>
                      ))
                    ) : (
                      <span className="text-xs text-slate-500">
                        Sin brechas relevantes.
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
