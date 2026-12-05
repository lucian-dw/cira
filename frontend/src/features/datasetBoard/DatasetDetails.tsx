import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  FlaskConical,
  Search,
  ShieldCheck,
} from "lucide-react";
import { api } from "../../lib/api";
import {
  modalityBadgeLabel,
  type ArrayDetail,
  type CtCaseDetail,
  type Dataset,
  type DatasetOverview,
  type DraftPreset,
  type HighlightItem,
} from "./types";

const ROLE_FILTERS: ReadonlyArray<{ id: string; label: string }> = [
  { id: "all", label: "全部" },
  { id: "observation", label: "观测" },
  { id: "geometry", label: "几何" },
  { id: "mask", label: "掩码" },
  { id: "physics", label: "物理" },
  { id: "truth", label: "真值" },
];

function cellText(value: unknown) {
  if (Array.isArray(value)) return value.length ? value.join(" × ") : "标量";
  return typeof value === "string" || typeof value === "number" ? String(value) : "—";
}

function sizeLabel(bytes: number | null | undefined) {
  if (bytes === null || bytes === undefined || bytes < 0) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  const unit = bytes > 0 ? Math.min(Math.floor(Math.log2(bytes) / 10), units.length - 1) : 0;
  return (
    (bytes / 1024 ** unit).toLocaleString("zh-CN", {
      maximumFractionDigits: unit > 0 ? 1 : 0,
    }) +
    " " +
    units[unit]
  );
}

