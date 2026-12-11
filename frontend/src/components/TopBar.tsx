import {
  Briefcase,
  FilePlus2,
  ListChecks,
  RefreshCw,
  Search,
  Settings,
} from "lucide-react";
import type {
  HealthResponse,
  LLMProvidersResponse,
  LLMSelection,
} from "../types/api";
import { LLMSelector } from "./LLMSelector";

export type AppTab = "search" | "manual" | "results" | "config";

interface TopBarProps {
  activeTab: AppTab;
  onSelectTab: (tab: AppTab) => void;
  health: HealthResponse | null;
  healthError: string | null;
  healthLoading: boolean;
  onRefreshSystem: () => void;
  providersResponse: LLMProvidersResponse | null;
  globalLLM: LLMSelection;
  onChangeGlobalLLM: (next: LLMSelection) => void;
}

const TABS: { id: AppTab; label: string; icon: typeof Search }[] = [
  { id: "search", label: "Búsqueda", icon: Search },
  { id: "manual", label: "Carga Manual", icon: FilePlus2 },
  { id: "results", label: "Resultados", icon: ListChecks },
  { id: "config", label: "Config & Debug", icon: Settings },
];

function StatusDot({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-600"
      title={`${label}: ${ok ? "OK" : "No listo"}`}
    >
      <span
        className={`h-2 w-2 rounded-full ${ok ? "bg-emerald-500" : "bg-rose-500"}`}
      />
      {label}
    </span>
  );
}

export function TopBar({
  activeTab,
  onSelectTab,
  health,
  healthError,
  healthLoading,
  onRefreshSystem,
  providersResponse,
  globalLLM,
  onChangeGlobalLLM,
}: TopBarProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto max-w-7xl px-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3 py-3">
          {/* Brand */}
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#1B365D] text-white shadow-2xs">
              <Briefcase className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight text-[#1B365D] sm:text-base">
                JobHunt AI Matcher
              </h1>
              <p className="text-[11px] text-slate-500">
                Scraping MX · Matching · PDFs Harvard ATS (ES/EN)
              </p>
            </div>
          </div>

          {/* Live Health + Global LLM */}
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1.5">
              {healthError ? (
                <span className="inline-flex items-center gap-1.5 text-xs font-medium text-rose-700">
                  <span className="h-2 w-2 rounded-full bg-rose-600" />
                  Backend offline
                </span>
              ) : health ? (
                <>
                  <StatusDot ok={health.db_ok} label="DB" />
                  <StatusDot ok={health.fonts_ready} label="Fuentes" />
                  <StatusDot ok={health.playwright_ready} label="Playwright" />
                </>
              ) : (
                <span className="text-xs text-slate-500">Verificando API...</span>
              )}
              <button
                type="button"
                onClick={onRefreshSystem}
                disabled={healthLoading}
                className="ml-0.5 rounded p-0.5 text-slate-500 hover:bg-slate-200/70 hover:text-slate-800 disabled:opacity-50"
                title="Actualizar estado del backend y proveedores IA"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${healthLoading ? "animate-spin" : ""}`}
                />
              </button>
            </div>

            <LLMSelector
              providersResponse={providersResponse}
              value={globalLLM}
              onChange={onChangeGlobalLLM}
              compact
            />
          </div>
        </div>

        {/* Navigation tabs */}
        <nav className="-mb-px flex gap-1 overflow-x-auto" aria-label="Navegación principal">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                className={`inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors ${
                  active
                    ? "border-[#1B365D] text-[#1B365D]"
                    : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
                }`}
              >
                <Icon className="h-4 w-4" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
