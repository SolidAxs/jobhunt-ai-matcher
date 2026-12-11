import type {
  JobLanguageType,
  ModalityType,
  PortalType,
  ScrapeErrorType,
  SearchRunStatus,
  TrackingStatus,
} from "../types/api";

const PORTAL_LABELS: Record<string, string> = {
  occ: "OCCMundial",
  indeed: "Indeed MX",
  computrabajo: "Computrabajo",
  talenteca: "Talenteca",
  manual: "Manual",
};

const MODALITY_STYLES: Record<ModalityType, { label: string; cls: string }> = {
  remoto: { label: "Remoto", cls: "bg-emerald-50 text-emerald-800 border-emerald-200" },
  hibrido: { label: "Híbrido", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  presencial: { label: "Presencial", cls: "bg-rose-50 text-rose-800 border-rose-200" },
  no_especificado: { label: "No especificado", cls: "bg-slate-100 text-slate-600 border-slate-200" },
};

const LANGUAGE_LABELS: Record<JobLanguageType, string> = {
  es: "Español",
  en: "Inglés",
  bilingue: "Bilingüe",
};

const TRACKING_STYLES: Record<TrackingStatus, { label: string; cls: string }> = {
  pendiente: { label: "Pendiente", cls: "bg-slate-100 text-slate-700 border-slate-300" },
  postulado: { label: "Postulado", cls: "bg-blue-50 text-blue-800 border-blue-200" },
  descartado: { label: "Descartado", cls: "bg-zinc-100 text-zinc-500 border-zinc-200" },
};

const RUN_STATUS_STYLES: Record<SearchRunStatus, { label: string; cls: string }> = {
  queued: { label: "En cola", cls: "bg-slate-100 text-slate-700 border-slate-200" },
  running: { label: "En ejecución", cls: "bg-blue-50 text-blue-700 border-blue-200" },
  completed: { label: "Completada", cls: "bg-emerald-50 text-emerald-800 border-emerald-200" },
  partial_error: { label: "Parcial (con alertas)", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  failed: { label: "Fallida", cls: "bg-rose-50 text-rose-800 border-rose-200" },
};

const ERROR_TYPE_STYLES: Record<ScrapeErrorType, string> = {
  cloudflare: "bg-orange-50 text-orange-800 border-orange-200",
  captcha: "bg-rose-50 text-rose-800 border-rose-200",
  timeout: "bg-amber-50 text-amber-800 border-amber-200",
  selector_changed: "bg-purple-50 text-purple-800 border-purple-200",
  http_error: "bg-red-50 text-red-800 border-red-200",
};

export function getPortalLabel(portal: PortalType | string): string {
  return PORTAL_LABELS[portal] ?? portal;
}

export function ScoreBadge({ score, encaja }: { score: number; encaja?: boolean }) {
  let cls = "bg-rose-50 text-rose-800 border-rose-200";
  if (score >= 80) {
    cls = "bg-emerald-50 text-emerald-800 border-emerald-200";
  } else if (score >= 65) {
    cls = "bg-amber-50 text-amber-800 border-amber-200";
  }
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-semibold tabular-nums ${cls}`}
      title={encaja !== undefined ? (encaja ? "Cumple filtros" : "Por debajo de filtros") : undefined}
    >
      {score}%
    </span>
  );
}

export function ModalityBadge({ modality }: { modality: ModalityType }) {
  const cfg = MODALITY_STYLES[modality] ?? MODALITY_STYLES.no_especificado;
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${cfg.cls}`}>
      {cfg.label}
    </span>
  );
}

export function LanguageBadge({ language }: { language: JobLanguageType }) {
  return (
    <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
      {LANGUAGE_LABELS[language] ?? language}
    </span>
  );
}

export function PortalBadge({ portal }: { portal: PortalType | string }) {
  return (
    <span className="inline-flex items-center rounded-md border border-slate-200 bg-white px-2 py-0.5 text-xs font-medium text-slate-700">
      {getPortalLabel(portal)}
    </span>
  );
}

export function TrackingBadge({ status }: { status: TrackingStatus }) {
  const cfg = TRACKING_STYLES[status] ?? TRACKING_STYLES.pendiente;
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${cfg.cls}`}>
      {cfg.label}
    </span>
  );
}

export function RunStatusBadge({ status }: { status: SearchRunStatus }) {
  const cfg = RUN_STATUS_STYLES[status] ?? RUN_STATUS_STYLES.queued;
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${cfg.cls}`}>
      {status === "running" && (
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-600" />
      )}
      {cfg.label}
    </span>
  );
}

export function ErrorTypeBadge({ errorType }: { errorType: ScrapeErrorType }) {
  const cls = ERROR_TYPE_STYLES[errorType] ?? "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-xs font-medium ${cls}`}>
      {errorType}
    </span>
  );
}
