// Tipos TypeScript 1:1 con los schemas Pydantic v2 del backend FastAPI.

export type LLMProviderType = "gemini" | "groq" | "openrouter" | "openai" | "ollama";
export type SearchPortalType = "occ" | "indeed" | "computrabajo" | "talenteca";
export type PortalType = SearchPortalType | "manual";
export type SourceModeType = "scrape" | "manual_url" | "manual_text";
export type TrackingStatus = "pendiente" | "postulado" | "descartado";
export type ModalityType = "remoto" | "hibrido" | "presencial" | "no_especificado";
export type JobLanguageType = "es" | "en" | "bilingue";
export type SearchLanguageFilter = "es" | "en" | "both";
export type SearchRunStatus = "queued" | "running" | "completed" | "partial_error" | "failed";
export type ScrapeErrorType = "captcha" | "cloudflare" | "timeout" | "selector_changed" | "http_error";
export type OutputLanguageMode = "both" | "es" | "en";
export type DocumentLanguage = "es" | "en";
export type DocumentType = "cv" | "cover_letter";
export type ATSMode = "invisible_layer" | "safe_natural";
export type JobSortBy = "match_score" | "created_at";

export interface LLMSelection {
  provider: LLMProviderType | "";
  model: string;
}

// ---------------------------------------------------------------------------
// Health & LLM Providers
// ---------------------------------------------------------------------------

export interface HealthResponse {
  status: "ok" | "degraded";
  db_ok: boolean;
  fonts_ready: boolean;
  default_llm_provider: LLMProviderType;
  playwright_ready: boolean;
}

export interface LLMProviderStatus {
  provider: LLMProviderType;
  label: string;
  default_model: string;
  configured: boolean;
  is_local: boolean;
}

export interface LLMProvidersResponse {
  default_provider: LLMProviderType;
  fallback_order: LLMProviderType[];
  providers: LLMProviderStatus[];
}

// ---------------------------------------------------------------------------
// Config (base_cv.yaml & synonyms_map.json)
// ---------------------------------------------------------------------------

export interface PersonalInfo {
  full_name: string;
  headline_es: string;
  headline_en: string;
  email: string;
  phone: string;
  location: string;
  linkedin: string;
  portfolio: string;
  years_of_experience: number;
  tech_lead_years: string;
}

export interface JobPreferences {
  target_roles: string[];
  modalities_preferred: string[];
  salary_expectation_mxn_gross: string;
  salary_expectation_mxn_net: string;
  availability: string;
}

export interface BilingualSummary {
  es: string;
  en: string;
}

export interface DetailedSkill {
  name: string;
  level: string;
  years?: number | null;
  notes?: string | null;
}

export interface SkillsConfig {
  backend: DetailedSkill[];
  frontend: DetailedSkill[];
  databases: DetailedSkill[];
  cloud_and_devops: DetailedSkill[];
  architecture_and_messaging: string[];
  integrations_and_tools: string[];
}

export interface ExperienceItem {
  company: string;
  role: string;
  period: string;
  location: string;
  highlights: string[];
  tech_stack: string[];
}

export interface FeaturedProject {
  name: string;
  url: string;
  year: string;
  description: string;
  tech_stack: string[];
}

export interface EducationItem {
  degree: string;
  institution: string;
  status: string;
}

export interface CertificationItem {
  name: string;
  issuer: string;
}

export interface LanguageItem {
  language: string;
  level: string;
}

export interface HardConstraints {
  do_not_claim_production_experience: string[];
  transferable_bridges: Record<string, string>;
}

export interface BaseCVConfig {
  schema_version: string;
  last_updated: string;
  personal_info: PersonalInfo;
  job_preferences: JobPreferences;
  summaries: BilingualSummary;
  skills: SkillsConfig;
  experience: ExperienceItem[];
  featured_projects: FeaturedProject[];
  education: EducationItem[];
  certifications: CertificationItem[];
  languages: LanguageItem[];
  hard_constraints: HardConstraints;
}

export interface CVConfigResponse {
  config: BaseCVConfig;
  raw_yaml: string;
  hash: string;
}

export interface CVConfigUpdateRequest {
  raw_yaml?: string;
  config?: BaseCVConfig;
}

export interface SynonymsResponse {
  synonyms: Record<string, string[]>;
}

export interface SynonymsUpdateRequest {
  synonyms: Record<string, string[]>;
}

// ---------------------------------------------------------------------------
// Jobs, Matching & Documents
// ---------------------------------------------------------------------------

