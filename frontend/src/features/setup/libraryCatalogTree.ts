import type { Json } from "../../lib/api.ts";
import {
  CANONICAL_FAMILY_ORDER,
  VARIANT_PRIORITY,
  formatVariantLabel,
  workflowAlgorithm,
} from "../../lib/algorithmNames.ts";
import {
  algorithmKey,
  imagingModalities,
  installationLibrary,
  modalityLabels,
} from "../../lib/imagingLibraries.ts";

export { formatVariantLabel };

export type CatalogLibraryId = "ct" | "usct" | "fttt" | "eit";

export interface CatalogMethodItem {
  key: string;
  libraryId: string;
  algorithmId: string;
  variant: string;
  variants: string[];
  variantLabels: string[];
  shortName: string;
  subtitleZh: string;
  label: string;
  english: string;
  family: string;
  entry: Json;
  entries: Json[];
}

export interface CatalogFamilyGroup {
  id: string;
  name: string;
  items: CatalogMethodItem[];
  algorithmCount: number;
  variantCount: number;
}

export interface ModalityCatalogBranch {
  id: string;
  label: string;
  algorithmCount: number;
  variantCount: number;
  families: CatalogFamilyGroup[];
  items: CatalogMethodItem[];
  entries: Json[];
}

export interface FamilyHighlight {
  id: string;
  name: string;
  algorithmCount: number;
  itemCount: number;
  variantCount: number;
}

export interface ModalityBadge {
  id: string;
  label: string;
  algorithmCount: number;
  variantCount: number;
}

export interface LibraryCatalogTree {
  libraryId: CatalogLibraryId;
  totalAlgorithmCount: number;
  totalVariantCount: number;
  branches: ModalityCatalogBranch[];
  entries: Json[];
}

export interface LibraryOverviewSummary {
  modalityBadges: ModalityBadge[];
  familyHighlights: FamilyHighlight[];
}

const RAW_FAMILY_LABELS: Record<string, string> = {
  analytical: "解析重建",
  analytical_3d: "解析重建",
  iterative: "代数与最小二乘",
  statistical: "统计重建",
  variational: "正则化与优化",
  constrained_variational: "约束全变分",
  deep: "深度学习与扩散模型",
  straight_ray: "直线射线走时层析",
  eikonal: "弯曲射线走时层析",
  ray_born: "Born 散射反演",
  full_wave: "全波形反演",
};

function uniqueStrings(values: Array<string | undefined | null>): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    if (!value) continue;
    const trimmed = String(value).trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

export function normalizeFamilyName(
  libraryId: string,
  algorithmId: string,
  rawFamily?: string | null,
  variant?: string | null,
): string {
  const resolved = workflowAlgorithm(libraryId, algorithmId, variant);
  if (resolved.group) return resolved.group;

  const trimmed = (rawFamily ?? "").trim();
  if (!trimmed) return "其他方法";

  const lowered = trimmed.toLowerCase();
  if (RAW_FAMILY_LABELS[lowered]) return RAW_FAMILY_LABELS[lowered];

  // Backend discovery falls back to setting `family = algorithm_id` when no
  // curated family exists; fold those raw identifiers into "其他方法".
  if (lowered === algorithmId.trim().toLowerCase()) return "其他方法";

  return trimmed;
}

function sortModalityEntries(modalityId: string, entries: Json[]): Json[] {
  const priority = VARIANT_PRIORITY[modalityId] ?? [];
  return [...entries].sort((a, b) => {
    const va = String(a.variant ?? "").trim();
    const vb = String(b.variant ?? "").trim();
    const ai = priority.indexOf(va);
    const bi = priority.indexOf(vb);
    const rankA = ai === -1 ? priority.length : ai;
    const rankB = bi === -1 ? priority.length : bi;
    if (rankA !== rankB) return rankA - rankB;
    return va.localeCompare(vb);
  });
}

