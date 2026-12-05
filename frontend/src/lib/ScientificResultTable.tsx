import { useMemo, useState } from "react";
import { Award, CheckCircle2, Clock, XCircle } from "lucide-react";
import { CopyButton } from "./Markdown";
import { formatNumber, exactNumber, regionLabels, resultMetricKeys, metricLabel } from "./numberDisplay";
import { resultMetrics } from "./resultPresentation";
import { metricUnit } from "./workflowState";
import { runLabel } from "./recordNames";

type Row = Record<string, any>;
const STATUS: Record<string, string> = {
  valid: "有效",
  invalid: "未通过",
  not_evaluated: "待评价",
  unavailable: "参考不可用",
};

function stable(value: any): any {
  if (Array.isArray(value)) return value.map(stable);
  return value && typeof value === "object"
    ? Object.fromEntries(
        Object.keys(value)
          .sort()
          .map((key) => [key, stable(value[key])]),
      )
    : value;
}

function computeGroupBestMetrics(
  group: Row[],
  rowMetrics: Row[],
  keys: readonly string[],
): Record<string, number> {
  const best: Record<string, number> = {};
  for (const key of keys) {
    const validNumbers: number[] = [];
    group.forEach((row, index) => {
      if (row.evaluation_status !== "valid") return;
      const val = rowMetrics[index]?.[key];
      if (typeof val === "number" && Number.isFinite(val)) {
        validNumbers.push(val);
      }
    });
    if (validNumbers.length < 2) continue;
    best[key] =
      key.endsWith("rmse")
        ? Math.min(...validNumbers)
        : Math.max(...validNumbers);
  }
  return best;
}

function statusMeta(evaluationStatus: string | undefined): {
  className: string;
  label: string;
  kind: "valid" | "invalid" | "review";
} {
  if (evaluationStatus === "valid") {
    return { className: "result-status is-valid", label: STATUS.valid, kind: "valid" };
  }
  if (evaluationStatus === "invalid") {
    return { className: "result-status is-invalid", label: STATUS.invalid, kind: "invalid" };
  }
  return {
    className: "result-status is-review",
    label: (evaluationStatus && STATUS[evaluationStatus]) || "待确认",
    kind: "review",
  };
}

