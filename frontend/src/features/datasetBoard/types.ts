import type { Json } from "../../lib/api";

export const DOMAIN_SHORT_LABELS: Record<string, string> = {
  usct: "USCT",
  ct: "CT",
  mri: "MRI",
  deconvolution: "反卷积",
  fttt: "FTTT",
  eit: "EIT",
};

export function modalityBadgeLabel(libraryId?: string): string {
  const key = (libraryId ?? "").toLowerCase();
  return DOMAIN_SHORT_LABELS[key] ?? (libraryId?.toUpperCase() || "DATA");
}

export type Dataset = Json & {
  id: string;
  project_id: string;
  name: string;
  kind?: string;
  library_id?: string;
  visibility?: string;
  source_attachment?: unknown;
  archived?: boolean;
  revision?: number;
};

export type HighlightItem = {
  label: string;
  value: string;
  hint?: string | null;
};

export type ArrayDetail = {
  name: string;
  role: "observation" | "geometry" | "mask" | "physics" | "truth" | "other";
  role_label: string;
  estimated_bytes: number | null;
  summary: string;
  protected: boolean;
  shape?: number[] | null;
  dtype?: string | null;
};

export type DraftPreset = {
  library_id: "ct" | "mri" | "deconvolution" | "usct" | "fttt" | "eit";
  dataset: {
    kind: string;
    asset_id: string;
  };
  observation?: {
    strategy: string;
    domain: string;
  };
};

export type DatasetCompatibility = {
  library_ready: boolean;
  provider_id: string;
  provider_label?: string;
  can_create_draft: boolean;
  suggested_workflows: string[];
  draft_preset: DraftPreset | null;
  notes: string[];
};

export type CtCaseDetail = {
  case_id: string;
  dimension?: number | null;
  modality?: string;
  geometry_summary: HighlightItem[];
  measurement_summary: HighlightItem[];
  reference_summary: {
    available: boolean;
    quantity?: string | null;
    unit?: string | null;
    data_range?: number | null;
    truth_protected: boolean;
  };
  arrays: ArrayDetail[];
};

export type DatasetOverview = {
  kind: "cases" | "arrays" | "files" | "metadata";
  file_format: string;
  file_bytes: number;
  case_count?: number;
  file_count?: number;
  columns: { key: string; label: string }[];
  rows: Record<string, unknown>[];
  truncated: boolean;
  source_name?: string;
  source_path?: string;
  dataset_kind?: string;
  dataset_kind_label?: string;
  library_id?: string;
  data_role?: string;
  data_role_label?: string;
  reference_status?: "available" | "unavailable" | "unknown";
  preview_available?: boolean;
  highlights?: HighlightItem[];
  array_details?: ArrayDetail[];
  warnings?: string[];
  compatibility?: DatasetCompatibility;
  case_detail?: CtCaseDetail | null;
  case_detail_supported?: boolean;
};

export type PublicDatasetLink = {
  label: string;
  url: string;
};

export type PublicDatasetTaxonomy = {
  label: string;
  values: string[];
};

export type PublicDatasetHighlight = {
  label: string;
  emphasis: string;
  detail?: string;
};

export type PublicDatasetEntry = {
  id: string;
  name: string;
  full_name: string;
  domain: string;
  data_role: string;
  data_role_label: string;
  access_mode: "open_download" | "request_access" | "builtin_script";
  access_label: string;
  summary: string;
  highlights?: PublicDatasetHighlight[];
  scale: string;
  format: string;
  taxonomy: PublicDatasetTaxonomy[];
  mount_guide: string;
  license: string;
  links: PublicDatasetLink[];
};

export type PublicDatasetCatalogData = {
  schema_version: string;
  domains: { id: string; label: string }[];
  datasets: PublicDatasetEntry[];
};