function CtCaseDetailPanel({
  caseId,
  summary,
  detail,
  loading,
  error,
  onRetry,
}: {
  caseId: string;
  summary: HighlightItem[];
  detail: CtCaseDetail | null;
  loading: boolean;
  error: string;
  onRetry: () => void;
}) {
  if (loading) {
    return (
      <div className="ct-case-detail" role="status">
        正在读取案例采集几何与配置…
      </div>
    );
  }
  if (error) {
    return (
      <div className="ct-case-detail ct-case-detail-error" role="alert">
        <p>无法读取所选案例详情：{error}</p>
        <button type="button" className="dataset-refresh-btn" onClick={onRetry}>
          重试
        </button>
      </div>
    );
  }
  if (!detail) {
    return (
      <section className="ct-case-detail" aria-label={`案例 ${caseId} 目录摘要`}>
        <header className="ct-case-detail-head">
          <div>
            <h4>案例摘要 · {caseId}</h4>
            <p>此案例没有可读取的 <code>case.json</code>，以下字段来自数据集目录。</p>
          </div>
        </header>
        {summary.length > 0 && (
          <dl className="dataset-highlights-grid is-compact">
            {summary.map(({ label, value }) => (
              <div key={label} className="dataset-highlight-card">
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>
    );
  }

  const hasCards =
    detail.geometry_summary.length > 0 ||
    detail.measurement_summary.length > 0 ||
    Boolean(detail.reference_summary.quantity);

  return (
    <section className="ct-case-detail" aria-label={`案例 ${detail.case_id} 物理详情`}>
      <header className="ct-case-detail-head">
        <div>
          <h4>案例详情 · {detail.case_id}</h4>
          <p>
            来自 <code>case.json</code> 与数组文件头（真值数组严格隔离，不读取元素数值）
          </p>
        </div>
        {detail.reference_summary.available && (
          <span className="ds-badge ds-badge-domain">
            <ShieldCheck size={12} aria-hidden="true" />
            参考真值已隔离
          </span>
        )}
      </header>

      {hasCards && (
        <dl className="dataset-highlights-grid is-compact">
          {[...detail.geometry_summary, ...detail.measurement_summary].map((item, idx) => (
            <div key={`${item.label}-${idx}`} className="dataset-highlight-card">
              <dt>{item.label}</dt>
              <dd>{item.value}</dd>
            </div>
          ))}
          {detail.reference_summary.quantity && (
            <div className="dataset-highlight-card">
              <dt>待反演物理量</dt>
              <dd>
                {detail.reference_summary.quantity}
                {detail.reference_summary.unit ? ` (${detail.reference_summary.unit})` : ""}
              </dd>
              {detail.reference_summary.data_range != null && (
                <span className="dataset-highlight-hint">
                  标称动态范围 {detail.reference_summary.data_range}
                </span>
              )}
            </div>
          )}
        </dl>
      )}

      {detail.arrays.length > 0 && (
        <div className="ct-case-arrays">
          <span className="ct-case-arrays-title">arrays.h5 内部结构：</span>
          <div className="ct-case-array-chips">
            {detail.arrays.map((arr, idx) => (
              <span
                key={`${arr.name}-${idx}`}
                className={"ct-case-array-chip" + (arr.protected ? " is-protected" : "")}
                title={arr.summary}
              >
                {arr.protected && <ShieldCheck size={11} aria-hidden="true" />}
                <code>{arr.name}</code>
                <em>
                  {cellText(arr.shape)} · {arr.dtype ?? "—"}
                </em>
              </span>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

export default function DatasetDetails({
  dataset,
  refreshSeq,
  creatingExperiment,
  onCreateExperiment,
  actions,
}: {
  dataset: Dataset;
  refreshSeq: number;
  creatingExperiment: boolean;
  actions?: ReactNode;
  onCreateExperiment?: (preset: DraftPreset, datasetName: string) => Promise<void>;
}) {
  const [overview, setOverview] = useState<DatasetOverview | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("all");
  const [copiedPath, setCopiedPath] = useState(false);
  const [previewFailed, setPreviewFailed] = useState(false);
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null);
  const [caseDetail, setCaseDetail] = useState<CtCaseDetail | null>(null);
  const [caseLoading, setCaseLoading] = useState(false);
  const [caseError, setCaseError] = useState("");
  const caseReqRef = useRef<AbortController | null>(null);
  const casePanelId = useId();
  const casePanelRef = useRef<HTMLDivElement>(null);
  const revealCaseId = useRef<string | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    },
    [],
  );

  useEffect(() => {
    const request = new AbortController();
    caseReqRef.current?.abort();
    caseReqRef.current = null;
    revealCaseId.current = null;
    setOverview(null);
    setError("");
    setPreviewFailed(false);
    setSelectedCaseId(null);
    setCaseDetail(null);
    setCaseLoading(false);
    setCaseError("");
    const path = `/data-assets/${encodeURIComponent(dataset.id)}/overview?project_id=${encodeURIComponent(dataset.project_id)}`;
    void api<DatasetOverview>(path, "GET", undefined, request.signal).then(
      (result) => {
        if (!request.signal.aborted) {
          setOverview(result);
          if (result.case_detail) {
            setCaseDetail(result.case_detail);
            setSelectedCaseId(result.case_detail.case_id);
          }
        }
      },
      (reason: unknown) => {
        if (!request.signal.aborted) {
          setError(reason instanceof Error ? reason.message : String(reason));
        }
      },
    );
    return () => {
      request.abort();
      caseReqRef.current?.abort();
      caseReqRef.current = null;
    };
  }, [dataset.id, dataset.project_id, attempt, refreshSeq]);

  useEffect(() => {
    if (selectedCaseId && revealCaseId.current === selectedCaseId) {
      casePanelRef.current?.scrollIntoView({ block: "start" });
      if (!caseLoading) revealCaseId.current = null;
    }
  }, [selectedCaseId, caseLoading]);

  const handleSelectCtCase = (caseId: string, force = false) => {
    if (!overview?.case_detail_supported) return;
    if (!force && caseId === selectedCaseId && !caseError) {
      casePanelRef.current?.scrollIntoView({ block: "start" });
      return;
    }
    revealCaseId.current = caseId;
    caseReqRef.current?.abort();
    const controller = new AbortController();
    caseReqRef.current = controller;
    setSelectedCaseId(caseId);
    setCaseError("");
    setCaseLoading(true);
    const path =
      `/data-assets/${encodeURIComponent(dataset.id)}/overview` +
      `?project_id=${encodeURIComponent(dataset.project_id)}` +
      `&case_id=${encodeURIComponent(caseId)}`;
    void api<DatasetOverview>(path, "GET", undefined, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) {
          setCaseDetail(result.case_detail ?? null);
          setCaseLoading(false);
        }
      },
      (reason: unknown) => {
        if (!controller.signal.aborted) {
          setCaseError(reason instanceof Error ? reason.message : String(reason));
          setCaseLoading(false);
        }
      },
    );
  };

  const detailByName = useMemo(() => {
    const map = new Map<string, ArrayDetail>();
    for (const item of overview?.array_details ?? []) {
      map.set(item.name, item);
    }
    return map;
  }, [overview?.array_details]);

  const availableRoles = useMemo(() => {
    const roles = new Set((overview?.array_details ?? []).map((item) => item.role));
    return ROLE_FILTERS.filter((f) => f.id === "all" || roles.has(f.id as ArrayDetail["role"]));
  }, [overview?.array_details]);

  const needle = query.trim().toLocaleLowerCase();
  const rows = useMemo(() => {
    if (!overview) return [];
    return overview.rows.filter((row) => {
      if (overview.kind === "arrays" && roleFilter !== "all") {
        const meta = detailByName.get(String(row.name ?? ""));
        if (meta?.role !== roleFilter) return false;
      }
      if (!needle) return true;
      const baseHit = overview.columns.some((column) =>
        cellText(row[column.key]).toLocaleLowerCase().includes(needle),
      );
      if (baseHit) return true;
      if (overview.kind === "arrays") {
        const meta = detailByName.get(String(row.name ?? ""));
        if (
          meta &&
          (meta.role_label.toLocaleLowerCase().includes(needle) ||
            meta.summary.toLocaleLowerCase().includes(needle))
        ) {
          return true;
        }
      }
      return false;
    });
  }, [overview, roleFilter, needle, detailByName]);

  const copyPath = async () => {
    if (!overview?.source_path || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(overview.source_path);
      setCopiedPath(true);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => {
        setCopiedPath(false);
        copyTimerRef.current = null;
      }, 1600);
    } catch {
      // Clipboard unavailable in restricted browser context.
    }
  };

  const isCases = overview?.kind === "cases";
  const selectedCaseRow = isCases && selectedCaseId
    ? overview.rows.find(row => String(row.case_id) === selectedCaseId)
    : undefined;
  const caseSummary = selectedCaseRow && overview
    ? overview.columns.flatMap(({ key, label }) =>
        key === "case_id" || selectedCaseRow[key] == null
          ? []
          : [{ label, value: cellText(selectedCaseRow[key]) }],
      )
    : [];
  const isArrays = overview?.kind === "arrays";
  const isFiles = overview?.kind === "files";
  const modalityTag = modalityBadgeLabel(overview?.library_id ?? dataset.library_id);

  const highlights: HighlightItem[] =
    overview?.highlights && overview.highlights.length > 0
      ? overview.highlights
      : overview
        ? [
            { label: "实验类型", value: modalityTag },
            { label: "来源", value: dataset.source_attachment ? "会话上传" : "已登记数据源" },
            {
              label: "入口文件",
              value: [overview.file_format, sizeLabel(overview.file_bytes)].filter(Boolean).join(" · "),
            },
            {
              label: isCases ? "案例数" : isFiles ? "文件数" : "数组数",
              value: isCases
                ? (overview.case_count ?? 0).toLocaleString("zh-CN")
                : isFiles
                  ? (overview.file_count ?? overview.rows.length).toLocaleString("zh-CN")
                  : overview.rows.length.toLocaleString("zh-CN") + (overview.truncated ? "+" : ""),
            },
          ]
        : [];

  const compat = overview?.compatibility;

  return (
    <div className="dataset-detail-pane">
      <header className="dataset-detail-header">
        <div className="dataset-detail-title">
          <div className="dataset-detail-badges">
            <span className="ds-badge ds-badge-domain">{modalityTag}</span>
            {overview?.dataset_kind_label && (
              <span className="ds-badge ds-badge-subtle">{overview.dataset_kind_label}</span>
            )}
            {overview?.data_role_label && (
              <span className="ds-badge ds-badge-role">{overview.data_role_label}</span>
            )}
            {overview && (
              <span className="ds-badge ds-badge-subtle">
                {overview.file_format} · {sizeLabel(overview.file_bytes)}
              </span>
            )}
          </div>
          <h3>{dataset.name}</h3>
          {overview?.source_path && (
            <div className="dataset-source-path">
              <code title={overview.source_path}>{overview.source_path}</code>
              <button
                type="button"
                className="dataset-copy-btn"
                onClick={() => void copyPath()}
                title={copiedPath ? "已复制数据路径" : "复制数据路径"}
                aria-label={copiedPath ? "已复制数据路径" : "复制数据路径"}
              >
                {copiedPath ? <Check size={13} /> : <Copy size={13} />}
              </button>
            </div>
          )}
        </div>

        <div className="dataset-detail-actions">
          {onCreateExperiment && compat?.can_create_draft && compat.draft_preset && (
            <button
              type="button"
              className="dataset-create-exp-btn"
              disabled={creatingExperiment}
              onClick={() => void onCreateExperiment(compat.draft_preset!, dataset.name)}
            >
              <FlaskConical size={14} aria-hidden="true" />
              <span>{creatingExperiment ? "正在起草…" : "用此数据新建实验"}</span>
            </button>
          )}
          {actions}
        </div>
      </header>

      {error ? (
        <div className="dataset-board-empty" role="alert">
          <p>{error}</p>
          <button
            type="button"
            onClick={() => {
              setError("");
              setAttempt((n) => n + 1);
            }}
          >
            重试
          </button>
        </div>
      ) : !overview ? (
        <p className="dataset-board-empty" role="status">
          正在深度解析数据结构与物理元信息…
        </p>
      ) : (
        <>
          {compat && (compat.provider_id || compat.notes.length > 0) && (
            <section className="dataset-compat-bar" aria-label="算法库与实验适配">
              {compat.provider_id && (
                <div className="dataset-compat-row">
                  <span
                    className={
                      "dataset-compat-status " + (compat.library_ready ? "is-ready" : "is-pending")
                    }
                  >
                    {compat.library_ready ? (
                      <CheckCircle2 size={14} aria-hidden="true" />
                    ) : (
                      <AlertTriangle size={14} aria-hidden="true" />
                    )}
                    {compat.library_ready
                      ? `${compat.provider_label ?? compat.provider_id} 算法库已就绪`
                      : `${compat.provider_label ?? compat.provider_id} 算法库尚未绑定`}
                  </span>
                  {compat.suggested_workflows.length > 0 && (
                    <div className="dataset-compat-chips">
                      {compat.suggested_workflows.map((wf) => (
                        <span key={wf} className="dataset-compat-chip">
                          {wf}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {compat.notes.length > 0 && (
                <ul className="dataset-compat-notes">
                  {compat.notes.map((note, idx) => (
                    <li key={`${note}-${idx}`}>{note}</li>
                  ))}
                </ul>
              )}
            </section>
          )}

          {overview.warnings && overview.warnings.length > 0 && (
            <div className="dataset-warnings" role="status">
              {overview.warnings.map((warning, idx) => (
                <p key={`${warning}-${idx}`}>
                  <AlertTriangle size={13} aria-hidden="true" />
                  <span>{warning}</span>
                </p>
              ))}
            </div>
          )}

          {highlights.length > 0 && (
            <dl className="dataset-highlights-grid" aria-label="物理与采集概况">
              {highlights.map((item, idx) => (
                <div key={`${item.label}-${idx}`} className="dataset-highlight-card">
                  <dt>{item.label}</dt>
                  <dd title={item.value}>{item.value}</dd>
                  {item.hint && <span className="dataset-highlight-hint">{item.hint}</span>}
                </div>
              ))}
            </dl>
          )}

          {overview.preview_available && !previewFailed && (
            <figure className="dataset-preview-figure">
              <img
                src={`/api/data-assets/${encodeURIComponent(dataset.id)}/preview?v=${refreshSeq}`}
                alt={`${dataset.name} 物理预览`}
                loading="lazy"
                onError={() => setPreviewFailed(true)}
              />
              <figcaption>已生成的声速图物理预览（只读）</figcaption>
            </figure>
          )}

          {overview.kind === "metadata" ? (
            <p className="dataset-board-empty">该数据源暂无案例清单或数组结构可预览。</p>
          ) : (
            <section
              className="dataset-board-grid"
              aria-label={isCases ? "案例清单" : isFiles ? "目录文件清单" : "数组清单"}
            >
              <header>
                <div>
                  <h3>
                    {isCases ? "案例清单" : isFiles ? "目录文件清单" : "数组与字段结构"}
                  </h3>
                  <p>
                    {isCases
                      ? overview.case_detail_supported
                        ? "点击案例查看目录摘要或采集详情"
                        : "每行对应目录中登记的一个案例"
                      : isFiles
                        ? "目录内已扫描的科学数据文件（不修改原文件）"
                        : "标注数组语义角色与估算体积；参考真值受保护，不展示数值"}
                  </p>
                </div>
                <div className="dataset-grid-tools">
                  {isArrays && availableRoles.length > 2 && (
                    <div className="dataset-role-pills" role="group" aria-label="按数组角色筛选">
                      {availableRoles.map((filter) => (
                        <button
                          key={filter.id}
                          type="button"
                          className={
                            "board-filter-pill is-compact" +
                            (roleFilter === filter.id ? " is-active" : "")
                          }
                          aria-pressed={roleFilter === filter.id}
                          onClick={() => setRoleFilter(filter.id)}
                        >
                          {filter.label}
                        </button>
                      ))}
                    </div>
                  )}
                  <label className="dataset-board-search">
                    <Search size={14} aria-hidden="true" />
                    <input
                      type="search"
                      aria-label="筛选已加载的行"
                      placeholder="筛选已加载的行"
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                  </label>
                </div>
              </header>

              <div
                className="dataset-board-table"
                tabIndex={0}
                role="region"
                aria-label="可滚动的数据表"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">#</th>
                      {overview.columns.map((column) => (
                        <th key={column.key} scope="col">
                          {column.label}
                        </th>
                      ))}
                      {isArrays && (
                        <>
                          <th scope="col">语义角色</th>
                          <th scope="col">估算体积</th>
                          <th scope="col">摘要 / 健康检查</th>
                        </>
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, index) => {
                      const rowCaseId = isCases ? String(row.case_id ?? "") : "";
                      const clickable = isCases && Boolean(overview.case_detail_supported && rowCaseId);
                      const selectedRow = clickable && rowCaseId === selectedCaseId;
                      const meta = isArrays ? detailByName.get(String(row.name ?? "")) : undefined;
                      const rowKey = isCases
                        ? `${rowCaseId || "case"}-${index}`
                        : `${String(row.name || "row")}-${index}`;
                      return (
                        <tr
                          key={rowKey}
                          aria-selected={clickable ? selectedRow : undefined}
                          className={
                            (clickable ? "is-clickable" : "") +
                            (selectedRow ? " is-selected" : "")
                          }
                          onClick={clickable ? () => handleSelectCtCase(rowCaseId) : undefined}
                        >
                          <td>{index + 1}</td>
                          {overview.columns.map((column) => {
                            const value = cellText(row[column.key]);
                            if (clickable && column.key === "case_id") {
                              return (
                                <td key={column.key} title={value}>
                                  <button
                                    type="button"
                                    className="ct-case-link-btn"
                                    aria-pressed={selectedRow}
                                    aria-controls={selectedRow ? casePanelId : undefined}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      handleSelectCtCase(rowCaseId);
                                    }}
                                  >
                                    <code>{value}</code>
                                  </button>
                                </td>
                              );
                            }
                            return (
                              <td key={column.key} title={value}>
                                {column.key === "name" || column.key === "case_id" ? (
                                  <code>{value}</code>
                                ) : (
                                  value
                                )}
                              </td>
                            );
                          })}
                          {isArrays && (
                            <>
                              <td>
                                {meta ? (
                                  <span className={"array-role-tag is-" + meta.role}>
                                    {meta.protected && (
                                      <ShieldCheck size={11} aria-hidden="true" />
                                    )}
                                    {meta.role_label}
                                  </span>
                                ) : (
                                  "—"
                                )}
                              </td>
                              <td>{sizeLabel(meta?.estimated_bytes)}</td>
                              <td
                                className={
                                  "array-summary-cell" +
                                  (meta?.protected ? " is-protected" : "")
                                }
                                title={meta?.summary}
                              >
                                {meta?.summary ?? "—"}
                              </td>
                            </>
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {rows.length === 0 && (
                  <p className="dataset-board-empty">
                    {needle || roleFilter !== "all" ? "没有匹配的行。" : "暂无可显示的记录。"}
                  </p>
                )}
              </div>

              <footer>
                显示 {rows.length} / {overview.rows.length} 行
                {overview.truncated && ` · 已截断，仅加载前 ${overview.rows.length} 条记录`}
              </footer>
            </section>
          )}

          {isCases && selectedCaseId && (
            <div id={casePanelId} ref={casePanelRef}>
              <CtCaseDetailPanel
                caseId={selectedCaseId}
                summary={caseSummary}
                detail={caseDetail}
                loading={caseLoading}
                error={caseError}
                onRetry={() => handleSelectCtCase(selectedCaseId, true)}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}