export interface JobMatchDetail {
  id: string;
  job_offer_id: string;
  cv_config_hash: string;
  llm_provider: LLMProviderType;
  llm_model: string;
  match_score: number;
  encaja: boolean;
  modalidad_detectada: ModalityType;
  evidencia_modalidad: string;
  idioma_detectado: JobLanguageType;
  skills_coincidentes: string[];
  brechas_detectadas: string[];
  transferable_bridges_aplicables: string[];
  razonamiento_breve: string;
  created_at: string;
}

export interface GeneratedDocumentInfo {
  id: string;
  job_offer_id: string;
  doc_type: DocumentType;
  language: DocumentLanguage;
  ats_mode: ATSMode;
  llm_provider: LLMProviderType;
  llm_model: string;
  output_dir: string;
  file_name: string;
  file_path: string;
  keywords_injected: string[];
  plain_text?: string | null;
  file_size_bytes: number;
  created_at: string;
}

export interface JobOfferListItem {
  id: string;
  search_run_id: string | null;
  portal: PortalType;
  source_mode: SourceModeType;
  url: string | null;
  title: string;
  company: string;
  salary_raw: string | null;
  location_raw: string | null;
  published_at_raw: string | null;
  tracking_status: TrackingStatus;
  user_notes: string | null;
  created_at: string;
  updated_at: string;
  match: JobMatchDetail | null;
  documents_count: number;
}

export interface JobOfferDetail extends JobOfferListItem {
  description_full: string;
  documents: GeneratedDocumentInfo[];
}

export interface JobListResponse {
  items: JobOfferListItem[];
  total: number;
}

export interface JobListFilters {
  min_score?: number;
  modality?: ModalityType | "";
  language?: JobLanguageType | "";
  portal?: PortalType | "";
  tracking_status?: TrackingStatus | "";
  search_run_id?: string;
  q?: string;
  sort_by?: JobSortBy;
}

export interface ManualJobRequest {
  mode: "text" | "url";
  url?: string | null;
  title?: string | null;
  company?: string | null;
  location?: string | null;
  salary?: string | null;
  raw_text?: string | null;
  min_match_score?: number;
  llm_provider?: LLMProviderType | null;
  llm_model?: string | null;
}

export interface RematchRequest {
  min_match_score?: number;
  llm_provider?: LLMProviderType | null;
  llm_model?: string | null;
}

export interface TrackingStatusUpdate {
  tracking_status: TrackingStatus;
  user_notes?: string | null;
}

export interface GenerateDocumentsRequest {
  output_language: OutputLanguageMode;
  ats_mode: ATSMode;
  regenerate?: boolean;
  llm_provider?: LLMProviderType | null;
  llm_model?: string | null;
}

export interface GenerationBundleResponse {
  job_id: string;
  output_dir: string;
  documents: GeneratedDocumentInfo[];
}

// ---------------------------------------------------------------------------
// Search Runs & Debug Artifacts
// ---------------------------------------------------------------------------

export interface PortalProgress {
  status: "queued" | "running" | "completed" | "error";
  found: number;
  new: number;
  matched: number;
  error: string | null;
  error_type: string | null;
}

export interface SearchRunRequest {
  keywords: string[];
  portals: SearchPortalType[];
  language_filter: SearchLanguageFilter;
  modalities: ModalityType[];
  min_match_score: number;
  max_per_portal: number;
  headless: boolean;
  llm_provider?: LLMProviderType | null;
  llm_model?: string | null;
}

export interface SearchRunAcceptedResponse {
  run_id: string;
  status: "queued";
}

export interface DebugArtifactInfo {
  id: string;
  search_run_id: string | null;
  portal: string;
  target_url: string;
  error_type: ScrapeErrorType;
  error_message: string;
  screenshot_path: string | null;
  html_path: string | null;
  created_at: string;
}

export interface SearchRunSummary {
  id: string;
  keywords: string[];
  portals: string[];
  language_filter: SearchLanguageFilter;
  modalities_filter: string[];
  min_match_score: number;
  headless: boolean;
  status: SearchRunStatus;
  portal_status: Record<string, PortalProgress>;
  total_found: number;
  total_new: number;
  total_matched: number;
  started_at: string;
  finished_at: string | null;
}

export interface SearchRunDetail extends SearchRunSummary {
  debug_artifacts: DebugArtifactInfo[];
}

export interface SearchRunListResponse {
  items: SearchRunSummary[];
  total: number;
}

export interface DebugArtifactListResponse {
  items: DebugArtifactInfo[];
  total: number;
}

export interface IndeedCDPStatusResponse {
  configured: boolean;
  connected: boolean;
  cdp_url: string | null;
  browser: string | null;
}