function buildMethodItemsForModality(
  modalityId: string,
  entries: Json[],
): CatalogMethodItem[] {
  // Unify deduplication by algorithm_id across all 4 modalities (CT geometries,
  // USCT Born physical models, MRI sampling trajectories, deconvolution boundaries)
  // while preserving all variant entries and labels for detail inspection.
  const grouped = new Map<string, Json[]>();
  for (const entry of entries) {
    const algId = String(entry.algorithm_id ?? "");
    const bucket = grouped.get(algId);
    if (bucket) {
      bucket.push(entry);
    } else {
      grouped.set(algId, [entry]);
    }
  }

  const items: CatalogMethodItem[] = [];
  for (const [algorithmId, rawGroup] of grouped) {
    const ordered = sortModalityEntries(modalityId, rawGroup);
    const representative = ordered[0];
    const variants = uniqueStrings(
      ordered.map((row) => (row.variant ? String(row.variant) : "")),
    );
    const variantLabels = uniqueStrings(
      variants.map((v) => formatVariantLabel(modalityId, v)),
    );
    const fallbackName = String(
      representative.display_name ?? representative.name ?? "",
    ).trim();
    const display = workflowAlgorithm(
      modalityId,
      algorithmId,
      undefined,
      fallbackName || undefined,
    );
    const family = normalizeFamilyName(
      modalityId,
      algorithmId,
      representative.family,
      representative.variant,
    );
    const shortName = display.short_name;
    const subtitleZh = display.subtitle_zh;
    const label = subtitleZh ? `${shortName} · ${subtitleZh}` : shortName;
    const english = display.formal_name_en || shortName;

    items.push({
      key: algorithmKey(representative),
      libraryId: modalityId,
      algorithmId,
      variant: String(representative.variant ?? ""),
      variants,
      variantLabels,
      shortName,
      subtitleZh,
      label,
      english,
      family,
      entry: representative,
      entries: ordered,
    });
  }

  return items;
}

function sortFamilyNames(modalityId: string, names: string[]): string[] {
  const order = CANONICAL_FAMILY_ORDER[modalityId] ?? [];
  return [...names].sort((a, b) => {
    if (a === "其他方法" && b !== "其他方法") return 1;
    if (b === "其他方法" && a !== "其他方法") return -1;
    const ai = order.indexOf(a);
    const bi = order.indexOf(b);
    if (ai !== -1 && bi !== -1) return ai - bi;
    if (ai !== -1) return -1;
    if (bi !== -1) return 1;
    return a.localeCompare(b, "zh-CN");
  });
}

function buildModalityBranch(
  modalityId: string,
  entries: Json[],
): ModalityCatalogBranch {
  const items = buildMethodItemsForModality(modalityId, entries);
  const byFamily = new Map<string, CatalogMethodItem[]>();
  for (const item of items) {
    const list = byFamily.get(item.family);
    if (list) {
      list.push(item);
    } else {
      byFamily.set(item.family, [item]);
    }
  }

  const orderedNames = sortFamilyNames(modalityId, [...byFamily.keys()]);
  const families: CatalogFamilyGroup[] = orderedNames.map((name) => {
    const familyItems = byFamily.get(name) ?? [];
    const algorithmCount = new Set(familyItems.map((i) => i.algorithmId)).size;
    const variantCount = familyItems.reduce(
      (sum, item) => sum + item.entries.length,
      0,
    );
    return {
      id: `${modalityId}:${name}`,
      name,
      items: familyItems,
      algorithmCount,
      variantCount,
    };
  });

  const algorithmCount = new Set(
    entries.map((entry) => String(entry.algorithm_id ?? "")),
  ).size;

  return {
    id: modalityId,
    label: modalityLabels[modalityId] ?? modalityId,
    algorithmCount,
    variantCount: entries.length,
    families,
    items,
    entries,
  };
}

export function buildLibraryCatalogTree(
  catalog: Json[],
  libraryId: CatalogLibraryId,
): LibraryCatalogTree {
  const libraryEntries = catalog.filter(
    (entry) => installationLibrary(String(entry.library_id ?? "")) === libraryId,
  );
  const modalityIds =
    libraryId === "ct" ? [...imagingModalities] : [libraryId];

  const branches = modalityIds.map((modalityId) =>
    buildModalityBranch(
      modalityId,
      libraryEntries.filter((entry) => entry.library_id === modalityId),
    ),
  );

  const totalAlgorithmCount = new Set(
    libraryEntries.map(
      (entry) => `${entry.library_id ?? ""}:${entry.algorithm_id ?? ""}`,
    ),
  ).size;

  return {
    libraryId,
    totalAlgorithmCount,
    totalVariantCount: libraryEntries.length,
    branches,
    entries: libraryEntries,
  };
}

export function getModalityBranch(
  tree: LibraryCatalogTree,
  modalityId: string,
): ModalityCatalogBranch | undefined {
  return (
    tree.branches.find((branch) => branch.id === modalityId) ?? tree.branches[0]
  );
}

export function summarizeLibraryOverview(
  tree: LibraryCatalogTree,
  activeModality?: string,
): LibraryOverviewSummary {
  const modalityBadges: ModalityBadge[] = tree.branches.map((branch) => ({
    id: branch.id,
    label: branch.label,
    algorithmCount: branch.algorithmCount,
    variantCount: branch.variantCount,
  }));

  const targetBranch = activeModality
    ? getModalityBranch(tree, activeModality)
    : tree.branches[0];

  const familyHighlights: FamilyHighlight[] = (
    targetBranch?.families ?? []
  ).map((family) => ({
    id: family.id,
    name: family.name,
    algorithmCount: family.algorithmCount,
    itemCount: family.items.length,
    variantCount: family.variantCount,
  }));

  return { modalityBadges, familyHighlights };
}
