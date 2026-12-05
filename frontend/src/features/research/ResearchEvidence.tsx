import { runLabel, researchStages } from "../../lib/recordNames";
import RecordId from "../../components/RecordId";
import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import { api, statusLabel, type Json } from "../../lib/api";
import { metricLabel, resultMetricKeys, formatNumber } from "../../lib/numberDisplay";
import { resultMetrics } from "../../lib/resultPresentation";
import { metricUnit } from "../../lib/workflowState";
import Disclosure from "../../components/ui/Disclosure";
import Select from "../../components/ui/Select";
import Markdown from "../../lib/Markdown";
import DiagnosticView from "./DiagnosticView";
import ResearchControls, { ReviewForm } from "./ResearchControls";
import "../../styles/research.css";

const EVIDENCE_SECTION_LABELS: Record<string, string> = {
  observation: "观察记录",
  interpretation: "研究解读",
  action: "建议动作",
  hypothesis: "研究假设",
};

const EVIDENCE_STATUS_LABELS: Record<string, string> = {
  resolved: "已定位证据",
  missing: "未找到对应记录",
  not_found: "未找到对应记录",
  stale: "记录已更新",
};

function Playbook({
  book,
  runId,
  busy,
  perform,
}: {
  book: Json;
  runId: string;
  busy: boolean;
  perform: (body: Json) => Promise<Json | null>;
}) {
  const names = [
    ...new Set(
      [
        ...JSON.stringify(book.steps).matchAll(
          /\$\{([A-Za-z_][A-Za-z0-9_]*)\}/g,
        ),
      ].map((match) => match[1]),
    ),
  ];
  const [variables, setVariables] = useState<Record<string, string>>({
    run_id: runId,
  });
  const [preview, setPreview] = useState<Json | null>(null);
  const execution = useRef(`book-${crypto.randomUUID()}`);
  return (
    <details className="experiment-disclosure">
      <summary>
        {book.title} · v{book.version} ·{" "}
        {book.review?.status === "reviewed" ? "已审核" : "候选"}
      </summary>
      <div className="form-stack">
        {names.map((name) => (
          <label key={name}>
            {name}
            <input
              value={variables[name] ?? ""}
              onChange={(event) => {
                setVariables((old) => ({ ...old, [name]: event.target.value }));
                setPreview(null);
                execution.current = `book-${crypto.randomUUID()}`;
              }}
            />
          </label>
        ))}
        <div className="research-toolbar">
          <button
            className="secondary"
            disabled={busy}
            onClick={async () =>
              setPreview(
                await perform({
                  action: "playbook.dry-run",
                  id: book.id,
                  version: book.version,
                  variables,
                }),
              )
            }
          >
            预览步骤与影响
          </button>
          <button
            className="secondary"
            disabled={busy || !preview || book.review?.status !== "reviewed"}
            onClick={async () =>
              setPreview(
                await perform({
                  action: "playbook.execute",
                  id: book.id,
                  version: book.version,
                  variables,
                  execution_id: execution.current,
                }),
              )
            }
          >
            执行已审核版本
          </button>
        </div>
        {preview && <pre>{JSON.stringify(preview, null, 2)}</pre>}
        {book.review?.status !== "reviewed" && (
          <ReviewForm
            disabled={busy}
            onReview={async (actor, reason) => {
              await perform({
                action: "playbook.review",
                id: book.id,
                version: book.version,
                actor,
                reason,
              });
            }}
          />
        )}
        <details>
          <summary>条件、停止规则与依据</summary>
          <pre>{JSON.stringify(book, null, 2)}</pre>
        </details>
      </div>
    </details>
  );
}

