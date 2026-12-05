import { useEffect, useState } from "react";
import {
  Folder,
  FolderOpen,
  FolderInput,
  ShieldCheck,
  MessageSquare,
  LoaderCircle,
  ChevronRight,
  X,
} from "lucide-react";
import {
  api,
  type Json,
  type Project,
  type Snapshot,
  statusLabel,
} from "../lib/api";
import Markdown, { CopyButton } from "../lib/Markdown";
import type { Detail } from "./Conversation";
import ResearchEvidence from "./research/ResearchEvidence";
import ResearchArchive from "./research/ResearchArchive";
import { presentReportRunRef } from "./research/archivePresentation";
import RecordId from "../components/RecordId";
import Disclosure from "../components/ui/Disclosure";
import Select from "../components/ui/Select";
import FolderBrowser from "./FolderBrowser";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";
import { Dialog } from "./sheets/Dialog";
import { OpenProject } from "./sheets/OpenProjectDialog";
import { ConnectionsPanel } from "./sheets/ConnectionsPanel";

export { Dialog, OpenProject, ConnectionsPanel };

const ROLE_NAMES: Record<string, string> = {
  main: "主模型",
  summary: "上下文压缩",
  reviewer: "权限审查",
  review: "权限审查",
  analysis: "结果分析",
  title: "会话命名",
};

function formatCurrencySymbol(currency?: string | null): string {
  if (currency === "CNY") return "¥";
  if (currency === "USD" || !currency) return "$";
  return `${currency} `;
}

function SessionSettings({
  snapshot,
  onDone,
}: {
  snapshot: Snapshot;
  onDone: () => void;
}) {
  const [value, setValue] = useState(snapshot.metadata.settings);
  const [error, setError] = useState("");
  return (
    <form
      className="form-stack"
      onSubmit={async (e) => {
        e.preventDefault();
        try {
          await api(
            "/sessions/" + snapshot.metadata.id + "/settings",
            "PATCH",
            value,
          );
          onDone();
        } catch (err) {
          setError(String(err));
        }
      }}
    >
      <div className="form-grid-3">
        <label>
          工作窗口 · tokens
          <input
            type="number"
            min="1000"
            max={snapshot.capabilities.context_limit ?? undefined}
            step="1"
            value={value.working_window_tokens}
            onChange={(e) =>
              setValue({
                ...value,
                working_window_tokens: Number(e.target.value),
              })
            }
          />
        </label>
        <label>
          输出预留 · tokens
          <Select aria-label="输出预留 tokens" value={String(value.output_reserve)}
            onValueChange={(next) => setValue({ ...value, output_reserve: Number(next) })}
            options={[8192, 16384, 32768].map((n) => ({ value: String(n), label: n.toLocaleString() }))} />
        </label>
        <label>
          安全余量 · tokens
          <input
            type="number"
            min="0"
            step="1024"
            value={value.safety_margin}
            onChange={(e) =>
              setValue({ ...value, safety_margin: Number(e.target.value) })
            }
          />
        </label>
      </div>
      {error && <p className="form-error">{error}</p>}
      <footer className="form-footer">
        <button className="primary">保存设置</button>
      </footer>
    </form>
  );
}

