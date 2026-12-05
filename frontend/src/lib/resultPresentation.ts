import { runLabel, workflowTitle } from "./recordNames.ts";

type Row = Record<string, any>;
export type References = Record<string, { label: string; url: string }>;
type Node = { type: string; value?: string; url?: string; children?: Node[] };

export function resultMetrics(row: Row): Row {
  const evaluation = row.validation ?? row;
  const protocol = evaluation.protocol ?? row.protocol ?? {};
  const primary = evaluation.regional_metrics?.[protocol.region] ?? {};
  const result: Row = {};
  for (const layer of [evaluation, row, primary]) Object.assign(result, layer.metrics ?? {}, layer.metric_special_values ?? {});
  return result;
}

export function resultReferences(flows: Row[]): References {
  const references: References = {};
  for (const flow of flows) {
    references[flow.id] = { label: `${workflowTitle(flow)} · 第 ${flow.draft_revision} 版`, url: `evidence:workflow/${encodeURIComponent(flow.id)}` };
    for (const row of flow.report?.results ?? []) {
      if (!row.run_id) continue;
      references[row.run_id] = { label: [row.case_identity, runLabel(row, flow.plan?.library_id), row.seed == null ? null : `seed ${row.seed}`].filter(Boolean).join(" · "),
        url: `evidence:run/${encodeURIComponent(row.run_id)}` };
    }
  }
  return references;
}

/** Optional bare-ID linking; all authored tables, mathematics, code and existing links are preserved. */
export function remarkResults({ references = {}, linkBareIds = true }: { references?: References; linkBareIds?: boolean } = {}) {
  const ids = Object.keys(references).filter((id) => id && /^evidence:(?:\/\/)?(?:run|workflow|artifact|memory|evaluation)\//.test(references[id].url)).sort((a, b) => b.length - a.length);
  const pattern = ids.length && linkBareIds ? new RegExp(
    "(?<![\\p{L}\\p{N}_-])(?:" + ids.map((id) => id.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")(?![\\p{L}\\p{N}_-])", "gu") : null;
  const protectedNodes = new Set(["code", "inlineCode", "math", "inlineMath", "link", "linkReference", "definition", "image", "imageReference", "html"]);
  function visit(node: Node) {
    if (protectedNodes.has(node.type)) return;
    node.children = node.children?.flatMap((child): Node[] => {
      if (child.type === "text" && pattern) {
        const value = child.value ?? "";
        const parts: Node[] = []; let offset = 0;
        pattern.lastIndex = 0;
        for (const match of value.matchAll(pattern)) {
          const index = match.index ?? 0;
          if (index > offset) parts.push({ type: "text", value: value.slice(offset, index) });
          const ref = references[match[0]];
          parts.push({ type: "link", url: ref.url, children: [{ type: "text", value: ref.label }] });
          offset = index + match[0].length;
        }
        if (!parts.length) return [child];
        if (offset < value.length) parts.push({ type: "text", value: value.slice(offset) });
        return parts;
      }
      visit(child); return [child];
    });
  }
  return visit;
}

export function diagnosticDisplayLabel(display?: Row): string {
  if (!display) return "";
  const representation = display.representation === "magnitude" ? "幅值" : display.representation === "real" ? "实数" : display.representation;
  const selection = Object.entries(display.selection ?? {})
    .filter(([, value]) => value !== "all")
    .map(([axis, value]) => `${axis}=${value}`)
    .join(", ");
  return [
    `预览：${representation ?? "表示未声明"}`,
    selection && `切片 ${selection}`,
    display.evaluation_mode === "complex" && "指标使用完整复数数组；预览误差仅为当前幅值切片",
  ].filter(Boolean).join(" · ");
}
