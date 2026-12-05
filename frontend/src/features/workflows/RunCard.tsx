import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  ChevronRight,
  ExternalLink,
  FileCheck,
  GitBranch,
  Image,
  ImageOff,
  Pause,
  Play,
  SlidersHorizontal,
  Square,
  TrendingDown,
  X,
} from "lucide-react";
import { api, duration, type Json } from "../../lib/api";
import {
  metricUnit,
  TERMINAL_WORKFLOW_STATES,
  workflowTimeline,
} from "../../lib/workflowState";
import type { WorkflowController } from "../../lib/useScientificWorkflows";
import Disclosure from "../../components/ui/Disclosure";
import RecordId from "../../components/RecordId";
import ImagePreview from "../../components/ImagePreview";
import { runLabel, workflowLabel } from "../../lib/recordNames";
import NumericalProgress, { currentIterationOf } from "./NumericalProgress";
import { ScientificResultTable } from "../../lib/ScientificResultTable";
import { formatNumber, regionLabels, resultMetricKeys, metricLabel } from "../../lib/numberDisplay";
import { diagnosticDisplayLabel, resultMetrics } from "../../lib/resultPresentation";
import { formatAlgorithmTag } from "../../lib/algorithmNames";

const algorithmLabel = (library: string, id: string, variant?: string) =>
  formatAlgorithmTag(library, id, variant);

export const workflowStatusLabels: Record<string, string> = {
  ready: "等待执行",
  running: "执行中",
  waiting_for_job: "等待计算回执",
  completed: "已完成",
  completed_with_failures: "已结束，含失败结果",
  failed: "执行失败",
  cancelled: "已停止",
  cancelling: "正在停止",
  succeeded: "已完成",
  reused: "复用已有结果",
  pending: "待执行",
  resource_wait: "等待算力",
  waiting_approval: "等待审批",
};

const stopLabels: Record<string, string> = {
  max_iter: "达到迭代上限",
  direct: "直接求解完成",
  maximum_iterations_reached: "达到迭代预算",
  max_iterations: "达到迭代上限",
  iteration_limit: "达到迭代上限",
  budget_exhausted: "达到运行上限",
  walltime_limit: "达到时间上限",
  execution_error: "执行错误",
  cancelled: "已停止",
  converged: "求解器报告收敛",
  completed: "求解器已完成",
  schedule_complete: "完成设定频率序列",
  line_search_failed: "线搜索失败",
  time_limit: "达到时间上限",
  backend_success_no_native_stop_reason: "后端已完成，未报告停止条件",
};

const reuseStageLabels: Record<string, string> = {
  data: "数据",
  acquisition: "采集",
  observation: "观测",
};

type ProgressTone =
  | "running"
  | "paused"
  | "complete"
  | "warning"
  | "failed"
  | "cancelled"
  | "pending";

function stageStatusText(
  state: string,
  active: boolean,
  flow?: Json,
): string {
  if (active && flow?.paused) return "已暂停调度";
  if (active && flow?.status === "cancelling") return "等待停止回执";
  return workflowStatusLabels[state] ?? state;
}

function stageDetails(step: ReturnType<typeof workflowTimeline>[number], flow: Json, liveRuns: Json[]) {
  const { id } = step;
  const detail: string[] = [];
  if (id === "data" && flow.plan?.asset?.name) detail.push(flow.plan.asset.name);
  if (id === "data") {
    for (const [key, label] of [["acquisition", "采集来源"], ["observation", "观测来源"]]) {
      const node = flow.nodes?.[key];
      if (step.node_ids.includes(key) && node?.refs?.length)
        detail.push(`${label} · ${node.state === "reused" ? "沿用原记录" : "已登记"}`);
    }
  }
  if (id === "reconstruct" && step.mode === "execute") {
    for (const row of flow.report?.results ?? liveRuns) {
      const iteration = row.numerical_stopping?.completed_iterations
        ?? row.numerical_stopping?.actual_iterations ?? currentIterationOf(row);
      if (iteration != null)
        detail.push(`${runLabel(row, flow.plan?.library_id)} · ${iteration} 次迭代`);
    }
  }
  if (id === "evaluate") {
    for (const result of flow.nodes?.evaluate?.evaluations ?? []) {
      if (result.reason_code === "no_ground_truth") detail.push("图像指标不可用：无真值");
      const voltages = Object.entries(result.metrics ?? {}).filter(([metric]) => metric.startsWith("voltage."));
      if (voltages.length) {
        const row = flow.report?.results?.find((r: Json) => r.run_id === result.run_id);
        detail.push([runLabel(row ?? result, flow.plan?.library_id), ...voltages.map(([metric, value]) =>
          `${metricLabel(metric)} ${formatNumber(value, metric)} ${metricUnit(metric, result)}`)].join(" · "));
      }
    }
  }
  return [...new Set(detail)];
}