export default function ResearchEvidence({
  studyId,
  onApproval,
  onEvidence,
}: {
  studyId: string;
  onApproval?: () => void;
  onEvidence?: (evidence: Json) => void;
}) {
  const [data, setData] = useState<Json | null>(null),
    [study, setStudy] = useState<Json | null>(null);
  const [runId, setRunId] = useState(""),
    [baselineId, setBaselineId] = useState("");
  const [follow, setFollow] = useState(false),
    [busy, setBusy] = useState(false);
  const [error, setError] = useState(""),
    [evidence, setEvidence] = useState<Json | null>(null);
  const request = useRef(0),
    lock = useRef(false);
  const endpoint = `/studies/${encodeURIComponent(studyId)}`;
  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    try {
      const [research, details] = await Promise.all([
        api(`${endpoint}/research`),
        api(endpoint),
      ]);
      if (request.current !== sequence) return;
      setData(research);
      setStudy(details);
      setError("");
      const nodes: Json[] = research.tree.nodes;
      const latest =
        (follow
          ? nodes.at(-1)?.run_id
          : (research.comparison.best ?? nodes.at(-1)?.run_id)) ?? "";
      setRunId((old) =>
        follow || !nodes.some((row) => row.run_id === old) ? latest : old,
      );
      setBaselineId((old) =>
        nodes.some((row) => row.run_id === old)
          ? old
          : (research.comparison.baseline ?? ""),
      );
    } catch (value) {
      if (request.current === sequence) setError(String(value));
    }
  }, [endpoint, follow]);
  useEffect(() => {
    void refresh();
    return () => {
      request.current++;
    };
  }, [refresh]);
  const active =
    study?.runs?.some((row: Json) =>
      ["running", "queued", "resource_wait"].includes(row.status),
    ) ||
    study?.analyses?.some((row: Json) =>
      ["pending", "running"].includes(row.status),
    ) ||
    study?.actions?.some((row: Json) => row.status === "running");
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") void refresh();
    }, 2500);
    return () => clearInterval(timer);
  }, [active, refresh]);
  const mutate = async (path: string, body: Json) => {
    if (lock.current) return null;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const result = await api(`${endpoint}/${path}`, "POST", body);
      await refresh();
      return result;
    } catch (value) {
      setError(String(value));
      return null;
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  const resolveEvidence = async (reference: Json) => {
    setEvidence(null);
    try {
      setEvidence(
        await api(
          `${endpoint}/evidence?${new URLSearchParams({ kind: reference.kind, id: reference.id, ...(reference.version ? { version: String(reference.version) } : {}) })}`,
        ),
      );
    } catch (value) {
      setError(String(value));
    }
  };
  const nodes: Json[] = data?.tree.nodes ?? [];
  const selected = nodes.find((row) => row.run_id === runId),
    baseline = nodes.find((row) => row.run_id === baselineId);
  const metric = data?.metric.metric;
  const comparable =
    baselineId === data?.comparison.baseline &&
    data?.comparison.comparable.includes(runId);
  const value = selected?.result?.metrics?.[metric],
    prior = baseline?.result?.metrics?.[metric];
  const choices = nodes.map((row) => ({
    value: row.run_id,
    label: `${runLabel(row)} · ${statusLabel[row.status] ?? row.status}`,
  }));
  const notes = data?.understanding ?? {};
  const scores = resultMetrics(selected?.result ?? {});
  const references = (items: Json[]) =>
    items.map((reference, index) => (
      <button
        className="text-link"
        type="button"
        key={index}
        title={reference.id}
        onClick={() => void resolveEvidence(reference)}
      >
        {({ run: "运行记录", evaluation: "评价记录", memory: "研究经验", artifact: "制品", document: "文档" } as Json)[reference.kind] ?? "来源证据"} {index + 1}
      </button>
    ));
  return (
    <div className="research-evidence">
      <header className="research-evidence-header">
        <div>
          <span className="experiment-muted">{researchStages[data?.stage] ?? "研究记录"}</span>
          <h2>{study ? runLabel(selected ?? study.spec) : "正在读取研究证据…"}</h2>
        </div>
        <button className="secondary" onClick={() => void refresh()}>
          刷新记录
        </button>
      </header>
      {error && (
        <p className="experiment-error" role="alert">
          {error}
          {data ? "，当前保留最近记录。" : ""}
        </p>
      )}
      {data && study && (
        <>
          {selected && <details className="experiment-disclosure"><summary>运行信息</summary>
            <RecordId label="运行 ID" value={selected.run_id} />
            <RecordId label="研究 ID" value={studyId} />
            <details><summary>研究目标</summary><Markdown text={data.objective} /></details>
            <p>剩余实验额度：{data.budget.remaining.runs} 次 · {Math.round(data.budget.remaining.seconds)} s</p>
            <p>模型估算费用：{data.costs.estimated_cost == null ? "未知" : `${data.costs.currency ?? "USD"} ${formatNumber(data.costs.estimated_cost)}`}</p>
          </details>}
          <section className="research-facts" aria-label="实验指标">
            {resultMetricKeys(metric).map((key) => (
              <div key={key}><span>{metricLabel(key)}</span>
                <strong>{formatNumber(scores[key], key)} <small>{metricUnit(key, data.metric)}</small></strong>
              </div>
            ))}
            <div><span>运行耗时</span><strong>{formatNumber(selected?.result?.elapsed_seconds)} <small>s</small></strong></div>
          </section>
          <details className="experiment-disclosure">
            <summary>当前假设、发现与研究路径</summary>
            {[
              ["假设", notes.hypotheses],
              ["发现", notes.findings],
              ["反例", notes.counterexamples],
              ["未决问题", notes.open_questions],
            ].map(([label, rows]) => (
              <section key={label as string}>
                <h3>{label as string}</h3>
                {((rows as Json[]) ?? []).map((row, index) => (
                  <div key={index}>
                    <Markdown text={row.text} />
                    {references(row.references ?? [])}
                  </div>
                ))}
              </section>
            ))}
            <ol className="research-run-list">
              {nodes.map((row) => (
                <li key={row.run_id}>
                  <button
                    className="text-link"
                    aria-pressed={runId === row.run_id}
                    onClick={() => {
                      setRunId(row.run_id);
                      setFollow(false);
                    }}
                  >
                    {runLabel(row)} · {statusLabel[row.status] ?? row.status}
                  </button>
                  {data.tree.edges
                    .filter((edge: Json) => edge.to === row.run_id)
                    .map((edge: Json) => (
                      <small key={edge.from} title={edge.from}>
                        来源：{runLabel(nodes.find((item) => item.run_id === edge.from) ?? {})}
                      </small>
                    ))}
                  {row.design?.intent && <p>{row.design.intent}</p>}
                </li>
              ))}
            </ol>
            {(data.decisions ?? []).map((decision: Json, index: number) => (
              <details key={index}>
                <summary>
                  研究决策 {index + 1} · {decision.action}
                </summary>
                <Markdown text={decision.rationale ?? ""} />
                {references(decision.evidence ?? [])}
                <pre>{JSON.stringify(decision, null, 2)}</pre>
              </details>
            ))}
          </details>
          {nodes.length ? (
            <>
              <div className="research-toolbar">
                <label>
                  当前运行
                  <Select
                    aria-label="当前运行"
                    value={runId}
                    options={choices}
                    onValueChange={(value) => {
                      setRunId(value);
                      setFollow(false);
                    }}
                  />
                </label>
                <label>
                  比较基线
                  <Select
                    aria-label="比较基线"
                    value={baselineId}
                    options={[{ value: "", label: "不选基线" }, ...choices]}
                    onValueChange={setBaselineId}
                  />
                </label>
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={follow}
                    onChange={(event) => setFollow(event.target.checked)}
                  />
                  跟随最新结果
                </label>
              </div>
              <DiagnosticView
                key={studyId}
                studyId={studyId}
                runId={runId}
                baselineId={baselineId}
                runName={runLabel(selected ?? {})}
                baselineName={runLabel(baseline ?? {})}
                revision={String(selected?.status ?? "")}
                onEvidence={onEvidence}
              />
            </>
          ) : (
            <p className="experiment-muted">
              尚未提交反演运行。可先检查批准范围与研究计划。
            </p>
          )}
          <details className="experiment-disclosure">
            <summary>经验、手册与保存状态</summary>
            {(data.memory ?? []).map((card: Json) => (
              <div className="research-memory" key={card.card_id}>
                <button
                  className="text-link"
                  onClick={() =>
                    void resolveEvidence({
                      kind: "memory",
                      id: card.card_id,
                      version: card.version,
                    })
                  }
                >
                  {card.topic}
                </button>
                <span>
                  第 {card.version} 版 ·{" "}
                  {card.status === "reviewed" ? "已审核" : "候选"}
                </span>
              </div>
            ))}
            {(data.playbooks ?? []).map((book: Json) => (
              <Playbook
                key={`${book.id}:${book.version}`}
                book={book}
                runId={runId}
                busy={busy}
                perform={(body) => mutate("research", body)}
              />
            ))}
            {(data.projection ?? []).map((row: Json) => (
              <div className="research-memory" key={row.document_id}>
                <span title={row.document_id}>
                  经验同步 · {({ published: "已保存", pending: "待保存", retry_wait: "等待重试", quarantined: "待检查" } as Json)[row.status] ?? row.status}
                </span>
                {["quarantined", "retry_wait"].includes(row.status) && (
                  <button
                    className="text-link"
                    disabled={busy}
                    onClick={() =>
                      void mutate("research", {
                        action: "outbox.replay",
                        id: row.document_id,
                      })
                    }
                  >
                    重试保存
                  </button>
                )}
              </div>
            ))}
          </details>
          {evidence && (
            <section
              className="research-selected-evidence"
              aria-label="来源证据"
            >
              <header className="research-selected-evidence-header">
                <div className="research-selected-evidence-title">
                  <h3>
                    {evidence.value?.topic ??
                      evidence.reference?.id ??
                      "来源证据"}
                  </h3>
                  {evidence.status && (
                    <span className="archive-badge is-neutral">
                      {EVIDENCE_STATUS_LABELS[evidence.status] ??
                        evidence.status}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  className="text-link"
                  onClick={() => setEvidence(null)}
                >
                  收起
                </button>
              </header>
              {(() => {
                const blocks = (
                  ["observation", "interpretation", "action", "hypothesis"] as const
                ).filter((key) => Boolean(evidence.value?.[key]));
                return blocks.length > 0 ? (
                  <div className="research-selected-evidence-sections">
                    {blocks.map((key) => (
                      <div
                        className="research-selected-evidence-block"
                        key={key}
                      >
                        <h4>{EVIDENCE_SECTION_LABELS[key] ?? key}</h4>
                        <Markdown text={String(evidence.value[key])} />
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="experiment-muted">
                    已加载来源证据记录，可展开下方查看原始字段。
                  </p>
                );
              })()}
              <Disclosure
                className="archive-raw-disclosure"
                trigger={({ open, buttonProps }) => (
                  <button {...buttonProps} className="archive-raw-trigger">
                    <ChevronRight
                      size={13}
                      className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                      aria-hidden="true"
                    />
                    <span>查看原始证据 JSON</span>
                  </button>
                )}
              >
                <div className="archive-raw-body">
                  <pre>{JSON.stringify(evidence, null, 2)}</pre>
                </div>
              </Disclosure>
              {evidence.value?.card_id &&
                evidence.value.status === "candidate" && (
                  <ReviewForm
                    disabled={busy}
                    onReview={async (actor, reason) => {
                      const result = await mutate("research", {
                        action: "memory.review",
                        id: evidence.value.card_id,
                        actor,
                        reason,
                      });
                      if (result) setEvidence({ ...evidence, value: result });
                    }}
                  />
                )}
            </section>
          )}
          <details className="experiment-disclosure">
            <summary>研究控制与分析记录</summary>
            <ResearchControls
              study={study}
              busy={busy}
              mutate={async (path, body) => {
                await mutate(path, body);
              }}
              onApproval={onApproval}
            />
          </details>
          <details className="experiment-disclosure">
            <summary>预算、费用与研究产物</summary>
            <pre>
              {JSON.stringify(
                { budget: data.budget, costs: data.costs },
                null,
                2,
              )}
            </pre>
            {(study.files ?? []).map((name: string) => (
              <a
                key={name}
                className="text-link"
                href={`/api${endpoint}/files/${encodeURIComponent(name)}`}
                target="_blank"
                rel="noreferrer"
              >
                {name}
              </a>
            ))}
          </details>
        </>
      )}
    </div>
  );
}
