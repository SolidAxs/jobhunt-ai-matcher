import {
  AlertCircle,
  Bug,
  CheckCircle2,
  Copy,
  ExternalLink,
  FileCode2,
  ImageOff,
  Loader2,
  RefreshCw,
  Save,
  Sliders,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { ErrorTypeBadge, PortalBadge } from "../components/Badges";
import { ApiError, apiClient } from "../services/api";
import type { CVConfigResponse, DebugArtifactInfo } from "../types/api";

type SubTab = "cv" | "synonyms" | "debug";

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

export function ConfigDebugPage() {
  const [subTab, setSubTab] = useState<SubTab>("cv");

  // CV Base YAML state
  const [cvMeta, setCvMeta] = useState<CVConfigResponse | null>(null);
  const [cvYaml, setCvYaml] = useState("");
  const [cvLoading, setCvLoading] = useState(false);
  const [cvSaving, setCvSaving] = useState(false);
  const [cvError, setCvError] = useState<string | null>(null);
  const [cvSuccess, setCvSuccess] = useState<string | null>(null);

  // Synonyms JSON state
  const [synonymsText, setSynonymsText] = useState("");
  const [synonymsCount, setSynonymsCount] = useState(0);
  const [synLoading, setSynLoading] = useState(false);
  const [synSaving, setSynSaving] = useState(false);
  const [synError, setSynError] = useState<string | null>(null);
  const [synSuccess, setSynSuccess] = useState<string | null>(null);

  // Debug Artifacts state
  const [artifacts, setArtifacts] = useState<DebugArtifactInfo[]>([]);
  const [debugLoading, setDebugLoading] = useState(false);
  const [debugError, setDebugError] = useState<string | null>(null);
  const [portalFilter, setPortalFilter] = useState("");
  const [brokenImages, setBrokenImages] = useState<Record<string, boolean>>({});
  const [lightboxArtifact, setLightboxArtifact] =
    useState<DebugArtifactInfo | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const loadCV = async () => {
    setCvLoading(true);
    setCvError(null);
    setCvSuccess(null);
    try {
      const resp = await apiClient.getCVConfig();
      setCvMeta(resp);
      setCvYaml(resp.raw_yaml);
    } catch (err) {
      setCvError(
        err instanceof ApiError ? err.detail : "Error cargando config/base_cv.yaml."
      );
    } finally {
      setCvLoading(false);
    }
  };

  const saveCV = async () => {
    setCvSaving(true);
    setCvError(null);
    setCvSuccess(null);
    try {
      const updated = await apiClient.updateCVConfig({ raw_yaml: cvYaml });
      setCvMeta(updated);
      setCvYaml(updated.raw_yaml);
      setCvSuccess(
        `base_cv.yaml validado y guardado correctamente (SHA-256: ${updated.hash.slice(0, 12)}).`
      );
    } catch (err) {
      setCvError(
        err instanceof ApiError
          ? err.detail
          : "Error de validación guardando base_cv.yaml."
      );
    } finally {
      setCvSaving(false);
    }
  };

  const loadSynonyms = async () => {
    setSynLoading(true);
    setSynError(null);
    setSynSuccess(null);
    try {
      const resp = await apiClient.getSynonymsConfig();
      setSynonymsText(JSON.stringify(resp.synonyms, null, 2));
      setSynonymsCount(Object.keys(resp.synonyms).length);
    } catch (err) {
      setSynError(
        err instanceof ApiError
          ? err.detail
          : "Error cargando config/synonyms_map.json."
      );
    } finally {
      setSynLoading(false);
    }
  };

  const saveSynonyms = async () => {
    setSynError(null);
    setSynSuccess(null);

    let parsed: unknown;
    try {
      parsed = JSON.parse(synonymsText);
    } catch (err) {
      setSynError(
        `Sintaxis JSON inválida: ${err instanceof Error ? err.message : String(err)}`
      );
      return;
    }

    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setSynError(
        'El formato debe ser un objeto JSON {"Tecnología": ["Sinónimo 1", "Sinónimo 2"]}.'
      );
      return;
    }

    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (!Array.isArray(v) || v.some((item) => typeof item !== "string")) {
        setSynError(
          `La clave "${k}" debe contener una lista de cadenas de texto (string[]).`
        );
        return;
      }
    }

    setSynSaving(true);
    try {
      const updated = await apiClient.updateSynonymsConfig({
        synonyms: parsed as Record<string, string[]>,
      });
      setSynonymsText(JSON.stringify(updated.synonyms, null, 2));
      setSynonymsCount(Object.keys(updated.synonyms).length);
      setSynSuccess(
        `synonyms_map.json validado y guardado (${Object.keys(updated.synonyms).length} claves).`
      );
    } catch (err) {
      setSynError(
        err instanceof ApiError
          ? err.detail
          : "Error guardando synonyms_map.json."
      );
    } finally {
      setSynSaving(false);
    }
  };

  const loadDebugArtifacts = async () => {
    setDebugLoading(true);
    setDebugError(null);
    setBrokenImages({});
    try {
      const resp = await apiClient.listDebugArtifacts();
      setArtifacts(resp.items);
    } catch (err) {
      setDebugError(
        err instanceof ApiError
          ? err.detail
          : "Error cargando evidencias de depuración."
      );
    } finally {
      setDebugLoading(false);
    }
  };

  useEffect(() => {
    if (subTab === "cv" && !cvMeta) void loadCV();
    if (subTab === "synonyms" && !synonymsText) void loadSynonyms();
    if (subTab === "debug") void loadDebugArtifacts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subTab]);

  const handleCopyPath = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId(null), 1500);
    } catch {
      // Clipboard no disponible
    }
  };

  const filteredArtifacts = portalFilter
    ? artifacts.filter((a) => a.portal === portalFilter)
    : artifacts;

  return (
    <div className="space-y-4">
      {/* Sub-navegación */}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setSubTab("cv")}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-xs font-semibold transition-colors ${
            subTab === "cv"
              ? "border-[#1B365D] bg-[#1B365D] text-white"
              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
          }`}
        >
          <FileCode2 className="h-4 w-4" />
          base_cv.yaml (Fuente de verdad)
        </button>
        <button
          type="button"
          onClick={() => setSubTab("synonyms")}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-xs font-semibold transition-colors ${
            subTab === "synonyms"
              ? "border-[#1B365D] bg-[#1B365D] text-white"
              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
          }`}
        >
          <Sliders className="h-4 w-4" />
          synonyms_map.json (ATS)
        </button>
        <button
          type="button"
          onClick={() => setSubTab("debug")}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-xs font-semibold transition-colors ${
            subTab === "debug"
              ? "border-[#1B365D] bg-[#1B365D] text-white"
              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
          }`}
        >
          <Bug className="h-4 w-4" />
          Evidencias de Scraping ({artifacts.length})
        </button>
      </div>

      {/* Editor base_cv.yaml */}
      {subTab === "cv" && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-base font-bold text-[#1B365D]">
                Editor de `config/base_cv.yaml`
              </h2>
              {cvMeta && (
                <p className="mt-0.5 text-xs text-slate-500">
                  Perfil: <strong>{cvMeta.config.personal_info.full_name}</strong> ·{" "}
                  {cvMeta.config.experience.length} experiencias ·{" "}
                  {cvMeta.config.hard_constraints.do_not_claim_production_experience.length}{" "}
                  reglas de veracidad · Hash{" "}
                  <span className="font-mono">{cvMeta.hash.slice(0, 12)}</span>
                </p>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void loadCV()}
                disabled={cvLoading || cvSaving}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${cvLoading ? "animate-spin" : ""}`} />
                Recargar
              </button>
              <button
                type="button"
                onClick={() => void saveCV()}
                disabled={cvLoading || cvSaving}
                className="inline-flex items-center gap-1.5 rounded-md bg-[#1B365D] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#152a49] disabled:opacity-50"
              >
                {cvSaving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                Validar y Guardar YAML
              </button>
            </div>
          </div>

          {cvError && (
            <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="whitespace-pre-wrap font-mono">{cvError}</div>
            </div>
          )}
          {cvSuccess && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{cvSuccess}</span>
            </div>
          )}

          <textarea
            rows={24}
            spellCheck={false}
            value={cvYaml}
            disabled={cvLoading || cvSaving}
            onChange={(e) => setCvYaml(e.target.value)}
            className="mt-4 w-full rounded-lg border border-slate-300 bg-slate-950 p-3.5 font-mono text-xs leading-relaxed text-slate-100 focus:border-[#1B365D] focus:outline-none disabled:opacity-60"
          />
        </section>
      )}

      {/* Editor synonyms_map.json */}
      {subTab === "synonyms" && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-base font-bold text-[#1B365D]">
                Editor de `config/synonyms_map.json`
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                {synonymsCount} claves canónicas de expansión ATS (solo se inyectan si existen en tu `base_cv.yaml`).
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void loadSynonyms()}
                disabled={synLoading || synSaving}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${synLoading ? "animate-spin" : ""}`} />
                Recargar
              </button>
              <button
                type="button"
                onClick={() => void saveSynonyms()}
                disabled={synLoading || synSaving}
                className="inline-flex items-center gap-1.5 rounded-md bg-[#1B365D] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#152a49] disabled:opacity-50"
              >
                {synSaving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                Validar y Guardar JSON
              </button>
            </div>
          </div>

          {synError && (
            <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="whitespace-pre-wrap font-mono">{synError}</div>
            </div>
          )}
          {synSuccess && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{synSuccess}</span>
            </div>
          )}

          <textarea
            rows={24}
            spellCheck={false}
            value={synonymsText}
            disabled={synLoading || synSaving}
            onChange={(e) => setSynonymsText(e.target.value)}
            className="mt-4 w-full rounded-lg border border-slate-300 bg-slate-950 p-3.5 font-mono text-xs leading-relaxed text-slate-100 focus:border-[#1B365D] focus:outline-none disabled:opacity-60"
          />
        </section>
      )}

      {/* Evidencias de scraping */}
      {subTab === "debug" && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h2 className="text-base font-bold text-[#1B365D]">
                Evidencias de Depuración (`storage/debug/`)
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Capturas PNG y volcados HTML guardados ante bloqueos Cloudflare, CAPTCHA, timeouts o cambios de DOM.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={portalFilter}
                onChange={(e) => setPortalFilter(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-[#1B365D] focus:outline-none"
              >
                <option value="">Todos los portales</option>
                <option value="occ">OCCMundial</option>
                <option value="computrabajo">Computrabajo</option>
                <option value="talenteca">Talenteca</option>
                <option value="indeed">Indeed MX</option>
              </select>
              <button
                type="button"
                onClick={() => void loadDebugArtifacts()}
                disabled={debugLoading}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${debugLoading ? "animate-spin" : ""}`}
                />
                Actualizar
              </button>
            </div>
          </div>

          {debugError && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{debugError}</span>
            </div>
          )}

          {debugLoading && artifacts.length === 0 ? (
            <div className="flex items-center justify-center py-12 text-sm text-slate-500">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Cargando evidencias...
            </div>
          ) : filteredArtifacts.length === 0 ? (
            <p className="py-10 text-center text-sm text-slate-500">
              No hay evidencias de fallo registradas. ¡Todos los scrapers corrieron limpios!
            </p>
          ) : (
            <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2">
              {filteredArtifacts.map((art) => {
                const screenshotUrl = art.screenshot_path
                  ? apiClient.getDebugArtifactScreenshotUrl(art.id)
                  : null;
                const isBroken = brokenImages[art.id] === true;

                return (
                  <article
                    key={art.id}
                    className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/50 p-4"
                  >
                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <PortalBadge portal={art.portal} />
                          <ErrorTypeBadge errorType={art.error_type} />
                        </div>
                        <span className="text-[11px] text-slate-500">
                          {formatDateTime(art.created_at)}
                        </span>
                      </div>

                      <p className="mt-2 text-xs font-medium text-slate-800">
                        {art.error_message}
                      </p>

                      <a
                        href={art.target_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="mt-1 inline-flex max-w-full items-center gap-1 truncate font-mono text-[11px] text-[#1B365D] hover:underline"
                      >
                        <span className="truncate">{art.target_url}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>

                      {/* Vista previa de captura PNG */}
                      {screenshotUrl && (
                        <div className="mt-3 overflow-hidden rounded-md border border-slate-200 bg-white">
                          {!isBroken ? (
                            <button
                              type="button"
                              onClick={() => setLightboxArtifact(art)}
                              className="group relative block w-full text-left"
                              title="Clic para ampliar captura"
                            >
                              <img
                                src={screenshotUrl}
                                alt={`Captura ${art.portal} (${art.error_type})`}
                                loading="lazy"
                                onError={() =>
                                  setBrokenImages((prev) => ({
                                    ...prev,
                                    [art.id]: true,
                                  }))
                                }
                                className="h-44 w-full object-cover object-top transition-opacity group-hover:opacity-90"
                              />
                              <span className="absolute right-2 bottom-2 rounded bg-slate-900/75 px-2 py-0.5 text-[10px] font-medium text-white">
                                Ampliar PNG
                              </span>
                            </button>
                          ) : (
                            <div className="flex items-center gap-2 p-3 text-xs text-slate-500">
                              <ImageOff className="h-4 w-4 shrink-0" />
                              <span>La captura ya no existe en disco.</span>
                            </div>
                          )}
                        </div>
                      )}
                    </div>

                    {/* Rutas en disco */}
                    <div className="mt-3 space-y-1 border-t border-slate-200/80 pt-2.5 text-[11px] text-slate-600">
                      {art.screenshot_path && (
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono">
                            PNG: {art.screenshot_path}
                          </span>
                          <button
                            type="button"
                            onClick={() =>
                              void handleCopyPath(
                                `${art.id}-png`,
                                art.screenshot_path!
                              )
                            }
                            className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] hover:bg-slate-100"
                          >
                            <Copy className="h-3 w-3" />
                            {copiedId === `${art.id}-png` ? "Copiado" : "Copiar"}
                          </button>
                        </div>
                      )}
                      {art.html_path && (
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono">
                            HTML: {art.html_path}
                          </span>
                          <button
                            type="button"
                            onClick={() =>
                              void handleCopyPath(
                                `${art.id}-html`,
                                art.html_path!
                              )
                            }
                            className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] hover:bg-slate-100"
                          >
                            <Copy className="h-3 w-3" />
                            {copiedId === `${art.id}-html` ? "Copiado" : "Copiar"}
                          </button>
                        </div>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* Lightbox para captura ampliada */}
      {lightboxArtifact && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/75 p-4"
          onClick={() => setLightboxArtifact(null)}
        >
          <div
            className="max-h-[90vh] w-full max-w-5xl overflow-auto rounded-xl bg-white p-4 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-3 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <PortalBadge portal={lightboxArtifact.portal} />
                <ErrorTypeBadge errorType={lightboxArtifact.error_type} />
                <span className="text-xs text-slate-600">
                  {lightboxArtifact.screenshot_path}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setLightboxArtifact(null)}
                className="rounded p-1 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <img
              src={apiClient.getDebugArtifactScreenshotUrl(lightboxArtifact.id)}
              alt="Captura ampliada de depuración"
              className="w-full rounded border border-slate-200"
            />
          </div>
        </div>
      )}
    </div>
  );
}