function StudyApprovalPanel({
  sid,
  studyId,
  onDone,
}: {
  sid: string;
  studyId: string;
  onDone: () => void;
}) {
  const [data, setData] = useState<Json | null>(null);
  const [actor, setActor] = useState("研究者");
  const [start, setStart] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const endpoint = `/sessions/${sid}/studies/${studyId}/approval`;
  useEffect(() => {
    void api(endpoint)
      .then(setData)
      .catch((e) => setError(String(e)));
  }, [endpoint]);
  async function submit() {
    if (!data) return;
    setBusy(true);
    try {
      const { spec, contract, approval } = data;
      await api(endpoint, "POST", {
        approval: {
          actor,
          contract_revision: contract.revision,
          revision: (approval?.revision ?? 0) + 1,
          datasets: [spec.case_id],
          data_classes: [contract.data_class],
          executors: ["local"],
          parameter_ranges: spec.policy.parameters,
          compute_budget: {
            max_runs: spec.policy.max_runs,
            total_seconds: spec.policy.total_seconds,
            per_run_seconds: spec.policy.per_run_seconds,
          },
        },
        start,
      });
      onDone();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="form-stack"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      {data && (
        <>
          <Markdown text={data.spec.objective} />
          <dl className="scope-facts">
            <div>
              <dt>数据</dt>
              <dd>
                {data.spec.case_id} · {data.contract.data_class}
              </dd>
            </div>
            <div>
              <dt>评价</dt>
              <dd>
                {data.spec.evaluation.metric} · {data.spec.evaluation.units}
              </dd>
            </div>
            <div>
              <dt>范围</dt>
              <dd>
                {data.spec.policy.max_runs} runs ·{" "}
                {data.spec.policy.total_seconds}s
              </dd>
            </div>
          </dl>
          <details className="advanced-settings approval-contract-disclosure">
            <summary>参数与科学契约</summary>
            <pre>
              {JSON.stringify(
                {
                  parameters: data.spec.policy.parameters,
                  contract: data.contract,
                },
                null,
                2,
              )}
            </pre>
          </details>
          <label className="approval-actor-field">
            授权人
            <input
              required
              value={actor}
              onChange={(e) => setActor(e.target.value)}
            />
          </label>
          <label className="check-label">
            <input
              type="checkbox"
              checked={start}
              onChange={(e) => setStart(e.target.checked)}
            />
            授权 Goal 并开始研究
          </label>
          <footer className="form-footer">
            <button className="primary" disabled={busy}>
              {busy ? "提交中…" : "批准科学范围"}
            </button>
          </footer>
        </>
      )}
      {error && <p className="form-error">{error}</p>}
    </form>
  );
}

export function ProjectSettings({
  project,
  openAccess = false,
  onDone,
  onClose = onDone,
  onRemove,
}: {
  project: Project;
  openAccess?: boolean;
  onDone: () => void;
  onClose?: () => void;
  onRemove?: () => void;
}) {
  const [name, setName] = useState(project.name);
  const [root, setRoot] = useState(project.root_uri);
  const [dataClass, setDataClass] = useState(
    project.data_class ?? "approved_external",
  );
  const [trust, setTrust] = useState(!!project.trusted);
  const [grants, setGrants] = useState({ ...project.grants });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const local = project.executor_id === "local";
  const workspace = useWorkspaceLocation();
  const [browsing, setBrowsing] = useState(false);
  function selectFolder(path: string) {
    if (path !== root) {
      setRoot(path);
      setGrants({});
      setTrust(true);
    }
    setBrowsing(false);
  }
  const folderName = root.split(/[/\\]/).filter(Boolean).pop() ?? root;
  if (browsing) return <FolderBrowser initialPath={root} onChoose={selectFolder} onCancel={() => setBrowsing(false)} />;
  return (
    <form
      className="form-stack project-editor"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError("");
        try {
          await api("/projects/" + project.id, "PATCH", {
            name: name.trim(),
            trusted: trust,
            data_class: dataClass,
            grants,
            ...(root !== project.root_uri ? { root_uri: root } : {}),
          });
          onDone();
        } catch (e) {
          setError(String(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <label className="project-name-field">
        <FolderOpen size={20} />
        <input
          aria-label="项目名称"
          required
          autoFocus
          maxLength={120}
          value={name}
          onFocus={(e) => e.target.select()}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <section className="project-source-section">
        <h3 className="field-caption">源文件夹</h3>
        <div className="project-source">
          <div className="project-source-row">
            <Folder size={19} />
            <div>
              <strong>{folderName}</strong>
              <small className="path-text" title={root}>
                {root}
              </small>
            </div>
            <span className="executor-tag">
              {local ? workspace?.host || "当前工作台" : project.executor_id}
            </span>
          </div>
          {local && (
            <button
              type="button"
              className="source-folder-action"
              disabled={busy}
              onClick={async () => {
                if (!window.ciraNative?.chooseFolder || workspace?.mode === "remote") {
                  setBrowsing(true);
                  return;
                }
                setBusy(true);
                setError("");
                try {
                  const path = await window.ciraNative.chooseFolder();
                  if (path) selectFolder(path);
                } catch (e) {
                  setError(String(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              <FolderInput size={17} />
              更换文件夹
            </button>
          )}
        </div>
      </section>
      <details className="advanced-settings project-access" open={openAccess || undefined}>
        <summary>
          <ShieldCheck size={15} />
          访问与执行
        </summary>
        <div className="form-stack">
          <label className="check-label">
            <input
              type="checkbox"
              checked={trust}
              onChange={(e) => setTrust(e.target.checked)}
            />
            信任此项目
          </label>
          <label>
            资料范围
            <Select
              aria-label="资料范围"
              value={dataClass}
              onValueChange={(value) =>
                setDataClass(
                  value as NonNullable<Project["data_class"]>,
                )
              }
              options={[
                { value: "approved_external", label: "允许当前模型使用" },
                { value: "synthetic_public", label: "公开合成资料" },
                { value: "local_sensitive", label: "仅限本地" },
                { value: "private_test", label: "私有测试资料" },
              ]}
            />
          </label>
          {[
            { id: "edit", label: "受控文件编辑" },
            { id: "execute", label: "项目命令执行" },
            { id: "network", label: "项目网络操作" },
          ].map((item) => (
            <label className="check-label" key={item.id}>
              <input
                type="checkbox"
                checked={!!grants[item.id]}
                onChange={(e) =>
                  setGrants({ ...grants, [item.id]: e.target.checked })
                }
              />
              {item.label}
            </label>
          ))}
        </div>
      </details>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <footer className="form-footer">
        {onRemove && (
          <button className="danger-button" type="button" onClick={onRemove}>
            <X size={14} />
            移除项目
          </button>
        )}
        <button type="button" onClick={onClose}>
          取消
        </button>
        <button className="primary" disabled={busy || !name.trim()}>
          {busy ? "处理中…" : "保存"}
        </button>
      </footer>
    </form>
  );
}

export default function DetailSheet({
  detail,
  snapshot,
  onClose,
  onDone,
  onSession,
}: {
  detail: Detail;
  onSession: (sessionId: string) => void;
  snapshot: Snapshot | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const [researchApproval, setResearchApproval] = useState(false);
  const [loaded, setLoaded] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [title, setTitle] = useState(detail.data.title ?? "");
  useEffect(() => {
    let cancelled = false;
    setLoaded(null);
    setError("");
    setTitle(detail.data.title ?? "");
    const task = detail.data.task_id;
    const reference = detail.data.evidence_url
      ?.replace(/^evidence:(?:\/\/)?/, "")
      .split("/");
    const endpoint =
      reference?.length > 1
        ? `/sessions/${detail.data.session_id}/evidence?kind=${encodeURIComponent(reference[0])}&id=${encodeURIComponent(reference.slice(1).join("/"))}`
        : detail.kind === "text" && detail.data.artifact_id && !detail.data.text
          ? `/sessions/${detail.data.session_id}/artifacts/${encodeURIComponent(detail.data.artifact_id)}?offset=${Number(detail.data.offset ?? 0)}`
        : detail.kind === "project-report"
          ? `/sessions/${detail.data.session_id}/project-report?${new URLSearchParams({ path: detail.data.path })}`
        : detail.kind === "changes"
          ? "/tasks/" + task + "/changes"
          : detail.kind === "report"
            ? "/tasks/" + task + "/report"
            : detail.kind === "costs"
              ? "/sessions/" + detail.data.sid + "/costs"
              : null;
    if (endpoint)
      void api(endpoint)
        .then((data) => {
          if (!cancelled) setLoaded(data);
        })
        .catch((e) => setError(String(e)));
    return () => {
      cancelled = true;
    };
  }, [detail]);
  const done = () => {
    onDone();
    onClose();
  };
  return (
    <Dialog
      title={detail.title}
      onClose={onClose}
      wide={["changes", "professional", "research-archive", "report", "project-report"].includes(detail.kind)}
    >
      <div
        className={
          "sheet-body " +
          (["professional", "research-archive"].includes(detail.kind) ? "professional-body" : "")
        }
      >
        {error && <p className="form-error">{error}</p>}
        {detail.kind === "research-archive" && <ResearchArchive onSession={onSession} />}
        {detail.kind === "connections" && <ConnectionsPanel onDone={onDone} />}
        {detail.kind === "project-settings" && (
          <ProjectSettings project={detail.data.project} openAccess={detail.data.openAccess} onDone={done} />
        )}
        {detail.kind === "settings" && (
          <SessionSettings
            snapshot={snapshot ?? detail.data.snapshot}
            onDone={done}
          />
        )}
        {detail.kind === "study-approval" && snapshot && (
          <StudyApprovalPanel
            sid={snapshot.metadata.id}
            studyId={detail.data.study_id}
            onDone={done}
          />
        )}
        {detail.kind === "rename" && (
          <form
            className="form-stack"
            onSubmit={async (e) => {
              e.preventDefault();
              try {
                await api("/sessions/" + detail.data.id, "PATCH", { title });
                done();
              } catch (err) {
                setError(String(err));
              }
            }}
          >
            <label className="rename-field">
              <MessageSquare size={18} />
              <input
                aria-label="聊天名称"
                required
                autoFocus
                value={title}
                onFocus={(e) => e.target.select()}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={120}
              />
            </label>
            <footer className="form-footer">
              <button type="button" onClick={onClose}>
                取消
              </button>
              <button className="primary" disabled={!title.trim()}>
                保存
              </button>
            </footer>
          </form>
        )}
        {detail.kind === "changes" &&
          (loaded ? (
            <div className="diff-sheet">
              {loaded.changes.map((change: Json) => (
                <section key={change.id}>
                  <header>
                    <strong>{change.path}</strong>
                    <span>
                      <em>+{change.add}</em>
                      <b>−{change.delete}</b>
                      <CopyButton text={change.patch} label="复制 Diff" />
                    </span>
                  </header>
                  <pre>
                    {change.patch.split("\n").map((line: string, i: number) => (
                      <span
                        key={i}
                        className={
                          line.startsWith("+")
                            ? "diff-add"
                            : line.startsWith("-")
                              ? "diff-delete"
                              : line.startsWith("@@")
                                ? "diff-hunk"
                                : ""
                        }
                      >
                        {line + "\n"}
                      </span>
                    ))}
                  </pre>
                </section>
              ))}
              {!loaded.changes.length && (
                <p className="empty-state">此任务没有文件修改</p>
              )}
            </div>
          ) : (
            <LoaderCircle className="spinner" size={20} />
          ))}
        {detail.kind === "project-report" && (loaded
          ? <article className="task-report">
              <div className="report-meta"><span>{loaded.path}</span><CopyButton text={loaded.text} label="复制报告" /></div>
              <Markdown text={loaded.text} sessionId={detail.data.session_id} documentPath={loaded.path} />
            </article>
          : !error && <LoaderCircle className="spinner" size={20} />)}
        {detail.kind === "report" &&
          (loaded ? (
            <article className="task-report">
              <div className="report-meta">
                <span>{statusLabel[loaded.status] ?? loaded.status}</span>
                <span>版本 {loaded.revision}</span>
                <CopyButton text={loaded.summary_markdown} />
              </div>
              <Markdown text={loaded.summary_markdown} sessionId={snapshot?.metadata.id} />
              <h3>实际验证</h3>
              {loaded.validation_refs.length ? (
                loaded.validation_refs.map((v: Json) => (
                  <div className="report-validation" key={v.job_id}>
                    <code>{v.command}</code>
                    <span>
                      {statusLabel[v.status] ?? v.status} · exit{" "}
                      {v.exit_code ?? "—"}
                    </span>
                  </div>
                ))
              ) : (
                <p className="meta">没有记录到命令验证</p>
              )}
              {loaded.run_refs.length > 0 && (
                <>
                  <h3>实验结果</h3>
                  <div className="report-run-list">
                    {loaded.run_refs.map((run: Json) => {
                      const summary = presentReportRunRef(run, statusLabel);
                      return (
                        <section
                          className="report-run-card"
                          key={run.run_id}
                        >
                          <header className="report-run-header">
                            <strong title={summary.runId}>{summary.title}</strong>
                            <div className="report-run-badges">
                              {summary.simulated && (
                                <span className="report-run-badge is-neutral">
                                  MOCK
                                </span>
                              )}
                              <span
                                className={`report-run-badge is-${summary.statusTone}`}
                              >
                                {summary.statusText}
                              </span>
                              <span
                                className={`report-run-badge is-${summary.evaluationTone}`}
                              >
                                {summary.evaluationText}
                              </span>
                            </div>
                          </header>
                          <div className="report-run-meta">
                            <RecordId label="运行 ID" value={summary.runId} />
                            {summary.stopReasonText && (
                              <span className="report-run-stop">
                                停止条件：{summary.stopReasonText}
                              </span>
                            )}
                          </div>
                          {summary.metrics.length > 0 && (
                            <dl className="report-run-metrics">
                              {summary.metrics.map((metric) => (
                                <div key={metric.key}>
                                  <dt>{metric.label}</dt>
                                  <dd title={String(metric.raw)}>
                                    {metric.formatted}
                                  </dd>
                                </div>
                              ))}
                            </dl>
                          )}
                          <Disclosure
                            className="report-run-disclosure"
                            trigger={({ open, buttonProps }) => (
                              <button
                                {...buttonProps}
                                className="report-run-disclosure-trigger"
                              >
                                <ChevronRight
                                  size={13}
                                  className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                                  aria-hidden="true"
                                />
                                <span>查看原始运行 JSON</span>
                              </button>
                            )}
                          >
                            <div className="report-run-json">
                              <pre>{JSON.stringify(run, null, 2)}</pre>
                            </div>
                          </Disclosure>
                        </section>
                      );
                    })}
                  </div>
                </>
              )}
              <h3>用量</h3>
              <p>
                {loaded.usage_totals.requests} requests ·{" "}
                {loaded.usage_totals.estimated_cost == null
                  ? "未知"
                  : `${formatCurrencySymbol(loaded.usage_totals.currency)}${loaded.usage_totals.estimated_cost}`}{" "}
                估算
              </p>
              {loaded.limitations.map((s: string) => (
                <p className="meta" key={s}>
                  {s}
                </p>
              ))}
            </article>
          ) : (
            <p className="empty-state">报告尚未生成</p>
          ))}
        {detail.kind === "text" && (
          <>
            {detail.data.source_url && (
              <div className="sheet-source-bar">
                <a
                  href={detail.data.source_url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="text-link"
                >
                  打开原文 ↗
                </a>
              </div>
            )}
            <pre className="raw-detail">
              {loaded?.text ??
                (loaded ? JSON.stringify(loaded, null, 2) : detail.data.text)}
            </pre>
            <div className="sheet-action-bar">
              <CopyButton
                buttonText="复制内容"
                text={
                  loaded?.text ??
                  (loaded ? JSON.stringify(loaded, null, 2) : detail.data.text)
                }
              />
              {detail.data.artifact_id && (!loaded || loaded.has_more) && (
                <button
                  type="button"
                  className="secondary"
                  onClick={async () => {
                    try {
                      const result = await api(
                        `/sessions/${detail.data.session_id}/artifacts/${detail.data.artifact_id}?offset=${loaded?.next_offset ?? 0}`,
                      );
                      setLoaded({
                        ...result,
                        text: (loaded?.text ?? "") + result.text,
                      });
                    } catch (e) {
                      setError(String(e));
                    }
                  }}
                >
                  读取{loaded ? "下一页" : "原始制品"}
                </button>
              )}
            </div>
          </>
        )}
        {detail.kind === "costs" && loaded && (() => {
          const currencySymbol = formatCurrencySymbol(loaded.currency);
          return (
            <>
              <dl className="scope-facts">
                <div>
                  <dt>{loaded.cost_is_subtotal ? "估算费用（小计）" : "估算费用"}</dt>
                  <dd>
                    {loaded.estimated_cost == null
                      ? "—"
                      : `${currencySymbol}${loaded.estimated_cost}`}
                    {loaded.unknown_requests > 0
                      ? `（含 ${loaded.unknown_requests} 次未知用量）`
                      : ""}
                  </dd>
                </div>
                <div>
                  <dt>输入 token</dt>
                  <dd>{loaded.input_total?.toLocaleString()}</dd>
                </div>
                <div>
                  <dt>缓存读取比例</dt>
                  <dd>
                    {loaded.cache_read_ratio == null
                      ? "暂无数据"
                      : `${(loaded.cache_read_ratio * 100).toFixed(1)}%（覆盖 ${loaded.cache_usage_covered_requests ?? 0}/${loaded.cache_usage_total_requests ?? 0} 次）`}
                  </dd>
                </div>
                {(loaded.aborted_requests ?? 0) > 0 && (
                  <div>
                    <dt>主动中断</dt>
                    <dd>{loaded.aborted_requests} 次</dd>
                  </div>
                )}
              </dl>
              <h3>角色账本</h3>
              {Object.entries(loaded.roles).map(([role, data]) => {
                const entry = data as Json;
                return (
                  <div className="cost-row" key={role}>
                    <span>{ROLE_NAMES[role] ?? role}</span>
                    <span>
                      {entry.requests} 次请求
                      {entry.cache_read_ratio != null
                        ? ` · 缓存 ${(entry.cache_read_ratio * 100).toFixed(1)}%`
                        : ""}
                      {entry.aborted > 0 ? ` · 中断 ${entry.aborted}` : ""}
                    </span>
                    <span>
                      {entry.cost == null
                        ? "—"
                        : `${currencySymbol}${entry.cost}${entry.unknown > 0 ? "（小计）" : ""}`}
                    </span>
                  </div>
                );
              })}
            </>
          );
        })()}
        {detail.kind === "professional" && (
          researchApproval && snapshot ? <div className="research-evidence">
            <button className="text-link" onClick={() => setResearchApproval(false)}>返回研究证据</button>
            <StudyApprovalPanel sid={snapshot.metadata.id} studyId={detail.data.study_id} onDone={() => { setResearchApproval(false); onDone(); }} />
          </div> : <ResearchEvidence key={detail.data.study_id} studyId={detail.data.study_id}
            onApproval={snapshot ? () => setResearchApproval(true) : undefined}
            onEvidence={snapshot ? (evidence) => {
              window.dispatchEvent(new CustomEvent("cira:append-evidence", { detail: { sid: snapshot.metadata.id, evidence } }));
              onClose();
            } : undefined} />
        )}
      </div>
    </Dialog>
  );
}
