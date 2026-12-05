import { useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  ChevronRight,
  FlaskConical,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Search,
  X,
} from "lucide-react";
import { api, statusLabel, type Json } from "../../lib/api";
import { runLabel } from "../../lib/recordNames";
import RecordId from "../../components/RecordId";
import Disclosure from "../../components/ui/Disclosure";
import Select from "../../components/ui/Select";
import ResearchEvidence from "./ResearchEvidence";
import {
  formatModalityLabel,
  presentExperienceCard,
  presentResultCard,
} from "./archivePresentation";
import "../../styles/research.css";

function RawJsonDisclosure({
  label,
  data,
}: {
  label: string;
  data: unknown;
}) {
  return (
    <Disclosure
      className="archive-raw-disclosure"
      trigger={({ open, buttonProps }) => (
        <button {...buttonProps} className="archive-raw-trigger">
          <ChevronRight
            size={13}
            className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
            aria-hidden="true"
          />
          <span>{label}</span>
        </button>
      )}
    >
      <div className="archive-raw-body">
        <pre>{JSON.stringify(data, null, 2)}</pre>
      </div>
    </Disclosure>
  );
}

export default function ResearchArchive({
  onSession,
}: {
  onSession: (sessionId: string) => void;
}) {
  const [tab, setTab] = useState<"results" | "experience">("results");
  const [results, setResults] = useState<Json[]>([]);
  const [cards, setCards] = useState<Json[]>([]);
  const [studies, setStudies] = useState<Json[]>([]);
  const [knownModalities, setKnownModalities] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [modality, setModality] = useState("");
  const [filter, setFilter] = useState({ query: "", modality: "" });
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [source, setSource] = useState<string | null>(null);
  const [session, setSession] = useState<string | null>(null);
  const [sourceState, setSourceState] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    const params = new URLSearchParams({
      q: filter.query,
      modality: filter.modality,
    });
    void Promise.all([
      api<Json[]>("/results", "GET", undefined, controller.signal),
      api<Json[]>(`/experience?${params}`, "GET", undefined, controller.signal),
      api<Json[]>("/studies", "GET", undefined, controller.signal),
    ])
      .then(([runs, memories, sources]) => {
        setResults(runs);
        setCards(memories);
        setStudies(sources);
        const discovered = [
          ...runs.map((row) => row.spec?.backend),
          ...sources.map((row) => row.spec?.backend),
          ...memories.map((row) => row.conditions?.modality),
        ].filter((value): value is string => Boolean(value && value !== "*"));
        if (discovered.length) {
          setKnownModalities((prev) => [...new Set([...prev, ...discovered])].sort());
        }
      })
      .catch((value) => {
        if (!controller.signal.aborted) setError(String(value));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [filter, revision]);

  useEffect(() => {
    if (!source) return;
    const controller = new AbortController();
    setSession(null);
    setSourceState("正在查找来源对话…");
    void api(
      `/studies/${encodeURIComponent(source)}/live?parts=session`,
      "GET",
      undefined,
      controller.signal,
    )
      .then((value) => {
        const id = value.session?.session?.session_id;
        setSession(id ?? null);
        setSourceState(id ? "" : "来源对话暂不可用");
      })
      .catch((value) => {
        if (!controller.signal.aborted) setSourceState(String(value));
      });
    return () => controller.abort();
  }, [source]);

  const sourceName = (id: string) =>
    runLabel(studies.find((row) => row.spec?.study_id === id) ?? {});

  const sessionLink = (id: string, label = "回到来源对话") => (
    <a
      key={id}
      className="text-link"
      href={`#session/${encodeURIComponent(id)}`}
      onClick={(event) => {
        if (
          event.button === 0 &&
          !event.metaKey &&
          !event.ctrlKey &&
          !event.shiftKey &&
          !event.altKey
        ) {
          event.preventDefault();
          onSession(id);
        }
      }}
    >
      {label} <ArrowUpRight size={13} aria-hidden="true" />
    </a>
  );

  const renderSources = (ids: string[], sessionIds: string[] = []) => {
    const uniqueStudies = [...new Set(ids.filter(Boolean))];
    const uniqueSessions = [...new Set(sessionIds.filter(Boolean))];
    if (!uniqueStudies.length && !uniqueSessions.length) return null;
    return (
      <footer className="archive-sources">
        {uniqueStudies.map((id) => (
          <button
            key={id}
            type="button"
            className="text-link"
            onClick={() => {
              setSession(null);
              setSourceState("正在查找来源对话…");
              setSource(id);
            }}
            title={id}
          >
            查看来源研究 · {sourceName(id)} <ArrowUpRight size={13} aria-hidden="true" />
          </button>
        ))}
        {uniqueSessions.map((id, index) =>
          sessionLink(
            id,
            uniqueSessions.length > 1 ? `来源对话 ${index + 1}` : "回到来源对话",
          ),
        )}
      </footer>
    );
  };

  const modalities = [
    ...new Set(
      [
        ...knownModalities,
        ...results.map((row) => row.spec?.backend),
        ...studies.map((row) => row.spec?.backend),
        ...cards.map((row) => row.conditions?.modality),
        modality,
      ].filter((value): value is string => Boolean(value && value !== "*")),
    ),
  ].sort();

  const needle = filter.query.toLocaleLowerCase();
  const visibleResults = results.filter(
    (row) =>
      (!filter.modality || row.spec?.backend === filter.modality) &&
      (!needle ||
        [
          runLabel(row),
          row.run_id,
          row.study_id,
          sourceName(row.study_id),
          row.status,
          statusLabel[row.status],
          row.spec?.backend,
          formatModalityLabel(row.spec?.backend),
          row.spec?.algorithm_id,
          row.spec?.algorithm,
          row.spec?.case_id,
          row.spec?.inputs?.native_case_id,
        ].some((value) =>
          String(value ?? "")
            .toLocaleLowerCase()
            .includes(needle),
        )),
  );

  const hasActiveFilter = Boolean(filter.query || filter.modality);
  const resetFilters = () => {
    setQuery("");
    setModality("");
    setFilter({ query: "", modality: "" });
  };

  if (source) {
    return (
      <div className="research-archive-source">
        <div className="archive-source-nav">
          <button
            type="button"
            className="secondary"
            onClick={() => setSource(null)}
          >
            <ArrowLeft size={14} aria-hidden="true" /> 返回研究档案
          </button>
          <span title={source}>{sourceName(source)}</span>
          {session ? (
            sessionLink(session)
          ) : (
            <small role="status">{sourceState}</small>
          )}
        </div>
        <ResearchEvidence key={source} studyId={source} />
      </div>
    );
  }

  const activeCount = tab === "results" ? visibleResults.length : cards.length;

  return (
    <section
      className="research-archive research-evidence"
      aria-label="全局研究档案"
    >
      <div className="archive-header">
        <div className="archive-tabs-row">
          <div className="archive-tabs" role="tablist" aria-label="档案类别">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "results"}
              className={tab === "results" ? "active" : ""}
              onClick={() => setTab("results")}
            >
              <span>实验结果</span>
              <span className="archive-tab-count">{visibleResults.length}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "experience"}
              className={tab === "experience" ? "active" : ""}
              onClick={() => setTab("experience")}
            >
              <span>研究经验</span>
              <span className="archive-tab-count">{cards.length}</span>
            </button>
          </div>
          {!loading && (
            <span className="archive-status-summary" role="status">
              {hasActiveFilter
                ? `已筛选 · 共 ${activeCount} 条`
                : tab === "results"
                  ? `${visibleResults.length} 条实验记录`
                  : `${cards.length} 条研究经验`}
            </span>
          )}
        </div>

        <form
          className="archive-search"
          onSubmit={(event) => {
            event.preventDefault();
            setFilter({ query: query.trim(), modality });
          }}
        >
          <div className="archive-search-field">
            <Search size={14} aria-hidden="true" />
            <input
              aria-label="搜索研究档案"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape" && query) {
                  event.preventDefault();
                  setQuery("");
                  if (filter.query) {
                    setFilter((prev) => ({ ...prev, query: "" }));
                  }
                }
              }}
              placeholder={
                tab === "results"
                  ? "搜索研究、运行、算法或案例…"
                  : "搜索主题、观察、解读或假设…"
              }
            />
            {query && (
              <button
                type="button"
                className="archive-search-clear"
                aria-label="清除搜索关键词"
                onClick={() => {
                  setQuery("");
                  if (filter.query) {
                    setFilter((prev) => ({ ...prev, query: "" }));
                  }
                }}
              >
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </div>
          <Select
            aria-label="档案领域"
            className="archive-modality-select"
            value={modality}
            onValueChange={(next) => {
              setModality(next);
              setFilter((prev) => ({ ...prev, modality: next }));
            }}
            options={[
              { value: "", label: "全部领域" },
              ...modalities.map((value) => ({
                value,
                label: formatModalityLabel(value),
              })),
            ]}
          />
          <button
            type="submit"
            className="secondary archive-search-submit"
            disabled={loading}
          >
            搜索
          </button>
          <button
            type="button"
            className="icon-button archive-refresh-btn"
            aria-label="刷新研究档案"
            title="刷新研究档案"
            disabled={loading}
            onClick={() => setRevision((value) => value + 1)}
          >
            <RefreshCw
              size={15}
              className={loading ? "spin" : undefined}
              aria-hidden="true"
            />
          </button>
        </form>
      </div>

      {error && (
        <p className="form-error archive-error" role="alert">
          {error}
        </p>
      )}

      {loading ? (
        <div className="archive-loading" role="status">
          <LoaderCircle size={16} className="spinner" aria-hidden="true" />
          <span>正在读取研究档案…</span>
        </div>
      ) : activeCount === 0 ? (
        <div className="archive-empty-state" role="status">
          <div className="archive-empty-icon" aria-hidden="true">
            {tab === "results" ? (
              <FlaskConical size={20} />
            ) : (
              <BookOpen size={20} />
            )}
          </div>
          <h3>
            {hasActiveFilter
              ? `没有匹配的${tab === "results" ? "实验结果" : "研究经验"}`
              : `暂无${tab === "results" ? "实验结果" : "研究经验"}`}
          </h3>
          <p>
            {hasActiveFilter
              ? "当前筛选条件下未找到记录，可调整关键词或切换成像领域。"
              : tab === "results"
                ? "完成反演计算或工作流运行后，可复核的数值指标与运行记录会自动归档至此。"
                : "随着研究推进，经整理的条件化经验卡片会沉淀在这里，便于后续检索复核。"}
          </p>
          {hasActiveFilter && (
            <button
              type="button"
              className="secondary archive-empty-reset"
              onClick={resetFilters}
            >
              <RotateCcw size={14} aria-hidden="true" />
              重置筛选
            </button>
          )}
        </div>
      ) : (
        <div className="archive-grid" role="tabpanel">
          {tab === "results"
            ? visibleResults.map((item) => {
                const presented = presentResultCard(item, statusLabel);
                return (
                  <article
                    className="archive-card archive-result-card"
                    key={item.job_id ?? item.run_id}
                  >
                    <header className="archive-card-header">
                      <h3 title={item.run_id}>{presented.title}</h3>
                      <div className="archive-card-badges">
                        {presented.domainLabel && (
                          <span className="archive-badge is-domain">
                            {presented.domainLabel}
                          </span>
                        )}
                        <span
                          className={`archive-badge is-${presented.statusTone}`}
                        >
                          {presented.statusText}
                        </span>
                        <span
                          className={`archive-badge is-${presented.evaluationTone}`}
                        >
                          {presented.evaluationText}
                        </span>
                      </div>
                    </header>

                    {presented.metaItems.length > 0 && (
                      <p className="archive-card-meta">
                        {presented.metaItems.join(" · ")}
                      </p>
                    )}

                    {presented.metrics.length > 0 ? (
                      <dl className="archive-metrics-grid">
                        {presented.metrics.map((metric) => (
                          <div className="archive-metric-tile" key={metric.key}>
                            <dt>{metric.label}</dt>
                            <dd title={String(metric.raw)}>{metric.formatted}</dd>
                          </div>
                        ))}
                      </dl>
                    ) : (
                      <p className="archive-metrics-empty">尚无有效指标</p>
                    )}

                    <Disclosure
                      className="archive-card-disclosure"
                      trigger={({ open, buttonProps }) => (
                        <button {...buttonProps} className="archive-disclosure-trigger">
                          <ChevronRight
                            size={14}
                            className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                            aria-hidden="true"
                          />
                          <span>记录详情</span>
                        </button>
                      )}
                    >
                      <div className="archive-disclosure-body">
                        <div className="archive-id-list">
                          <RecordId label="运行 ID" value={item.run_id} />
                          <RecordId label="研究 ID" value={item.study_id} />
                        </div>
                        <RawJsonDisclosure label="查看原始记录 JSON" data={item} />
                      </div>
                    </Disclosure>

                    {presented.hasSources &&
                      renderSources(presented.sourceStudyIds)}
                  </article>
                );
              })
            : cards.map((item) => {
                const presented = presentExperienceCard(item);
                return (
                  <article
                    className="archive-card archive-experience-card"
                    key={item.card_id}
                  >
                    <header className="archive-card-header">
                      <h3>{item.topic}</h3>
                      <span
                        className={`archive-badge is-${
                          presented.statusTone === "reviewed"
                            ? "success"
                            : presented.statusTone === "warning"
                              ? "warning"
                              : "neutral"
                        }`}
                      >
                        {presented.statusLabel} · {presented.versionLabel}
                      </span>
                    </header>

                    <p className="archive-card-summary">{presented.summary}</p>

                    {presented.tags.length > 0 && (
                      <ul className="archive-tag-list" aria-label="适用条件标签">
                        {presented.tags.map((tag) => (
                          <li
                            key={`${tag.key}:${tag.label}`}
                            className={`archive-tag is-${tag.tone}`}
                          >
                            {tag.label}
                          </li>
                        ))}
                      </ul>
                    )}

                    <Disclosure
                      className="archive-card-disclosure"
                      trigger={({ open, buttonProps }) => (
                        <button {...buttonProps} className="archive-disclosure-trigger">
                          <ChevronRight
                            size={14}
                            className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                            aria-hidden="true"
                          />
                          <span>观察、解读与适用范围</span>
                        </button>
                      )}
                    >
                      <div className="archive-disclosure-body">
                        {presented.sections.length > 0 && (
                          <div className="archive-detail-blocks">
                            {presented.sections.map((section) => (
                              <section
                                className="archive-detail-block"
                                key={section.id}
                              >
                                <h4>{section.label}</h4>
                                {section.items && section.items.length > 1 ? (
                                  <ul>
                                    {section.items.map((entry, idx) => (
                                      <li key={idx}>{entry}</li>
                                    ))}
                                  </ul>
                                ) : (
                                  <p>{section.content}</p>
                                )}
                              </section>
                            ))}
                          </div>
                        )}

                        {presented.scope.length > 0 && (
                          <dl className="archive-scope-grid">
                            {presented.scope.map((entry) => (
                              <div key={entry.key}>
                                <dt>{entry.label}</dt>
                                <dd>{entry.value}</dd>
                              </div>
                            ))}
                          </dl>
                        )}

                        <RawJsonDisclosure label="查看原始记录 JSON" data={item} />
                      </div>
                    </Disclosure>

                    {presented.hasSources &&
                      renderSources(
                        presented.sourceStudyIds,
                        presented.sourceSessionIds,
                      )}
                  </article>
                );
              })}
        </div>
      )}
    </section>
  );
}