export function WorkflowTimeline({
  flow,
  motion = true,
  expanded,
  defaultExpanded = false,
  summaryExtra,
  statusId,
  liveRuns = [],
  onSourceRun,
}: {
  flow?: Json;
  motion?: boolean;
  expanded?: boolean;
  defaultExpanded?: boolean;
  summaryExtra?: string;
  statusId?: string;
  liveRuns?: Json[];
  onSourceRun?: (runId: string) => boolean | void;
}) {
  const terminal = flow ? TERMINAL_WORKFLOW_STATES.has(flow.status) : false;
  const stages = workflowTimeline(flow).map((step) => ({
    ...step,
    statusLabel: step.state === "reused" ? "已复用" : stageStatusText(step.state, step.active, flow),
  }));
  const mixedReuse = flow?.timeline_plan && stages.some((step) => step.mode === "reuse");
  const completedCount = stages.filter((stage) => stage.done).length;
  const activeStage = stages.find((stage) => stage.active);
  const failedStage = stages.find((stage) => stage.failed);

  let badgeLabel = "待确认方案";
  let badgeTone: ProgressTone = "pending";
  let stageSummary = "确认后显示实验阶段";

  if (flow) {
    if (!terminal) {
      if (flow.paused) {
        badgeLabel = "已暂停调度";
        badgeTone = "paused";
      } else if (flow.status === "cancelling") {
        badgeLabel = "正在停止";
        badgeTone = "paused";
      } else {
        badgeLabel = workflowStatusLabels[flow.status] ?? "执行中";
        badgeTone = "running";
      }
      stageSummary = activeStage
        ? `第 ${activeStage.index + 1} / ${stages.length} 阶段 · ${activeStage.label}`
        : `${completedCount} / ${stages.length} 阶段完成`;
    } else {
      badgeLabel = workflowStatusLabels[flow.status] ?? flow.status;
      if (failedStage) badgeTone = "failed";
      else if (flow.status === "completed") badgeTone = "complete";
      else if (flow.status === "completed_with_failures") badgeTone = "warning";
      else if (flow.status === "failed") badgeTone = "failed";
      else if (flow.status === "cancelled") badgeTone = "cancelled";
      else badgeTone = "pending";

      if (summaryExtra && !flow.timeline_plan) {
        stageSummary = `${completedCount}/${stages.length} 阶段 · ${summaryExtra}`;
      } else if (failedStage) {
        stageSummary = `${completedCount}/${stages.length} 阶段 · ${failedStage.label}失败`;
      } else {
        stageSummary = `${completedCount}/${stages.length} 阶段完成`;
      }
    }
  }

  const isFlowing = Boolean(motion && activeStage?.running);

  return (
    <div
      className={`workflow-progress-compact${motion ? "" : " motion-paused"}`}
      aria-label="实验阶段进度"
    >
      <Disclosure
        open={expanded}
        defaultOpen={defaultExpanded}
        className="workflow-progress-disclosure"
        panelClassName="workflow-stage-panel"
        panelRole="region"
        trigger={({ open, buttonProps }) => (
          <>
            <div
              className="workflow-progress-head"
              id={statusId}
              tabIndex={statusId ? -1 : undefined}
              aria-live="polite"
            >
              <div className="workflow-progress-headline">
                <span className={`workflow-status-pill is-${badgeTone}`}>
                  {badgeTone === "running" && (
                    <span
                      className="workflow-status-dot pulse-icon"
                      aria-hidden="true"
                    />
                  )}
                  {badgeTone === "complete" && (
                    <Check size={11} aria-hidden="true" />
                  )}
                  {(badgeTone === "failed" || badgeTone === "warning") && (
                    <AlertCircle size={11} aria-hidden="true" />
                  )}
                  {badgeTone === "paused" && (
                    <Pause size={10} aria-hidden="true" />
                  )}
                  <span>{badgeLabel}</span>
                </span>
                <span
                  className={`workflow-progress-stage-text${isFlowing ? " workflow-stage-label is-flowing" : ""}`}
                  title={stageSummary}
                >
                  {stageSummary}
                </span>
              </div>
              {!!stages.length && <button
                {...buttonProps}
                className="workflow-stages-toggle"
                aria-label={`${open ? "收起" : "展开"} ${stages.length} 阶段详情`}
              >
                <span>{open ? "收起" : "阶段"}</span>
                <ChevronRight
                  size={13}
                  className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                  aria-hidden="true"
                />
              </button>}
            </div>
            <ol className="workflow-segment-bar" aria-label={`${stages.length} 阶段进度条`}>
              {stages.map((stage) => {
                const segClass = stage.failed
                  ? "is-failed"
                  : stage.done
                    ? "is-complete"
                    : stage.active
                      ? stage.running
                        ? "is-current"
                        : "is-paused"
                      : "is-pending";
                return (
                  <li
                    key={stage.id}
                    className={`workflow-segment ${segClass}`}
                    title={`${stage.index + 1}. ${stage.label} · ${stage.statusLabel}`}
                    aria-current={stage.active ? "step" : undefined}
                    data-stage={stage.id}
                  >
                    {stage.running && (
                      <span
                        className="workflow-segment-pulse pulse-icon"
                        aria-hidden="true"
                      />
                    )}
                  </li>
                );
              })}
            </ol>
          </>
        )}
      >
        <ol className="workflow-stage-breakdown" aria-label="实验阶段">
          {stages.map((stage) => (
            <li
              key={stage.id}
              className={`workflow-stage-row${stage.done ? " is-complete" : ""}${stage.active ? " is-current" : ""}${stage.failed ? " is-failed" : ""}`}
              aria-current={stage.active ? "step" : undefined}
            >
              <span className="workflow-stage-row-mark" aria-hidden="true">
                {stage.done ? (
                  <Check size={11} />
                ) : stage.failed ? (
                  <AlertCircle size={11} />
                ) : (
                  stage.index + 1
                )}
              </span>
              <span
                className={`workflow-stage-row-label${stage.running ? " workflow-stage-label is-flowing" : ""}`}
              >
                {stage.label}
                {flow?.timeline_plan && (
                  <span className="workflow-stage-details">
                    {stage.detail && <small>{stage.detail}</small>}
                    {stageDetails(stage, flow, liveRuns).map((text) => <small key={text}>{text}</small>)}
                    {stage.failed && typeof stage.error === "string" && <small>{stage.error}</small>}
                    {stage.source_run_ids?.map((id, i) => (
                      <a key={id} className="text-link" href={`/api/sessions/${encodeURIComponent(flow.session_id)}/evidence?${new URLSearchParams({kind: "run", id})}`}
                        onClick={onSourceRun && ((event) => { if (onSourceRun(id) !== false) event.preventDefault(); })}>
                        查看原运行{stage.source_run_ids!.length > 1 ? ` ${i + 1}` : ""}
                      </a>
                    ))}
                  </span>
                )}
              </span>
              <span className="workflow-stage-row-status">
                {mixedReuse && stage.mode === "execute" && "本次执行 · "}
                {stage.state === "pending" && stage.mode === "reuse" ? "待复用" : stage.statusLabel}
              </span>
            </li>
          ))}
        </ol>
      </Disclosure>
    </div>
  );
}

