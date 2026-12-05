import RecordId from "../../components/RecordId";
import { useEffect, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import type { Json } from "../../lib/api";
import { statusLabel } from "../../lib/api";

type Mutate = (path: string, body: Json) => Promise<void>;
export function JsonEditor({
  label,
  initial,
  submitLabel,
  disabled,
  onSubmit,
}: {
  label: string;
  initial: unknown;
  submitLabel: string;
  disabled: boolean;
  onSubmit: (value: Json) => Promise<void>;
}) {
  const [text, setText] = useState(() => JSON.stringify(initial, null, 2));
  const [error, setError] = useState("");
  return (
    <form
      className="form-stack"
      onSubmit={async (event) => {
        event.preventDefault();
        setError("");
        try {
          await onSubmit(JSON.parse(text));
        } catch (value) {
          setError(String(value));
        }
      }}
    >
      <label>
        {label}
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={8}
          spellCheck={false}
          required
        />
      </label>
      {error && (
        <p className="experiment-error" role="alert">
          {error}
        </p>
      )}
      <button className="secondary" disabled={disabled}>
        {submitLabel}
      </button>
    </form>
  );
}
export function ReviewForm({
  disabled,
  onReview,
}: {
  disabled: boolean;
  onReview: (actor: string, reason: string) => Promise<void>;
}) {
  const [actor, setActor] = useState(""),
    [reason, setReason] = useState("");
  return (
    <form
      className="form-stack"
      onSubmit={(event) => {
        event.preventDefault();
        void onReview(actor, reason);
      }}
    >
      <label>
        审核者
        <input
          value={actor}
          required
          onChange={(event) => setActor(event.target.value)}
        />
      </label>
      <label>
        审核依据与适用范围
        <textarea
          value={reason}
          required
          onChange={(event) => setReason(event.target.value)}
          rows={3}
        />
      </label>
      <button
        className="secondary"
        disabled={disabled || !actor.trim() || !reason.trim()}
      >
        保存审核
      </button>
    </form>
  );
}

export default function ResearchControls({
  study,
  busy,
  mutate,
  onApproval,
}: {
  study: Json;
  busy: boolean;
  mutate: Mutate;
  onApproval?: () => void;
}) {
  const state = study.state;
  const [correction, setCorrection] = useState("");
  const [references, setReferences] = useState("[]");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [confirmFinalTest, setConfirmFinalTest] = useState(false);
  const finalTestTriggerRef = useRef<HTMLButtonElement>(null);
  const finalTestCancelRef = useRef<HTMLButtonElement>(null);
  const active = study.actions?.some((row: Json) => row.status === "running");

  useEffect(() => {
    if (!state.frozen_run_id || state.test_run_id || active) {
      setConfirmFinalTest(false);
    }
  }, [state.frozen_run_id, state.test_run_id, active]);

  useEffect(() => {
    if (!confirmFinalTest) return;
    const raf = requestAnimationFrame(() => finalTestCancelRef.current?.focus());
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setConfirmFinalTest(false);
        requestAnimationFrame(() => finalTestTriggerRef.current?.focus());
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [confirmFinalTest]);

  return (
    <section className="research-control-panel" aria-label="研究控制">
      <div className="research-toolbar">
        <button
          className="secondary"
          type="button"
          disabled={busy}
          onClick={() => void mutate("pause", { paused: !state.paused })}
        >
          {state.paused ? "恢复研究调度" : "暂停研究调度"}
        </button>
        {state.stage !== "REPORT" && (
          <button
            className="secondary"
            type="button"
            disabled={busy || active}
            onClick={() =>
              void mutate("actions", { kind: "goal", model: "api" })
            }
          >
            按已批准范围继续
          </button>
        )}
        {onApproval && (
          <button className="secondary" type="button" onClick={onApproval}>
            审批范围与预算
          </button>
        )}
        {state.frozen_run_id && !state.test_run_id && (
          <button
            ref={finalTestTriggerRef}
            className={`secondary${confirmFinalTest ? " is-confirming" : ""}`}
            type="button"
            aria-expanded={confirmFinalTest}
            disabled={busy || active}
            onClick={() => setConfirmFinalTest((open) => !open)}
          >
            运行预留独立测试
          </button>
        )}
      </div>
      {confirmFinalTest && state.frozen_run_id && !state.test_run_id && (
        <div
          className="research-inline-confirm"
          role="region"
          aria-label="确认运行预留独立测试"
          aria-live="polite"
        >
          <div className="research-inline-confirm-copy">
            <AlertTriangle size={15} aria-hidden="true" />
            <span>
              使用已选定候选运行独立测试？这会消耗一次预留测试机会。
            </span>
          </div>
          <div className="research-inline-confirm-actions">
            <button
              ref={finalTestCancelRef}
              type="button"
              className="secondary research-inline-confirm-cancel"
              disabled={busy}
              onClick={() => {
                setConfirmFinalTest(false);
                requestAnimationFrame(() => finalTestTriggerRef.current?.focus());
              }}
            >
              取消
            </button>
            <button
              type="button"
              className="primary research-inline-confirm-submit"
              disabled={busy || active}
              onClick={() => {
                setConfirmFinalTest(false);
                void mutate("actions", { kind: "final-test", model: "api" });
              }}
            >
              {busy ? "正在提交…" : "确认运行测试"}
            </button>
          </div>
        </div>
      )}
      {state.paused && (
        <p className="experiment-source-note">
          已暂停后续调度，已提交的计算可能仍在运行。
        </p>
      )}
      <details className="experiment-disclosure">
        <summary>研究计划与批准范围</summary>
        <JsonEditor
          key={`plan-${state.plan_revision}`}
          label="研究计划与候选参数"
          initial={{ plan: state.plan, candidates: state.proposed_candidates }}
          submitLabel="保存计划审阅"
          disabled={busy || active}
          onSubmit={(value) => mutate("plan", value)}
        />
        <JsonEditor
          key={`policy-${study.spec.policy.approved_at ?? "current"}`}
          label="允许的参数、预算与数据范围"
          initial={study.spec.policy}
          submitLabel="保存批准范围"
          disabled={busy}
          onSubmit={(value) => mutate("policy", value)}
        />
      </details>
      {!!state.clarifications?.filter(
        (row: Json) => !state.answers?.[row.question_id],
      ).length && (
        <form
          className="form-stack"
          onSubmit={(event) => {
            event.preventDefault();
            void mutate("answers", answers);
          }}
        >
          {state.clarifications
            .filter((row: Json) => !state.answers?.[row.question_id])
            .map((row: Json) => (
              <label key={row.question_id}>
                {row.question}
                <input
                  required
                  value={answers[row.question_id] ?? ""}
                  onChange={(event) =>
                    setAnswers((old) => ({
                      ...old,
                      [row.question_id]: event.target.value,
                    }))
                  }
                />
                {row.options?.length > 0 && (
                  <small>{row.options.join(" / ")}</small>
                )}
              </label>
            ))}
          <button className="secondary" disabled={busy}>
            提交澄清
          </button>
        </form>
      )}
      <details className="experiment-disclosure">
        <summary>纠正研究理解</summary>
        <form
          className="form-stack"
          onSubmit={async (event) => {
            event.preventDefault();
            setError("");
            try {
              await mutate("correction", {
                text: correction,
                references: JSON.parse(references),
              });
            } catch (value) {
              setError(String(value));
            }
          }}
        >
          <label>
            需要纠正的观察或解释
            <textarea
              required
              value={correction}
              rows={3}
              onChange={(event) => setCorrection(event.target.value)}
            />
          </label>
          <label>
            来源引用（JSON 数组，未引用时留为 []）
            <textarea
              value={references}
              rows={2}
              onChange={(event) => setReferences(event.target.value)}
            />
          </label>
          <button className="secondary" disabled={busy || !correction.trim()}>
            保存纠正
          </button>
        </form>
        {error && (
          <p className="experiment-error" role="alert">
            {error}
          </p>
        )}
      </details>
      {(study.analyses ?? []).map((analysis: Json) => (
        <details className="experiment-disclosure" key={analysis.analysis_id}>
          <summary>
            分析 · {statusLabel[analysis.status] ?? analysis.status} ·{" "}
            {analysis.mode === "external"
              ? "外部研究者"
              : analysis.source === "simulated-model"
                ? "模拟分析"
                : "模型 API"}
          </summary>
          <RecordId label="分析 ID" value={analysis.analysis_id} />
          {analysis.error && (
            <p className="experiment-warning">
              {typeof analysis.error === "string"
                ? analysis.error
                : JSON.stringify(analysis.error)}
            </p>
          )}
          {analysis.mode === "external" &&
            ["waiting_external", "decision_ready"].includes(
              analysis.status,
            ) && (
              <JsonEditor
                label="外部研究决策"
                initial={
                  analysis.decision ?? {
                    action: "clarify",
                    rationale: "",
                    evidence: [],
                  }
                }
                submitLabel="提交研究决策"
                disabled={busy}
                onSubmit={(decision) =>
                  mutate("decision", {
                    analysis_id: analysis.analysis_id,
                    decision,
                  })
                }
              />
            )}
          <div className="research-toolbar">
            {[
              "interrupted",
              "cancelled",
              "blocked",
              "failed",
              "model_error",
              "deadline",
              "tool_error",
              "budget_exhausted",
            ].includes(analysis.status) && (
              <button
                className="secondary"
                disabled={busy}
                onClick={() =>
                  void mutate("analysis-resume", {
                    analysis_id: analysis.analysis_id,
                  })
                }
              >
                恢复分析
              </button>
            )}
            {[
              "pending",
              "running",
              "waiting_external",
              "decision_ready",
            ].includes(analysis.status) && (
              <button
                className="secondary"
                disabled={busy}
                onClick={() =>
                  void mutate("analysis-cancel", {
                    analysis_id: analysis.analysis_id,
                  })
                }
              >
                取消分析
              </button>
            )}
          </div>
          <details>
            <summary>分析原始记录</summary>
            <pre>{JSON.stringify(analysis, null, 2)}</pre>
          </details>
        </details>
      ))}
    </section>
  );
}