/** Dedicated result view: identity, evaluation status, units and exact values stay attached. */
export function ScientificResultTable({
  rows,
  library,
  onSelect,
  selectedRunId,
  compact = false,
}: {
  rows: Row[];
  library?: string;
  onSelect?: (row: Row) => void;
  selectedRunId?: string;
  compact?: boolean;
}) {
  const [exact, setExact] = useState(false);
  const groups = useMemo(() => {
    const result = new Map<string, Row[]>();
    for (const row of rows) {
      const key = JSON.stringify(
        stable({
          case: row.case_identity ?? null,
          protocol: row.protocol ?? {},
          contract: row.comparison_contract_id ?? null,
        }),
      );
      result.set(key, [...(result.get(key) ?? []), row]);
    }
    return [...result.values()];
  }, [rows]);
  const rawJson = useMemo(
    () =>
      JSON.stringify(
        rows.map((row) => ({
          run_id: row.run_id,
          case_identity: row.case_identity,
          algorithm: row.algorithm,
          variant: row.variant,
          seed: row.seed,
          status: row.status,
          evaluation_status: row.evaluation_status,
          protocol: row.protocol,
          metrics: resultMetrics(row),
          elapsed_seconds: row.elapsed_seconds,
        })),
        null,
        2,
      ),
    [rows],
  );
  if (!rows.length) return null;
  return (
    <section
      className={`scientific-results${compact ? " is-compact" : ""}`}
      aria-label="科学实验结果"
    >
      <div className="scientific-results-toolbar">
        <span>{compact ? "核心指标对照" : "指标与评价记录"}</span>
        <span className="scientific-results-controls">
          <button
            type="button"
            className="text-link"
            aria-pressed={exact}
            onClick={() => setExact(!exact)}
          >
            {compact
              ? exact
                ? "精简数值"
                : "原始精度"
              : exact
                ? "显示精简数值"
                : "显示原始精度"}
          </button>
          <CopyButton text={rawJson} label="复制原始数值与协议 JSON" />
        </span>
      </div>
      {groups.map((group, index) => {
        const protocol = group[0].protocol ?? {};
        const region =
          regionLabels[protocol.region] ?? protocol.region ?? "区域待确认";
        const groupMetrics = group.map((row) => resultMetrics(row));
        const keys = resultMetricKeys(protocol.metric ?? (library === "eit" ? "voltage.rmse" : undefined));
        const bestMetrics = computeGroupBestMetrics(group, groupMetrics, keys);
        return (
          <div
            key={JSON.stringify(
              stable({ c: group[0].case_identity, p: protocol, index }),
            )}
            className="scientific-comparison-group"
          >
            <p
              className="scientific-comparison-caption"
              title={
                compact
                  ? `协议 ${protocol.protocol_id ?? "待确认"}`
                  : undefined
              }
            >
              <strong>{group[0].case_identity ?? "案例待标注"}</strong>
              <span>{region}</span>
              {!compact && <span>协议 {protocol.protocol_id ?? "待确认"}</span>}
            </p>
            <div
              className="markdown-table result-comparison"
              tabIndex={0}
              role="region"
              aria-label={`对照组 ${index + 1}，${group[0].case_identity ?? "案例待标注"}`}
            >
              <table>
                <caption className="sr-only">
                  同一案例与评价协议的结果；评价状态随行展示，同组有效最优指标以徽标高亮。
                </caption>
                <thead>
                  <tr>
                    <th scope="col">{compact ? "方法" : "方法与记录"}</th>
                    {!compact && <th scope="col">Seed</th>}
                    <th scope="col">评价状态</th>
                    {keys.map((key) => (
                      <th scope="col" className="numeric" key={key}>
                        {metricLabel(key)}
                        <small>{metricUnit(key, protocol)}</small>
                      </th>
                    ))}
                    <th scope="col" className="numeric">
                      耗时
                      <small>s</small>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {group.map((row, rowIndex) => {
                    const values = groupMetrics[rowIndex];
                    const name = runLabel(row, library);
                    const badge = statusMeta(row.evaluation_status);
                    const isSelected = Boolean(
                      selectedRunId && row.run_id === selectedRunId,
                    );
                    const rowClassName =
                      [
                        onSelect ? "result-row-selectable" : "",
                        isSelected ? "is-selected" : "",
                      ]
                        .filter(Boolean)
                        .join(" ") || undefined;
                    return (
                      <tr
                        key={`${row.run_id ?? rowIndex}:${row.evaluation_ref?.id ?? "original"}`}
                        className={rowClassName}
                        aria-current={isSelected ? "true" : undefined}
                        data-selected={isSelected ? "true" : undefined}
                        data-evaluation-status={row.evaluation_status ?? "unknown"}
                        onClick={onSelect ? () => onSelect(row) : undefined}
                      >
                        <th scope="row" title={row.run_id}>
                          {onSelect ? (
                            <button
                              type="button"
                              className="text-link result-method-trigger"
                              onClick={(event) => {
                                event.stopPropagation();
                                onSelect(row);
                              }}
                            >
                              {isSelected && (
                                <span
                                  className="result-active-dot"
                                  aria-hidden="true"
                                />
                              )}
                              <span>{name}</span>
                            </button>
                          ) : (
                            name
                          )}
                          {!compact && row.run_id && (
                            <small
                              className="result-record-id"
                              title={row.run_id}
                            >
                              {row.run_id}
                            </small>
                          )}
                        </th>
                        {!compact && (
                          <td className="numeric">{row.seed ?? "—"}</td>
                        )}
                        <td>
                          <span
                            className={badge.className}
                            title={row.evaluation_reason}
                          >
                            {badge.kind === "valid" ? (
                              <CheckCircle2 size={11} aria-hidden="true" />
                            ) : badge.kind === "invalid" ? (
                              <XCircle size={11} aria-hidden="true" />
                            ) : (
                              <Clock size={11} aria-hidden="true" />
                            )}
                            <span>{badge.label}</span>
                          </span>
                          {row.status && row.status !== "completed" && (
                            <small>{row.status}</small>
                          )}
                        </td>
                        {keys.map((key) => {
                          const rawVal = values[key];
                          const bestVal = bestMetrics[key];
                          const isBest =
                            row.evaluation_status === "valid" &&
                            bestVal !== undefined &&
                            typeof rawVal === "number" &&
                            Number.isFinite(rawVal) &&
                            rawVal === bestVal;
                          const displayText = exact
                            ? exactNumber(rawVal)
                            : formatNumber(rawVal, key);
                          return (
                            <td
                              className={`numeric${isBest ? " result-cell-best" : ""}`}
                              key={key}
                              data-best={isBest ? "true" : undefined}
                              title={
                                isBest
                                  ? `同组最优 · 原始值：${exactNumber(rawVal)}`
                                  : `原始值：${exactNumber(rawVal)}`
                              }
                              data-value={exactNumber(rawVal)}
                            >
                              {isBest ? (
                                <span className="result-best-inner">
                                  <Award
                                    size={12}
                                    aria-hidden="true"
                                    className="result-best-icon"
                                  />
                                  <span>{displayText}</span>
                                  <span className="sr-only">（同组最优）</span>
                                </span>
                              ) : (
                                displayText
                              )}
                            </td>
                          );
                        })}
                        <td
                          className="numeric"
                          title={`原始值：${exactNumber(row.elapsed_seconds)}`}
                        >
                          {exact
                            ? exactNumber(row.elapsed_seconds)
                            : formatNumber(row.elapsed_seconds, "elapsed_seconds")}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}
    </section>
  );
}