const parameterSources: Record<string, string> = {
  native_default: "原生默认",
  native_execution: "求解器执行",
  user_override: "用户指定",
  configured: "研究配置",
  run_control: "运行预算",
  run_seed: "固定种子",
};

const executionPhases: Record<string, string> = {
  prepare_public_input: "准备公开输入",
  native_process_and_export: "原生进程与结果导出",
  private_evaluation: "独立评价",
  diagnostics_and_panels: "诊断与绘图",
};

function ExecutionDetails({ row }: { row: Json }) {
  const resolution = row.parameter_resolution ?? {};
  const parameters = Object.entries(resolution.effective ?? {});
  const nativeParameters = !!resolution.effective_source;
  const timings = Object.entries(row.phase_timings_seconds ?? {});
  const stopping = row.numerical_stopping ?? {};
  if (!parameters.length && !timings.length && !Object.keys(stopping).length)
    return null;
  return (
    <details className="experiment-disclosure">
      <summary>执行参数与阶段耗时</summary>
      {stopping.source && <p>停止依据 {stopping.source}</p>}
      {stopping.actual_iterations != null && (
        <p>
          迭代次数 {stopping.actual_iterations} /{" "}
          {stopping.requested_iterations ?? "—"}
        </p>
      )}
      {nativeParameters && <p>参数来源：{resolution.effective_source}</p>}
      {!!parameters.length && (
        <table>
          <thead>
            <tr>
              <th>参数</th>
              <th>请求值</th>
              <th>{nativeParameters ? "实际值" : "配置值"}</th>
              <th>来源</th>
            </tr>
          </thead>
          <tbody>
            {parameters.map(([key, value]) => {
              const requested = resolution.requested ?? {};
              const source = resolution.origin_by_field?.[key];
              return (
                <tr key={key}>
                  <td>{key}</td>
                  <td>
                    {Object.hasOwn(requested, key)
                      ? JSON.stringify(requested[key])
                      : "默认"}
                  </td>
                  <td>{JSON.stringify(value)}</td>
                  <td>{parameterSources[source] ?? source ?? "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {!!timings.length && (
        <dl className="experiment-metrics">
          {timings.map(([key, value]) => (
            <div key={key}>
              <dt>{executionPhases[key] ?? key}</dt>
              <dd>{Number(value).toFixed(3)} s</dd>
            </div>
          ))}
        </dl>
      )}
    </details>
  );
}

/** Retained export for standalone diagnostic unit tests; RunCard narrow rail uses the flat dashboard + ResearchEvidence modal. */
export function ResultRow({
  row,
  flow,
  onResult,
}: {
  row: Json;
  flow: Json;
  onResult: (studyId: string) => void;
}) {
  const index = flow.run_ids?.indexOf(row.run_id) ?? -1;
  const studyId =
    row.study_id ?? (index >= 0 ? flow.study_ids?.[index] : undefined);
  const [descriptor, setDescriptor] = useState<Json | null>(null);
  const [imageFailed, setImageFailed] = useState(false);
  const [descriptorError, setDescriptorError] = useState("");
  const evaluationQuery = row.evaluation_ref?.id
    ? `&evaluation_id=${encodeURIComponent(row.evaluation_ref.id)}`
    : "";
  const hasImage = !!row.artifacts?.panels_image && !!studyId;
  useEffect(() => {
    setDescriptor(null);
    setDescriptorError("");
    setImageFailed(false);
    if (!hasImage) return;
    const controller = new AbortController();
    void api(
      `/studies/${encodeURIComponent(studyId)}/diagnostic-descriptor?run_id=${encodeURIComponent(row.run_id)}${evaluationQuery}`,
      "GET",
      undefined,
      controller.signal,
    )
      .then((data) => {
        if (!controller.signal.aborted) setDescriptor(data);
      })
      .catch((error) => {
        if (!controller.signal.aborted) setDescriptorError(String(error));
      });
    return () => controller.abort();
  }, [row.run_id, evaluationQuery, hasImage, studyId]);
  const valid = row.evaluation_status === "valid";
  const metricEntries = Object.entries(resultMetrics(row)).filter(([key]) =>
    resultMetricKeys(flow.plan?.metric ?? row.protocol?.metric).includes(key),
  );
  const observation =
    descriptor?.observation_diagnostics ?? row.observation_diagnostics;
  return (
    <section
      className="experiment-result-row"
      aria-label={`结果 ${runLabel(row, flow.plan?.library_id)}`}
    >
      <div className="experiment-result-heading">
        <div>
          <h4>{runLabel(row, flow.plan?.library_id)}</h4>
        </div>
        <span
          className={`experiment-badge ${valid ? "is-success" : "is-warning"}`}
        >
          {valid
            ? "独立评价有效"
            : row.evaluation_status === "not_evaluated"
              ? "尚未评价"
              : row.evaluation_status === "unavailable"
                ? "参考指标不可用"
                : "评价未通过"}
        </span>
      </div>
      {row.native_execution_status && (
        <p className="experiment-muted">
          {({
            success: "执行成功",
            failed: "执行失败",
            cancelled: "执行已取消",
          } as Json)[row.native_execution_status] ??
            row.native_execution_status}
          {" · "}
          {row.numerical_stopping?.converged === true
            ? "求解器报告收敛"
            : row.numerical_stopping?.converged === false
              ? "求解器未标记收敛"
              : "收敛状态未报告"}
          {" · "}
          {stopLabels[row.stop_reason] ?? row.stop_reason ?? "停止条件未报告"}
        </p>
      )}
      <p className="experiment-muted">
        主评价：
        {regionLabels[row.protocol?.region] ?? row.protocol?.region ?? "未报告"}
        {row.evaluation_reason
          ? ` · ${row.evaluation_reason === "ground_truth_unavailable" ? "未提供参考数组" : row.evaluation_reason}`
          : ""}
      </p>
      {!!metricEntries.length && (
        <dl className="experiment-metrics">
          {metricEntries.map(([metric, raw]) => (
            <div key={metric}>
              <dt>{metricLabel(metric)}</dt>
              <dd title={String(raw)}>
                {formatNumber(raw, metric)}
                <small>{metricUnit(metric, row.protocol)}</small>
              </dd>
            </div>
          ))}
          <div>
            <dt>运行耗时</dt>
            <dd>
              {row.elapsed_seconds == null
                ? "—"
                : duration(row.elapsed_seconds)}
            </dd>
          </div>
        </dl>
      )}
      <ExecutionDetails row={row} />
      {!!Object.keys(row.native_output_artifacts ?? {}).length && (
        <details className="experiment-disclosure">
          <summary>输出数组与尺度</summary>
          {Object.entries(row.native_output_artifacts).map(([name, raw]) => {
            const output = raw as Json;
            return (
              <div key={name}>
                <strong>
                  {({
                    reconstruction: "重建数组",
                    psf: "估计 PSF",
                    sensitivity_maps: "灵敏度图",
                    eigenvalues: "校准特征值",
                    kspace: "k-space",
                  } as Json)[name] ?? name}
                </strong>
                <dl className="experiment-facts">
                  <div>
                    <dt>形状与类型</dt>
                    <dd>
                      {output.shape?.join(" × ") ?? "未报告"} ·{" "}
                      {output.dtype ?? "未报告"}
                    </dd>
                  </div>
                  <div>
                    <dt>轴与表示</dt>
                    <dd>
                      {output.axes?.join(", ") ?? "未报告"} ·{" "}
                      {output.representation ?? "未报告"}
                    </dd>
                  </div>
                  <div>
                    <dt>单位与尺度</dt>
                    <dd>
                      {output.units ?? "未声明"} · {output.scale ?? "未声明"}
                    </dd>
                  </div>
                </dl>
              </div>
            );
          })}
          <p className="experiment-muted">
            保留原始数组；预览不会改变复数、轴次序或数值尺度。
          </p>
        </details>
      )}
      {!!Object.keys(row.regional_metrics ?? {}).length && (
        <details className="experiment-disclosure">
          <summary>前景、全图与背景对照</summary>
          {Object.entries(row.regional_metrics).map(([region, raw]) => {
            const values = raw as Json;
            return (
              <div key={region}>
                <strong>{regionLabels[region] ?? region}</strong>
                <dl className="experiment-metrics">
                  {Object.entries({
                    ...values.metrics,
                    ...values.metric_special_values,
                  }).map(([metric, value]) => (
                    <div key={metric}>
                      <dt>{metricLabel(metric)}</dt>
                      <dd title={String(value)}>
                        {formatNumber(value, metric)}
                        <small>{metricUnit(metric, row.protocol)}</small>
                      </dd>
                    </div>
                  ))}
                </dl>
                {values.status === "unavailable" && (
                  <p className="experiment-muted">
                    {values.reason === "ground_truth_unavailable"
                      ? "无参考真值"
                      : "评价区域不可用"}
                  </p>
                )}
                {values.metric_status?.["image.ssim"] ===
                  "unavailable_no_complete_window" && (
                  <p className="experiment-muted">
                    SSIM 不可用：区域内没有完整局部窗口。
                  </p>
                )}
              </div>
            );
          })}
          <p className="experiment-muted">
            {flow.plan?.library_id === "usct"
              ? "前景评价：排除边界连通水域。"
              : "评价区域：全图。"}
          </p>
        </details>
      )}
      {observation?.status === "available" && (
        <details className="experiment-disclosure">
          <summary>观测拟合与残差</summary>
          <p className="experiment-muted">
            {observation.independently_verified
              ? "由公开观测和已保存重建重新计算"
              : `来源：${observation.source ?? "求解器报告"}`}{" "}
            · {observation.domain ?? "观测域未报告"}
          </p>
          {Object.entries(observation.statistics ?? {}).map(([name, raw]) => {
            const units =
              observation.units === "solver_defined"
                ? "单位由求解器定义"
                : observation.units;
            if (raw === null || typeof raw !== "object" || Array.isArray(raw))
              return (
                <dl className="experiment-facts" key={name}>
                  <div>
                    <dt>{name}</dt>
                    <dd title={String(raw)}>
                      {formatNumber(raw)} {units}
                    </dd>
                  </div>
                </dl>
              );
            const values = raw as Json;
            return (
              <dl className="experiment-facts" key={name}>
                <div>
                  <dt>数据分区</dt>
                  <dd>
                    {name}
                    {values.num_samples == null
                      ? ""
                      : ` · ${values.num_samples} 个有效观测`}
                  </dd>
                </div>
                {["residual_norm", "relative_residual", "rmse"].map((key) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd title={String(values[key])}>
                      {formatNumber(values[key])}{" "}
                      {key === "relative_residual" ? "无量纲" : units}
                    </dd>
                  </div>
                ))}
              </dl>
            );
          })}
        </details>
      )}
      {hasImage && !imageFailed ? (
        <figure className="experiment-result-image">
          <ImagePreview
            src={`/api/studies/${encodeURIComponent(studyId)}/panel-image?run_id=${encodeURIComponent(row.run_id)}${evaluationQuery}`}
            title={`${algorithmLabel(flow.plan?.library_id, row.algorithm, row.variant)} · 重建与诊断`}
            onError={() => setImageFailed(true)}
          />
          <figcaption>
            {flow.plan?.library_id === "eit" ? "电导率重建与电压诊断" : "重建与诊断"}
            {descriptorError ? " · 描述信息暂不可读" : ""}
            {row.evaluation_ref ? " · 本次评价视图" : ""}
            {descriptor?.display && (
              <span> · {diagnosticDisplayLabel(descriptor.display)}</span>
            )}
          </figcaption>
        </figure>
      ) : (
        <p className="experiment-muted">
          {imageFailed
            ? "图像暂时无法读取。数值与运行记录仍保留。"
            : "此运行没有发布可预览图像。"}
        </p>
      )}
      {row.error && (
        <p className="experiment-error">
          {typeof row.error === "string"
            ? row.error
            : JSON.stringify(row.error)}
        </p>
      )}
      <details className="experiment-disclosure">
        <summary>评价与来源</summary>
        <dl className="experiment-facts">
          <div>
            <dt>停止条件</dt>
            <dd>{stopLabels[row.stop_reason] ?? row.stop_reason ?? "未报告"}</dd>
          </div>
          <div>
            <dt>数据与随机种子</dt>
            <dd>
              {row.case_identity} · {row.seed}
            </dd>
          </div>
          <div>
            <dt>记录关联</dt>
            <dd>
              <RecordId label="运行 ID" value={row.run_id} />
              <RecordId label="评价 ID" value={row.evaluation_ref?.id} />
            </dd>
          </div>
          <div>
            <dt>数据来源</dt>
            <dd>
              {["synthetic", "property_map"].includes(flow.plan?.dataset?.kind)
                ? "合成数据"
                : "已登记数据"}
            </dd>
          </div>
          <div>
            <dt>比较协议</dt>
            <dd>
              {({
                matched_model_validation: "模型匹配验证",
                same_acquisition: "相同采集条件",
                resource_tradeoff: "质量与资源取舍",
              } as Json)[flow.plan?.comparison] ?? flow.plan?.comparison}
            </dd>
          </div>
          <div>
            <dt>评价定义</dt>
            <dd>
              {row.protocol?.definition ?? "未报告"} ·{" "}
              {row.protocol?.partition ?? "未知分区"}
            </dd>
          </div>
          <div>
            <dt>批准配置</dt>
            <dd>{workflowLabel(flow)}</dd>
          </div>
        </dl>
        {descriptor && (
          <details>
            <summary>诊断记录</summary>
            <pre>{JSON.stringify(descriptor, null, 2)}</pre>
          </details>
        )}
      </details>
      {studyId && (
        <button className="text-link" onClick={() => onResult(studyId)}>
          {row.evaluation_ref ? "打开原重建工作台" : "打开完整数值与图像工作台"}{" "}
          <ChevronRight size={14} />
        </button>
      )}
    </section>
  );
}

function pickDefaultRunId(results: Json[], primaryMetric?: string): string {
  if (!results.length) return "";
  const validRows = results.filter((row) => row.evaluation_status === "valid");
  if (validRows.length === 1) return validRows[0].run_id ?? "";
  if (validRows.length > 1) {
    const metricKey =
      primaryMetric &&
      resultMetricKeys(primaryMetric).includes(primaryMetric)
        ? primaryMetric
        : "image.rmse";
    const minimize = metricKey.endsWith("rmse");
    let bestRow: Json | null = null;
    let bestValue = minimize ? Infinity : -Infinity;
    for (const row of validRows) {
      const value = resultMetrics(row)[metricKey];
      if (typeof value !== "number" || !Number.isFinite(value)) continue;
      if ((minimize && value < bestValue) || (!minimize && value > bestValue)) {
        bestValue = value;
        bestRow = row;
      }
    }
    return (bestRow ?? validRows[0]).run_id ?? "";
  }
  return results[0].run_id ?? "";
}

function evaluationBadgeMeta(status?: string): {
  label: string;
  tone: "success" | "warning" | "muted";
} {
  if (status === "valid") return { label: "有效评价", tone: "success" };
  if (status === "not_evaluated") return { label: "待评价", tone: "muted" };
  if (status === "unavailable") return { label: "参考不可用", tone: "warning" };
  return { label: "评价未通过", tone: "warning" };
}

function cleanPlainSummary(raw: unknown, maxLen = 128): string {
  if (typeof raw !== "string") return "";
  const text = raw
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[`*_#>]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!text) return "";
  if (text.length <= maxLen) return text;
  return `${text.slice(0, maxLen).trimEnd()}…`;
}

function summarizeRecommendation(item: Json): string {
  const hypothesis = cleanPlainSummary(item.hypothesis, 132);
  if (hypothesis) return hypothesis;
  const rationale = cleanPlainSummary(item.rationale, 132);
  if (rationale) return rationale;
  if (Array.isArray(item.expected_observations) && item.expected_observations.length) {
    const obs = cleanPlainSummary(item.expected_observations.slice(0, 2).join("；"), 132);
    if (obs) return obs;
  }
  return "基于本轮实验结果生成了下一版参数调整方案，可在对话中核对并启动。";
}

export default function RunCard({
  flow,
  controller,
  onResult,
  onDraft,
  onEditConfig,
  onSourceRun,
}: {
  flow: Json;
  controller: WorkflowController;
  onResult: (studyId: string) => void;
  onDraft: (draft: Json) => void;
  onEditConfig?: () => void;
  onSourceRun?: (runId: string) => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const [outputTab, setOutputTab] = useState<"preview" | "curve">("preview");
  const [imageFailed, setImageFailed] = useState(false);
  const lock = useRef(false);
  const stopButtonRef = useRef<HTMLButtonElement>(null);
  const stopCancelRef = useRef<HTMLButtonElement>(null);
  const [recommendations, setRecommendations] = useState<Json[]>([]);

  const terminal = TERMINAL_WORKFLOW_STATES.has(flow.status);
  const results: Json[] = flow.report?.results ?? [];
  const done = ["completed", "completed_with_failures"].includes(flow.status);
  const numericsData = controller.numerics[flow.id];
  const numericsRuns: Json[] = numericsData?.runs ?? [];

  const defaultRunId = useMemo(
    () => pickDefaultRunId(results, flow.plan?.metric),
    [results, flow.plan?.metric],
  );
  const [selectedRunId, setSelectedRunId] = useState<string>(defaultRunId);

  useEffect(() => {
    setOutputTab("preview");
  }, [flow.id]);

  useEffect(() => {
    if (!results.length) {
      setSelectedRunId("");
      return;
    }
    setSelectedRunId((current) =>
      current && results.some((row) => row.run_id === current)
        ? current
        : defaultRunId,
    );
  }, [results, defaultRunId]);

  const selectedRow = useMemo(
    () => results.find((row) => row.run_id === selectedRunId) ?? results[0],
    [results, selectedRunId],
  );

  const studyIdForRow = (row?: Json): string | undefined => {
    if (!row) return flow.study_ids?.[0];
    if (row.study_id) return row.study_id;
    const index = flow.run_ids?.indexOf(row.run_id) ?? -1;
    if (index >= 0 && flow.study_ids?.[index]) return flow.study_ids[index];
    return flow.study_ids?.[0];
  };

  const selectedStudyId = studyIdForRow(selectedRow);
  const primaryStudyId = selectedStudyId ?? flow.study_ids?.[0];

  useEffect(() => {
    setImageFailed(false);
  }, [selectedRow?.run_id, selectedStudyId]);

  useEffect(() => {
    if (terminal || flow.status === "cancelling") {
      setConfirmStop(false);
    }
  }, [flow.id, flow.status, terminal]);

  useEffect(() => {
    if (!confirmStop) return;
    const raf = requestAnimationFrame(() => stopCancelRef.current?.focus());
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setConfirmStop(false);
        requestAnimationFrame(() => stopButtonRef.current?.focus());
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [confirmStop]);

  useEffect(() => {
    setRecommendations([]);
    if (!done) return;
    const abort = new AbortController();
    void api(
      `/workflows/${encodeURIComponent(flow.id)}/recommendations`,
      "GET",
      undefined,
      abort.signal,
    )
      .then((value) => {
        if (!abort.signal.aborted) setRecommendations(value);
      })
      .catch((err) => {
        if (!abort.signal.aborted)
          setError(`后续建议暂不可读：${String(err)}`);
      });
    return () => abort.abort();
  }, [flow.id, done]);

  const action = async (fn: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (err) {
      setError(String(err));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };

  const control = (name: string) =>
    action(async () => {
      const updated = await api(
        `/workflows/${encodeURIComponent(flow.id)}/${name}`,
        "POST",
        {},
      );
      controller.upsertFlow(updated);
    });

  const validCount = flow.report?.reference_metrics_count ?? 0;
  const totalCount = flow.report?.total_count ?? results.length;
  const reuseStages: string[] = flow.timeline_plan ? [] : flow.plan?.reuse?.stages ?? [];
  const proposedRecommendations = recommendations.filter(
    (item) => item.status === "proposed",
  );

  const evaluationQuery = selectedRow?.evaluation_ref?.id
    ? `&evaluation_id=${encodeURIComponent(selectedRow.evaluation_ref.id)}`
    : "";
  const hasPreviewImage = Boolean(
    selectedRow?.artifacts?.panels_image && selectedStudyId,
  );
  const previewSrc = hasPreviewImage
    ? `/api/studies/${encodeURIComponent(selectedStudyId!)}/panel-image?run_id=${encodeURIComponent(selectedRow.run_id)}${evaluationQuery}`
    : "";
  const selectedEvalMeta = evaluationBadgeMeta(selectedRow?.evaluation_status);
  const selectedStopText = selectedRow?.stop_reason
    ? (stopLabels[selectedRow.stop_reason] ?? selectedRow.stop_reason)
    : "";

  const handleOutputTabKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = [
      ...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]'),
    ];
    const index = tabs.indexOf(document.activeElement as HTMLButtonElement);
    if (index < 0) return;
    event.preventDefault();
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? tabs.length - 1
          : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) %
            tabs.length;
    tabs[next]?.focus();
    tabs[next]?.click();
  };

  return (
    <section
      className={`experiment-run ${terminal ? "is-terminal" : "is-active"}`}
      data-workflow-id={flow.id}
    >
      <div className="workflow-header-card">
        <WorkflowTimeline
          flow={flow}
          motion={!terminal}
          liveRuns={numericsRuns}
          onSourceRun={(id) => {
            const source = [flow, ...controller.flows].find((entry) => entry.run_ids?.includes(id) && entry.study_ids?.length);
            const studyId = source?.study_ids[source.run_ids.indexOf(id)];
            if (studyId) onResult(studyId);
            else if (onSourceRun) onSourceRun(id);
            else return false;
          }}
          statusId={`workflow-status-${flow.id}`}
          summaryExtra={
            terminal && results.length
              ? `${validCount}/${totalCount} 有效`
              : undefined
          }
        />

        {!!reuseStages.length && (
          <p className="workflow-reuse-note">
            已复用{" "}
            {reuseStages
              .map((stage) => reuseStageLabels[stage] ?? stage)
              .join("、")}
          </p>
        )}

        {controller.stale && (
          <p className="experiment-warning" role="status">
            连接中断，显示最近记录。
            <button
              type="button"
              className="text-link"
              onClick={() => void controller.refresh()}
            >
              刷新
            </button>
          </p>
        )}

        {!terminal ? (
          <div className="workflow-run-controls">
            <div className="workflow-run-controls-row">
              <div className="workflow-run-controls-left">
                {flow.status !== "cancelling" && (
                  <button
                    type="button"
                    className="workflow-action-btn"
                    disabled={busy}
                    onClick={() =>
                      void control(flow.paused ? "resume" : "pause")
                    }
                  >
                    {flow.paused ? (
                      <Play size={12} aria-hidden="true" />
                    ) : (
                      <Pause size={12} aria-hidden="true" />
                    )}
                    {flow.paused ? "继续调度" : "暂停调度"}
                  </button>
                )}
                {onEditConfig && (
                  <button
                    type="button"
                    className="text-link workflow-return-link"
                    onClick={onEditConfig}
                  >
                    返回对话配置
                    <ChevronRight size={13} aria-hidden="true" />
                  </button>
                )}
              </div>
              <button
                ref={stopButtonRef}
                type="button"
                className={`workflow-stop-button${confirmStop ? " is-confirming" : ""}`}
                aria-expanded={confirmStop}
                disabled={busy || flow.status === "cancelling"}
                onClick={() => setConfirmStop((open) => !open)}
              >
                <Square size={11} aria-hidden="true" />
                {flow.status === "cancelling" ? "等待停止回执…" : "停止实验"}
              </button>
            </div>
            {confirmStop && flow.status !== "cancelling" && (
              <div
                className="workflow-stop-confirm"
                role="region"
                aria-label="确认停止实验"
                aria-live="polite"
              >
                <div className="workflow-stop-confirm-copy">
                  <AlertTriangle size={14} aria-hidden="true" />
                  <span>
                    确认停止实验？已完成结果会保留，正在执行的计算将请求取消
                  </span>
                </div>
                <div className="workflow-stop-confirm-actions">
                  <button
                    ref={stopCancelRef}
                    type="button"
                    className="workflow-stop-cancel"
                    disabled={busy}
                    onClick={() => {
                      setConfirmStop(false);
                      requestAnimationFrame(() =>
                        stopButtonRef.current?.focus(),
                      );
                    }}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    className="danger-button solid workflow-stop-confirm-btn"
                    disabled={busy}
                    onClick={() => {
                      setConfirmStop(false);
                      void control("cancel");
                    }}
                  >
                    {busy ? "正在请求停止…" : "确认停止"}
                  </button>
                </div>
              </div>
            )}
            {flow.paused && numericsRuns.length === 0 && (
              <p className="workflow-reuse-note">
                调度已暂停（不会派发后续任务）；已提交的计算可能仍在运行。
              </p>
            )}
          </div>
        ) : (
          <div className="workflow-terminal-actions">
            {primaryStudyId && (
              <button
                type="button"
                className="workflow-workbench-cta"
                onClick={() => onResult(primaryStudyId)}
              >
                <ExternalLink size={13} aria-hidden="true" />
                <span>打开完整工作台</span>
              </button>
            )}
            {flow.report?.markdown && (
              <a
                className="workflow-action-btn workflow-export-link"
                href={`/api/workflows/${encodeURIComponent(flow.id)}/report`}
                download
              >
                <FileCheck size={13} aria-hidden="true" />
                <span>导出报告</span>
              </a>
            )}
            {flow.status === "failed" && (
              <button
                type="button"
                className="workflow-action-btn"
                disabled={busy}
                onClick={() => void control("resume")}
              >
                <Play size={12} aria-hidden="true" />
                <span>重试失败阶段</span>
              </button>
            )}
            {onEditConfig && (
              <button
                type="button"
                className="text-link workflow-return-link"
                onClick={onEditConfig}
              >
                返回对话配置
                <ChevronRight size={13} aria-hidden="true" />
              </button>
            )}
          </div>
        )}
      </div>

      {flow.error && (
        <div className="workflow-error-box" role="alert">
          <div className="workflow-error-box-head">
            <AlertCircle size={14} aria-hidden="true" />
            <strong>本轮执行遇到问题</strong>
          </div>
          <p>
            {typeof flow.error === "string"
              ? flow.error
              : JSON.stringify(flow.error)}
          </p>
        </div>
      )}

      {!terminal && (
        <NumericalProgress
          data={numericsData}
          library={flow.plan?.library_id}
          paused={Boolean(flow?.paused)}
          flowTerminal={terminal}
        />
      )}

      {terminal && !!results.length && (
        <>
          <div className="workflow-metrics-card">
            <ScientificResultTable
              rows={results}
              library={flow.plan?.library_id}
              compact
              selectedRunId={selectedRunId}
              onSelect={(row) => setSelectedRunId(row.run_id)}
            />
          </div>

          <section
            className="workflow-output-card"
            aria-label="重建预览与收敛曲线"
          >
            <div
              className="workflow-segmented"
              role="tablist"
              aria-label="结果视图"
              onKeyDown={handleOutputTabKeyDown}
            >
              <button
                type="button"
                role="tab"
                id={`output-tab-preview-${flow.id}`}
                aria-controls={`output-panel-preview-${flow.id}`}
                aria-selected={outputTab === "preview"}
                tabIndex={outputTab === "preview" ? 0 : -1}
                className={`workflow-segmented-tab${outputTab === "preview" ? " is-active" : ""}`}
                onClick={() => setOutputTab("preview")}
              >
                <Image size={13} aria-hidden="true" />
                <span>重建预览图</span>
              </button>
              <button
                type="button"
                role="tab"
                id={`output-tab-curve-${flow.id}`}
                aria-controls={`output-panel-curve-${flow.id}`}
                aria-selected={outputTab === "curve"}
                tabIndex={outputTab === "curve" ? 0 : -1}
                className={`workflow-segmented-tab${outputTab === "curve" ? " is-active" : ""}`}
                onClick={() => setOutputTab("curve")}
              >
                <TrendingDown size={13} aria-hidden="true" />
                <span>收敛曲线</span>
              </button>
            </div>

            {results.length > 1 && (
              <div
                className="workflow-method-pills"
                role="group"
                aria-label="切换查看方法"
              >
                {results.map((row) => {
                  const active = row.run_id === selectedRow?.run_id;
                  return (
                    <button
                      key={row.run_id}
                      type="button"
                      className={`workflow-method-pill${active ? " is-active" : ""}`}
                      aria-pressed={active}
                      title={row.run_id}
                      onClick={() => setSelectedRunId(row.run_id)}
                    >
                      {runLabel(row, flow.plan?.library_id)}
                    </button>
                  );
                })}
              </div>
            )}

            {outputTab === "preview" && selectedRow ? (
              <div
                className="workflow-output-body"
                role="tabpanel"
                id={`output-panel-preview-${flow.id}`}
                aria-labelledby={`output-tab-preview-${flow.id}`}
                data-run-id={selectedRow.run_id}
              >
                {hasPreviewImage && !imageFailed ? (
                  <div className="workflow-preview-frame">
                    <ImagePreview
                      src={previewSrc}
                      title={`${runLabel(selectedRow, flow.plan?.library_id)} · 重建预览`}
                      onError={() => setImageFailed(true)}
                    />
                  </div>
                ) : (
                  <div className="workflow-preview-empty">
                    <ImageOff size={18} aria-hidden="true" />
                    <span>
                      {imageFailed
                        ? "图像暂时无法读取，数值与运行记录仍保留。"
                        : "当前运行尚未发布可预览图像。"}
                    </span>
                  </div>
                )}

                <div className="workflow-preview-footer">
                  <div className="workflow-preview-meta">
                    <strong
                      className="workflow-preview-method"
                      title={runLabel(selectedRow, flow.plan?.library_id)}
                    >
                      {runLabel(selectedRow, flow.plan?.library_id)}
                    </strong>
                    <span
                      className={`workflow-eval-badge is-${selectedEvalMeta.tone}`}
                    >
                      {selectedEvalMeta.label}
                    </span>
                    {selectedStopText && (
                      <span
                        className="workflow-preview-stop"
                        title={selectedStopText}
                      >
                        {selectedStopText}
                      </span>
                    )}
                  </div>
                  {selectedStudyId && (
                    <button
                      type="button"
                      className="text-link workflow-preview-detail-link"
                      onClick={() => onResult(selectedStudyId)}
                    >
                      在工作台查看详情
                      <ChevronRight size={13} aria-hidden="true" />
                    </button>
                  )}
                </div>

                {selectedRow.error && (
                  <p className="experiment-error">
                    {typeof selectedRow.error === "string"
                      ? selectedRow.error
                      : JSON.stringify(selectedRow.error)}
                  </p>
                )}
              </div>
            ) : (
              <div
                className="workflow-output-body"
                role="tabpanel"
                id={`output-panel-curve-${flow.id}`}
                aria-labelledby={`output-tab-curve-${flow.id}`}
              >
                <NumericalProgress
                  data={numericsData}
                  library={flow.plan?.library_id}
                  selectedRunId={selectedRow?.run_id}
                  onSelectRunId={setSelectedRunId}
                  embedded
                  hideRunPicker={results.length > 1}
                  paused={Boolean(flow?.paused)}
                  flowTerminal={terminal}
                />
              </div>
            )}
          </section>
        </>
      )}

      {terminal && !results.length && numericsRuns.length > 0 && (
        <NumericalProgress
          data={numericsData}
          library={flow.plan?.library_id}
          paused={Boolean(flow?.paused)}
          flowTerminal={terminal}
        />
      )}

      {proposedRecommendations.map((item) => (
        <section className="workflow-recommendation-card" key={item.id}>
          <div className="workflow-recommendation-head">
            <GitBranch size={13} aria-hidden="true" />
            <h4>下一版实验建议</h4>
          </div>
          <p className="workflow-recommendation-summary">
            {summarizeRecommendation(item)}
          </p>
          <div className="workflow-recommendation-actions">
            <button
              type="button"
              className="text-link muted-link workflow-recommendation-dismiss"
              disabled={busy}
              onClick={() =>
                void action(async () => {
                  await api(
                    `/recommendations/${encodeURIComponent(item.id)}/archive`,
                    "POST",
                    {},
                  );
                  setRecommendations((old) =>
                    old.filter((value) => value.id !== item.id),
                  );
                })
              }
            >
              <X size={13} aria-hidden="true" />
              暂不采纳
            </button>
            <button
              type="button"
              className="workflow-recommendation-accept"
              disabled={busy}
              onClick={() =>
                void action(async () => {
                  const draft = await api(
                    `/recommendations/${encodeURIComponent(item.id)}/accept`,
                    "POST",
                    {},
                  );
                  controller.upsertDraft(draft);
                  onDraft(draft);
                  setRecommendations((old) =>
                    old.filter((value) => value.id !== item.id),
                  );
                })
              }
            >
              <SlidersHorizontal size={13} aria-hidden="true" />
              <span>在对话中配置下一版</span>
              <ChevronRight size={13} aria-hidden="true" />
            </button>
          </div>
        </section>
      ))}

      {error && (
        <p className="experiment-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
