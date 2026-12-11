import { AlertTriangle, Cpu } from "lucide-react";
import type {
  LLMProvidersResponse,
  LLMProviderType,
  LLMSelection,
} from "../types/api";

interface LLMSelectorProps {
  providersResponse: LLMProvidersResponse | null;
  value: LLMSelection;
  onChange: (next: LLMSelection) => void;
  disabled?: boolean;
  compact?: boolean;
  showModelInput?: boolean;
  label?: string;
}

export function LLMSelector({
  providersResponse,
  value,
  onChange,
  disabled = false,
  compact = false,
  showModelInput = true,
  label = "Proveedor IA",
}: LLMSelectorProps) {
  const configuredProviders =
    providersResponse?.providers.filter((p) => p.configured) ?? [];

  const activeProvider = configuredProviders.find(
    (p) => p.provider === value.provider
  );

  if (!providersResponse) {
    return (
      <div className="inline-flex items-center gap-1.5 text-xs text-slate-500">
        <Cpu className="h-3.5 w-3.5" />
        <span>Cargando proveedores IA...</span>
      </div>
    );
  }

  if (configuredProviders.length === 0) {
    return (
      <div
        className="inline-flex items-center gap-1.5 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs text-amber-800"
        title="Configura al menos una API key en backend/.env o activa OLLAMA_ENABLED=true"
      >
        <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
        <span>Sin proveedores IA configurados en backend/.env</span>
      </div>
    );
  }

  const handleProviderChange = (nextProvider: string) => {
    onChange({
      provider: nextProvider as LLMProviderType,
      model: "",
    });
  };

  if (compact) {
    return (
      <div className="flex items-center gap-2">
        <label className="sr-only" htmlFor="global-llm-provider">
          {label}
        </label>
        <div className="flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1 shadow-2xs">
          <Cpu className="h-3.5 w-3.5 text-[#1B365D]" />
          <select
            id="global-llm-provider"
            value={value.provider}
            disabled={disabled}
            onChange={(e) => handleProviderChange(e.target.value)}
            className="bg-transparent text-xs font-medium text-slate-800 focus:outline-none disabled:opacity-50"
          >
            {configuredProviders.map((prov) => (
              <option key={prov.provider} value={prov.provider}>
                {prov.label}
                {prov.provider === providersResponse.default_provider ? " (Default)" : ""}
              </option>
            ))}
          </select>
        </div>
        {showModelInput && (
          <input
            type="text"
            value={value.model}
            disabled={disabled}
            onChange={(e) => onChange({ ...value, model: e.target.value })}
            placeholder={activeProvider?.default_model ?? "Modelo por defecto"}
            title="Opcional: sobrescribir modelo del proveedor seleccionado"
            className="w-44 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-700 placeholder:text-slate-400 focus:border-[#1B365D] focus:outline-none disabled:opacity-50"
          />
        )}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
      <div>
        <label className="mb-1 block text-xs font-medium text-slate-700">
          {label}
        </label>
        <select
          value={value.provider}
          disabled={disabled}
          onChange={(e) => handleProviderChange(e.target.value)}
          className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 focus:border-[#1B365D] focus:outline-none disabled:bg-slate-100 disabled:opacity-60"
        >
          {configuredProviders.map((prov) => (
            <option key={prov.provider} value={prov.provider}>
              {prov.label} — {prov.default_model}
            </option>
          ))}
        </select>
      </div>
      {showModelInput && (
        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            Modelo (opcional)
          </label>
          <input
            type="text"
            value={value.model}
            disabled={disabled}
            onChange={(e) => onChange({ ...value, model: e.target.value })}
            placeholder={activeProvider?.default_model ?? "Usa el modelo por defecto"}
            className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 focus:border-[#1B365D] focus:outline-none disabled:bg-slate-100 disabled:opacity-60"
          />
        </div>
      )}
    </div>
  );
}
