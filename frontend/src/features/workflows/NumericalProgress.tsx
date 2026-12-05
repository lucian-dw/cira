import { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Check, Clock, Pause, Square } from "lucide-react";
import type { Json } from "../../lib/api";
import { formatAlgorithmTag } from "../../lib/algorithmNames";
import { exactNumber, formatNumber } from "../../lib/numberDisplay";
import { runLabel } from "../../lib/recordNames";
import Select from "../../components/ui/Select";

const metrics: Record<string, { label: string; unit: string }> = {
  objective: { label: "目标函数", unit: "按求解器定义" },
  residual_norm: { label: "训练观测残差范数", unit: "按观测定义，可能含权重" },
  relative_residual: { label: "训练观测相对残差", unit: "无量纲" },
  validation_relative_residual: { label: "留出观测相对残差", unit: "无量纲" },
};

const PRIMARY_METRIC_ORDER = [
  { key: "relative_residual", label: "相对残差" },
  { key: "residual_norm", label: "残差范数" },
  { key: "objective", label: "目标函数" },
  { key: "validation_relative_residual", label: "留出残差" },
] as const;

const CLOSED_FORM_ALGORITHMS = new Set([
  "fbp",
  "fdk",
  "zero_filled",
  "wiener_hunt",
]);

const SUB_PHASES = [
  { id: "prepare_public_input", label: "准备输入" },
  { id: "numerical_solver", label: "反演计算" },
  { id: "private_evaluation", label: "独立评价" },
  { id: "diagnostics_and_panels", label: "诊断出图" },
] as const;

const PHASE_LABELS: Record<string, string> = {
  queued: "排队等待",
  prepare_public_input: "准备输入",
  numerical_solver: "反演计算",
  private_evaluation: "独立评价",
  diagnostics_and_panels: "诊断出图",
  finished: "已完成",
  unknown: "状态待确认",
};

const ITERATION_UNIT_LABELS: Record<string, string> = {
  closed_form_reconstruction: "单步解析",
  iteration: "迭代",
  iterations: "迭代",
  outer_iteration: "外层迭代",
  outer_iterations: "外层迭代",
  accepted_update: "已接受更新",
  accepted_updates: "已接受更新",
  step: "迭代步",
  steps: "迭代步",
  frequency_stage: "频段",
  subset: "子集迭代",
  subsets: "子集迭代",
  "native accepted iterates": "已接受更新",
};

export type NormalizedRunState =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "unknown"
  | "cancelled";

export function isClosedFormRun(run?: Json): boolean {
  if (!run) return false;
  if (run.is_closed_form === true) return true;
  if (run.reason_code === "closed_form") return true;
  if (run.iteration_unit === "closed_form_reconstruction") return true;
  const algId = String(run.algorithm_id ?? run.algorithm ?? "")
    .trim()
    .toLowerCase();
  return CLOSED_FORM_ALGORITHMS.has(algId);
}

export function normalizeRunState(
  run?: Json,
  flowTerminal = false,
): NormalizedRunState {
  if (!run) return "unknown";
  const status = String(run.status ?? "")
    .trim()
    .toLowerCase();
  const phase = String(run.phase ?? "")
    .trim()
    .toLowerCase();
  if (["failed", "error", "timed_out", "interrupted"].includes(status)) {
    return "failed";
  }
  if (status === "cancelled") {
    return "cancelled";
  }
  if (["succeeded", "completed"].includes(status)) {
    return "completed";
  }
  if (
    [
      "queued",
      "pending",
      "submitting",
      "resource_wait",
      "prepared",
      "waiting_approval",
    ].includes(status) ||
    phase === "queued" ||
    run.reason_code === "queued"
  ) {
    return "queued";
  }
  if (status === "unknown") return "unknown";
  if (phase === "finished") {
    return "completed";
  }
  if (run.alive === true) {
    return "running";
  }
  if (run.alive === false) return "unknown";
  if (
    [
      "running",
      "dispatched",
      "cancelling",
      "stopping",
      "inflight_after_cancel",
    ].includes(status)
  ) {
    return "running";
  }
  return flowTerminal ? "unknown" : "running";
}

export function currentIterationOf(run?: Json): number | null {
  if (!run) return null;
  if (
    typeof run.current_iteration === "number" &&
    Number.isFinite(run.current_iteration) &&
    run.current_iteration >= 0
  ) {
    return Math.round(run.current_iteration);
  }
  if (Array.isArray(run.records) && run.records.length > 0) {
    for (let i = run.records.length - 1; i >= 0; i--) {
      const iter = run.records[i]?.iteration;
      if (typeof iter === "number" && Number.isFinite(iter)) {
        return Math.round(iter);
      }
    }
  }
  return null;
}

export function maxIterationsOf(run?: Json): number | null {
  if (!run) return null;
  if (
    typeof run.max_iterations === "number" &&
    Number.isFinite(run.max_iterations) &&
    run.max_iterations > 0
  ) {
    return Math.round(run.max_iterations);
  }
  return null;
}

export function formatLiveElapsed(seconds?: number | null): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
    return "";
  }
  const total = Math.floor(seconds);
  if (total < 60) return `${total}s`;
  if (total < 3600) {
    const mins = Math.floor(total / 60);
    const secs = total % 60;
    return `${mins}m ${secs}s`;
  }
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  return `${hrs}h ${mins}m`;
}

export function computeElapsedSeconds(
  run: Json | undefined,
  runState: NormalizedRunState,
  snapshotMs: number,
  nowMs: number,
  paused: boolean,
  flowTerminal: boolean,
): number | null {
  if (!run) return null;
  const isTicking = runState === "running" && !paused && !flowTerminal;
  const deltaS = isTicking ? Math.max(0, (nowMs - snapshotMs) / 1000) : 0;

  if (typeof run.elapsed_s === "number" && Number.isFinite(run.elapsed_s)) {
    return Math.max(0, run.elapsed_s) + deltaS;
  }
  if (typeof run.started_at === "number" && Number.isFinite(run.started_at)) {
    if (
      !isTicking &&
      typeof run.updated_at === "number" &&
      Number.isFinite(run.updated_at)
    ) {
      return Math.max(0, run.updated_at - run.started_at);
    }
    const refSec = (isTicking ? nowMs : snapshotMs) / 1000;
    return Math.max(0, refSec - run.started_at);
  }
  const lastRecElapsed = Array.isArray(run.records)
    ? run.records.at(-1)?.elapsed_s
    : null;
  if (typeof lastRecElapsed === "number" && Number.isFinite(lastRecElapsed)) {
    return Math.max(0, lastRecElapsed) + deltaS;
  }
  return null;
}

function resolvePhaseLabel(run: Json, runState: NormalizedRunState): string {
  if (runState === "unknown") return "状态待确认";
  if ((runState === "failed" || runState === "cancelled") && run.phase === "finished") {
    return runState === "failed" ? "执行失败" : "已停止";
  }
  if (
    typeof run.phase_label === "string" &&
    run.phase_label.trim() &&
    /[\u4e00-\u9fff]/.test(run.phase_label)
  ) {
    return run.phase_label.trim();
  }
  const phase = String(run.phase ?? "")
    .trim()
    .toLowerCase();
  if (phase && PHASE_LABELS[phase]) {
    return PHASE_LABELS[phase];
  }
  if (runState === "queued") return "排队等待";
  if (runState === "completed") return "已完成";
  if (runState === "failed") return "执行失败";
  if (runState === "cancelled") return "已停止";
  return "反演计算";
}

function resolveSubPhaseIndex(run: Json, runState: NormalizedRunState): number {
  if (runState === "completed" || run.phase === "finished") return 5;
  if (runState === "queued" || run.phase === "queued") return 0;
  if (
    typeof run.phase_index === "number" &&
    Number.isFinite(run.phase_index) &&
    run.phase_index >= 1
  ) {
    return Math.min(4, Math.round(run.phase_index));
  }
  const phase = String(run.phase ?? "")
    .trim()
    .toLowerCase();
  const matched = SUB_PHASES.findIndex((item) => item.id === phase);
  if (matched >= 0) return matched + 1;
  return runState === "running" ? 2 : 0;
}

function localizeIterationUnit(unit?: string | null): string {
  if (!unit) return "已接受更新";
  const clean = String(unit).trim();
  if (!clean) return "已接受更新";
  const mapped = ITERATION_UNIT_LABELS[clean.toLowerCase()];
  if (mapped) return mapped;
  if (/[\u4e00-\u9fff]/.test(clean)) return clean;
  return "已接受更新";
}

export function localizeNumericalReason(
  run?: Json,
  runState: NormalizedRunState = "running",
): string {
  if (!run) return "等待反演运行记录。";
  if (runState === "unknown") return "等待执行环境确认运行状态。";
  if (runState === "failed") return "本次计算失败，可在运行记录中查看原因。";
  if (runState === "cancelled") return "实验已停止。";
  const closed = isClosedFormRun(run);
  const code = String(run.reason_code ?? "")
    .trim()
    .toLowerCase();

  if (code === "closed_form" || (closed && code !== "queued")) {
    return runState === "running"
      ? "单步解析重建方法，无多步迭代曲线；完成后自动输出图像与指标。"
      : "单步解析重建方法，无多步迭代曲线；结果与指标已生成。";
  }
  if (code === "external_kernel_running") {
    return "求解器内核计算中（暂不发布逐帧迭代），进程运行正常，完成后自动汇总轨迹与结果。";
  }
  if (code === "starting_solver" || code === "waiting_first_iterate") {
    return "正在启动求解器并计算首批迭代，请稍候…";
  }
  if (code === "queued") {
    return "排队等待中，前序算法完成后将自动启动。";
  }
  if (code === "no_live_trace") {
    return runState === "running"
      ? "求解器内核计算中（暂不发布逐帧迭代），进程运行正常，完成后自动汇总轨迹与结果。"
      : "当前求解器未发布逐步数值轨迹，阶段进度与最终结果仍正常记录。";
  }
  if (code === "trace_unreadable") {
    return "数值轨迹文件暂不可读，不影响后端计算；请稍候或查看最终结果。";
  }
  if (code === "no_iterates_recorded") {
    return "本次运行未记录到完整的逐步迭代数据。";
  }
  if (code === "live_trace" || code === "completed_trajectory") {
    return "";
  }

  const raw = typeof run.reason === "string" ? run.reason.trim() : "";
  if (raw) {
    if (/no live numerical trace/i.test(raw)) {
      return runState === "running" || run.availability === "waiting"
        ? "求解器内核计算中（暂不发布逐帧迭代），进程运行正常，完成后自动汇总轨迹与结果。"
        : "当前求解器未发布逐步数值轨迹，阶段进度与最终结果仍正常记录。";
    }
    if (/does not publish live numerical iterates/i.test(raw)) {
      return runState === "running"
        ? "求解器内核计算中（暂不发布逐帧迭代），进程运行正常，完成后自动汇总轨迹与结果。"
        : "当前求解器未发布逐步数值轨迹，阶段进度与最终结果仍正常记录。";
    }
    if (/waiting for the first complete numerical iterate/i.test(raw)) {
      return "正在启动求解器并计算首批迭代，请稍候…";
    }
    if (/no complete numerical iterate/i.test(raw)) {
      return "本次运行未记录到完整的逐步迭代数据。";
    }
    if (/numerical trace could not be read/i.test(raw)) {
      return "数值轨迹文件暂不可读，不影响后端计算；请稍候或查看最终结果。";
    }
    if (/[\u4e00-\u9fff]/.test(raw)) {
      return raw;
    }
    // Any other legacy/unknown English reason falls back cleanly to Chinese.
    if (runState === "queued") {
      return "排队等待中，前序算法完成后将自动启动。";
    }
    if (runState === "running") {
      return "求解器正在后台运行，暂未发布逐步数值回执，完成后将自动更新。";
    }
    return "当前求解器未发布逐步数值轨迹，阶段进度与最终结果仍正常记录。";
  }

  if (runState === "queued") {
    return "排队等待中，前序算法完成后将自动启动。";
  }
  if (runState === "running") {
    return "正在启动求解器并计算首批迭代，请稍候…";
  }
  return "此求解器未提供逐步数值记录。";
}

function latestPrimaryMetric(records: Json[]): {
  key: string;
  label: string;
  value: number;
} | null {
  if (!records.length) return null;
  for (const item of PRIMARY_METRIC_ORDER) {
    for (let i = records.length - 1; i >= 0; i--) {
      const val = records[i]?.[item.key];
      if (typeof val === "number" && Number.isFinite(val)) {
        return { key: item.key, label: item.label, value: val };
      }
    }
  }
  return null;
}

function shortRunName(row: Json, library: string): string {
  const algId = row.algorithm_id ?? row.algorithm;
  if (algId) {
    return formatAlgorithmTag(library, algId, row.variant);
  }
  return runLabel(row, library);
}

const VIEW_WIDTH = 352;
const VIEW_HEIGHT = 158;
const PLOT_LEFT = 62;
const PLOT_RIGHT = 342;
const PLOT_TOP = 24;
const PLOT_BOTTOM = 118;
const PLOT_MID_Y = (PLOT_TOP + PLOT_BOTTOM) / 2;
const PLOT_WIDTH = PLOT_RIGHT - PLOT_LEFT;
const PLOT_HEIGHT = PLOT_BOTTOM - PLOT_TOP;

type ScalePreference = "auto" | "linear" | "log";

function formatAxisTick(value: number): string {
  if (!Number.isFinite(value)) return "—";
  if (value === 0) return "0";
  const abs = Math.abs(value);
  if (abs < 1e-3 || abs >= 1e5) {
    const [mantissa, exponent] = value.toExponential(2).split("e");
    const cleanMantissa = mantissa.replace(/\.?0+$/, "");
    return `${cleanMantissa}e${exponent.replace(/^([+-])0+/, "$1")}`;
  }
  const parts = value.toPrecision(3).split("e");
  const cleanMantissa = parts[0].includes(".")
    ? parts[0].replace(/0+$/, "").replace(/\.$/, "")
    : parts[0];
  return parts[1]
    ? `${cleanMantissa}e${parts[1].replace(/^([+-])0+/, "$1")}`
    : cleanMantissa;
}

export default function NumericalProgress({
  data,
  library,
  selectedRunId,
  onSelectRunId,
  embedded = false,
  hideRunPicker = false,
  paused = false,
  flowTerminal = false,
}: {
  data?: Json;
  library: string;
  selectedRunId?: string;
  onSelectRunId?: (id: string) => void;
  embedded?: boolean;
  hideRunPicker?: boolean;
  paused?: boolean;
  flowTerminal?: boolean;
}) {
  const [internalRunId, setInternalRunId] = useState("");
  const [selectedMetric, setMetric] = useState("relative_residual");
  const [scalePref, setScalePref] = useState<ScalePreference>("auto");
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [snapshotMs, setSnapshotMs] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const svgRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const now = Date.now();
    setSnapshotMs(now);
    setNowMs(now);
  }, [data]);

  const activeRunId = selectedRunId ?? internalRunId;
  const handleSelectRun = (nextId: string) => {
    if (selectedRunId === undefined) {
      setInternalRunId(nextId);
    }
    onSelectRunId?.(nextId);
  };

  const runs: Json[] = data?.runs ?? [];

  const hasLiveTimerTarget = useMemo(() => {
    if (flowTerminal || paused || embedded) return false;
    return runs.some((row) => {
      if (normalizeRunState(row, flowTerminal) !== "running") return false;
      return (
        (typeof row.elapsed_s === "number" && Number.isFinite(row.elapsed_s)) ||
        (typeof row.started_at === "number" &&
          Number.isFinite(row.started_at)) ||
        (Array.isArray(row.records) &&
          Number.isFinite(row.records.at(-1)?.elapsed_s))
      );
    });
  }, [runs, flowTerminal, paused, embedded]);

  useEffect(() => {
    if (!hasLiveTimerTarget) return;
    const timer = setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => clearInterval(timer);
  }, [hasLiveTimerTarget]);

  const defaultVisibleRun = useMemo(() => {
    if (!runs.length) return undefined;
    return (
      runs.find((row) => normalizeRunState(row, flowTerminal) === "running") ??
      runs[0]
    );
  }, [runs, flowTerminal]);

  const selectedRun = runs.find((row) => row.run_id === activeRunId);
  const run = selectedRun ?? (selectedRunId ? undefined : defaultVisibleRun);
  const runState = normalizeRunState(run, flowTerminal);
  const closedForm = isClosedFormRun(run);
  const records: Json[] = run?.records ?? [];
  const availableMetrics = Object.keys(metrics).filter((key) =>
    records.some((row) => Number.isFinite(row[key])),
  );
  const metric = availableMetrics.includes(selectedMetric)
    ? selectedMetric
    : availableMetrics[0];

  useEffect(() => {
    setActiveIndex(null);
  }, [run?.run_id, metric]);

  const points = useMemo(
    () =>
      metric
        ? records.filter(
            (row) =>
              Number.isFinite(row.iteration) && Number.isFinite(row[metric]),
          )
        : [],
    [records, metric],
  );

  const last = points.at(-1);
  const rawValues = useMemo(
    () => (metric ? points.map((row) => Number(row[metric])) : []),
    [points, metric],
  );
  const minimum = rawValues.length ? Math.min(...rawValues) : 0;
  const maximum = rawValues.length ? Math.max(...rawValues) : 0;
  const firstIteration = points[0]?.iteration ?? 0;
  const lastIteration = last?.iteration ?? 0;

  const canUseLog =
    rawValues.length > 0 && rawValues.every((value) => value > 0);
  const autoPreferLog =
    canUseLog &&
    rawValues.length >= 2 &&
    minimum > 0 &&
    maximum / minimum >= 10;
  const isLog =
    canUseLog &&
    (scalePref === "log" || (scalePref === "auto" && autoPreferLog));

  const { plottedPoints, polyline, midValue } = useMemo(() => {
    if (!points.length || !metric) {
      return { plottedPoints: [], polyline: "", midValue: 0 };
    }
    const mapVal = (v: number) => (isLog ? Math.log10(v) : v);
    const yMin = mapVal(minimum);
    const yMax = mapVal(maximum);
    const ySpan = yMax - yMin;
    const xSpan = lastIteration - firstIteration;

    const mapped = points.map((row) => {
      const value = Number(row[metric]);
      const x =
        xSpan === 0
          ? PLOT_LEFT
          : PLOT_LEFT + (PLOT_WIDTH * (row.iteration - firstIteration)) / xSpan;
      const y =
        ySpan === 0
          ? (PLOT_TOP + PLOT_BOTTOM) / 2
          : PLOT_BOTTOM - (PLOT_HEIGHT * (mapVal(value) - yMin)) / ySpan;
      return {
        iteration: Number(row.iteration),
        value,
        x,
        y,
      };
    });

    const computedMid = isLog
      ? Math.pow(10, (yMin + yMax) / 2)
      : (minimum + maximum) / 2;

    return {
      plottedPoints: mapped,
      polyline: mapped
        .map((pt) => `${pt.x.toFixed(2)},${pt.y.toFixed(2)}`)
        .join(" "),
      midValue: computedMid,
    };
  }, [points, metric, isLog, minimum, maximum, firstIteration, lastIteration]);

  const safeActiveIndex =
    activeIndex !== null &&
    activeIndex >= 0 &&
    activeIndex < plottedPoints.length
      ? activeIndex
      : null;
  const inspectedPoint =
    safeActiveIndex !== null ? plottedPoints[safeActiveIndex] : null;
  const displayedIteration = inspectedPoint?.iteration ?? lastIteration;
  const displayedValue =
    inspectedPoint?.value ?? (metric && last ? last[metric] : null);

  const handlePointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    if (!plottedPoints.length) return;
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    const svgX = ((event.clientX - rect.left) / rect.width) * VIEW_WIDTH;
    let nearest = 0;
    let bestDist = Infinity;
    for (let i = 0; i < plottedPoints.length; i++) {
      const dist = Math.abs(plottedPoints[i].x - svgX);
      if (dist < bestDist) {
        bestDist = dist;
        nearest = i;
      }
    }
    setActiveIndex(nearest);
  };

  const handleChartKeyDown = (event: React.KeyboardEvent<SVGSVGElement>) => {
    if (!plottedPoints.length) return;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      setActiveIndex((prev) =>
        prev === null ? plottedPoints.length - 1 : Math.max(0, prev - 1),
      );
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      setActiveIndex((prev) =>
        prev === null ? 0 : Math.min(plottedPoints.length - 1, prev + 1),
      );
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(plottedPoints.length - 1);
    } else if (event.key === "Escape") {
      event.preventDefault();
      setActiveIndex(null);
    }
  };

  const shortTagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const row of runs) {
      const tag = shortRunName(row, library);
      counts.set(tag, (counts.get(tag) ?? 0) + 1);
    }
    return counts;
  }, [runs, library]);

  const currentIter = currentIterationOf(run);
  const maxIter = maxIterationsOf(run);
  const hasRealIterProgress =
    !closedForm && currentIter != null && currentIter > 0;
  const iterPct =
    hasRealIterProgress && maxIter != null
      ? Math.min(100, Math.max(0, Math.round((currentIter / maxIter) * 100)))
      : null;

  const selectedElapsedSec = computeElapsedSeconds(
    run,
    runState,
    snapshotMs,
    nowMs,
    paused,
    flowTerminal,
  );
  const selectedElapsedText = formatLiveElapsed(selectedElapsedSec);
  const primaryMetric = useMemo(() => latestPrimaryMetric(records), [records]);
  const localizedReason = localizeNumericalReason(run, runState);
  const stageNote =
    typeof run?.stage_note === "string" && run.stage_note.trim()
      ? run.stage_note.trim()
      : "";
  const subPhaseIndex = run ? resolveSubPhaseIndex(run, runState) : 0;

  const inflightPausedMessage = useMemo(() => {
    if (!paused || flowTerminal || embedded) return "";
    const runningRow =
      runState === "running"
        ? run
        : runs.find((row) => normalizeRunState(row, flowTerminal) === "running");
    if (!runningRow) {
      return "调度已暂停（不会派发后续任务）；点击「继续调度」可恢复执行。";
    }
    const rowIter = currentIterationOf(runningRow);
    const rowMax = maxIterationsOf(runningRow);
    const rowElapsed = formatLiveElapsed(
      computeElapsedSeconds(
        runningRow,
        "running",
        snapshotMs,
        nowMs,
        paused,
        flowTerminal,
      ),
    );
    const elapsedClause = rowElapsed ? `（耗时 ${rowElapsed}）` : "";
    if (!isClosedFormRun(runningRow) && rowIter != null && rowIter > 0) {
      if (rowMax != null) {
        return `调度已暂停（不会派发后续任务）；当前在途计算已跑至第 ${rowIter}/${rowMax} 步${elapsedClause}`;
      }
      return `调度已暂停（不会派发后续任务）；当前在途计算已迭代 ${rowIter} 步${elapsedClause}`;
    }
    return `调度已暂停（不会派发后续任务）；当前在途计算仍在执行${elapsedClause}`;
  }, [paused, flowTerminal, embedded, runState, run, runs, snapshotMs, nowMs]);

  const showLiveHeader = !embedded && Boolean(run);
  const showActiveSubphases =
    !embedded &&
    Boolean(run) &&
    points.length === 0 &&
    !hasRealIterProgress &&
    runState === "running";

  return (
    <section
      className={`numerical-progress${embedded ? " is-embedded" : ""}`}
      aria-label="实时数值轨迹"
      data-run-id={run?.run_id}
    >
      {!embedded && (
        <div className="numerical-progress-heading">
          <h3>数值轨迹</h3>
          <span>{flowTerminal ? "求解器记录" : "实时反演进度"}</span>
        </div>
      )}

      {!hideRunPicker && runs.length > 1 && (
        <div
          className="numerical-run-queue"
          role="group"
          aria-label="算法运行队列"
        >
          {runs.map((row) => {
            const rowState = normalizeRunState(row, flowTerminal);
            const rowClosed = isClosedFormRun(row);
            const rowIter = currentIterationOf(row);
            const rowMax = maxIterationsOf(row);
            const rowElapsedText = formatLiveElapsed(
              computeElapsedSeconds(
                row,
                rowState,
                snapshotMs,
                nowMs,
                paused,
                flowTerminal,
              ),
            );
            const shortTag = shortRunName(row, library);
            const displayName =
              (shortTagCounts.get(shortTag) ?? 0) > 1
                ? runLabel(row, library)
                : shortTag;
            const isSelected = row.run_id === run?.run_id;

            let badgeLabel = "反演中";
            if (rowState === "completed") badgeLabel = "已完成";
            else if (rowState === "queued") badgeLabel = "排队中";
            else if (rowState === "failed") badgeLabel = "失败";
            else if (rowState === "unknown") badgeLabel = "状态待确认";
            else if (rowState === "cancelled") badgeLabel = "已停止";
            else if (rowClosed) badgeLabel = "单步解析";
            else if (rowIter != null && rowIter > 0 && rowMax != null) {
              badgeLabel = `${rowIter}/${rowMax} 步`;
            } else if (rowIter != null && rowIter > 0) {
              badgeLabel = `${rowIter} 步`;
            } else {
              badgeLabel = resolvePhaseLabel(row, rowState);
            }

            return (
              <button
                key={row.run_id}
                type="button"
                className={`numerical-queue-item is-${rowState}${isSelected ? " is-selected" : ""}`}
                aria-pressed={isSelected}
                aria-current={isSelected ? "true" : undefined}
                data-run-id={row.run_id}
                data-run-state={rowState}
                title={runLabel(row, library)}
                onClick={() => handleSelectRun(row.run_id)}
              >
                <span className="numerical-queue-main">
                  <span
                    className={`numerical-queue-icon is-${rowState}`}
                    aria-hidden="true"
                  >
                    {rowState === "completed" ? (
                      <Check size={12} />
                    ) : rowState === "running" ? (
                      <span
                        className={`numerical-queue-dot${paused ? " is-paused" : " pulse-icon"}`}
                      />
                    ) : rowState === "queued" ? (
                      <Clock size={12} />
                    ) : rowState === "failed" || rowState === "unknown" ? (
                      <AlertCircle size={12} />
                    ) : (
                      <Square size={10} />
                    )}
                  </span>
                  <span className="numerical-queue-name">{displayName}</span>
                </span>
                <span className="numerical-queue-meta">
                  <span className={`numerical-queue-badge is-${rowState}`}>
                    {badgeLabel}
                  </span>
                  {rowElapsedText && (
                    <span className="numerical-queue-elapsed">
                      {rowElapsedText}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {data?.stale && (
        <p className="experiment-warning" role="status">
          数值记录暂不可读{records.length ? "，保留最近回执。" : "。"}
        </p>
      )}

      {inflightPausedMessage && (
        <div className="numerical-paused-banner" role="status">
          <Pause size={13} aria-hidden="true" />
          <span>{inflightPausedMessage}</span>
        </div>
      )}

      {!run ? (
        <p className="experiment-muted">
          {data?.stale ? "恢复连接后会继续读取。" : flowTerminal ? "该次运行没有数值轨迹记录。" : "等待反演运行记录。"}
        </p>
      ) : (
        <>
          {showLiveHeader && (
            <div className="numerical-live-header">
              <div className="numerical-live-top">
                <div className="numerical-live-title">
                  <strong
                    className="numerical-live-method"
                    title={runLabel(run, library)}
                  >
                    {shortRunName(run, library)}
                  </strong>
                  <span className={`numerical-phase-pill is-${runState}`}>
                    {resolvePhaseLabel(run, runState)}
                  </span>
                </div>
                {selectedElapsedText && (
                  <span
                    className="numerical-elapsed"
                    aria-label={`已运行耗时 ${selectedElapsedText}`}
                  >
                    <Clock size={11} aria-hidden="true" />
                    <span>{selectedElapsedText}</span>
                  </span>
                )}
              </div>

              {hasRealIterProgress && (
                <div className="numerical-step-progress">
                  <div className="numerical-step-meta">
                    <span className="numerical-step-label">
                      {maxIter != null && iterPct != null
                        ? `第 ${currentIter} / ${maxIter} 步 · ${iterPct}%`
                        : `已迭代 ${currentIter} 步`}
                    </span>
                    {primaryMetric && (
                      <span className="numerical-live-metric">
                        {primaryMetric.label}{" "}
                        <strong
                          title={`原始值：${exactNumber(primaryMetric.value)}`}
                        >
                          {formatNumber(primaryMetric.value)}
                        </strong>
                      </span>
                    )}
                  </div>
                  {maxIter != null && iterPct != null && (
                    <div
                      className="numerical-progress-track"
                      role="progressbar"
                      aria-label="迭代步数进度"
                      aria-valuemin={0}
                      aria-valuemax={maxIter}
                      aria-valuenow={Math.min(currentIter, maxIter)}
                    >
                      <div
                        className={`numerical-progress-fill${paused ? " is-paused" : ""}`}
                        style={{ width: `${iterPct}%` }}
                      />
                    </div>
                  )}
                </div>
              )}

              {showActiveSubphases && (
                <div className="numerical-subphase-panel">
                  <ol
                    className="numerical-subphases"
                    aria-label="反演执行子阶段"
                  >
                    {SUB_PHASES.map((phaseItem, idx) => {
                      const stepNo = idx + 1;
                      const isDone = subPhaseIndex > stepNo;
                      const isCurrent = subPhaseIndex === stepNo;
                      const phaseClass = isDone
                        ? "is-complete"
                        : isCurrent
                          ? "is-current"
                          : "is-pending";
                      return (
                        <li
                          key={phaseItem.id}
                          className={`numerical-subphase-step ${phaseClass}`}
                          aria-current={isCurrent ? "step" : undefined}
                          data-subphase={phaseItem.id}
                        >
                          <span
                            className="numerical-subphase-bar"
                            aria-hidden="true"
                          />
                          <span className="numerical-subphase-label">
                            {isDone ? (
                              <Check size={10} aria-hidden="true" />
                            ) : (
                              <span
                                className="numerical-subphase-num"
                                aria-hidden="true"
                              >
                                {stepNo}.
                              </span>
                            )}
                            <span>{phaseItem.label}</span>
                          </span>
                        </li>
                      );
                    })}
                  </ol>
                  <div
                    className={`numerical-heartbeat-bar${paused ? " is-paused" : ""}`}
                    aria-hidden="true"
                  >
                    <span className="numerical-heartbeat-sweep" />
                  </div>
                  <p className="numerical-honest-note">{localizedReason}</p>
                  {stageNote && (
                    <p className="numerical-stage-note">{stageNote}</p>
                  )}
                </div>
              )}
            </div>
          )}

          {points.length > 0 ? (
            <>
              <div className="numerical-controls-row">
                <Select
                  aria-label="轨迹指标"
                  value={metric}
                  onValueChange={setMetric}
                  options={availableMetrics.map((key) => ({
                    value: key,
                    label: metrics[key].label,
                  }))}
                />
                <div
                  className="numerical-scale-toggle"
                  role="group"
                  aria-label="纵轴刻度"
                >
                  <button
                    type="button"
                    className={`numerical-scale-btn${!isLog ? " is-active" : ""}`}
                    aria-pressed={!isLog}
                    onClick={() => setScalePref("linear")}
                  >
                    线性
                  </button>
                  <button
                    type="button"
                    className={`numerical-scale-btn${isLog ? " is-active" : ""}`}
                    aria-pressed={isLog}
                    disabled={!canUseLog}
                    title={
                      canUseLog
                        ? "以 log10 对数纵轴查看跨数量级衰减"
                        : "轨迹包含非正数值（≤ 0），无法切换对数刻度"
                    }
                    onClick={() => setScalePref("log")}
                  >
                    对数
                  </button>
                </div>
              </div>

              {!canUseLog && (
                <p className="numerical-scale-note">
                  当前轨迹含 ≤ 0 数值，仅支持线性纵轴。
                </p>
              )}

              <div
                className={`numerical-latest numerical-readout${inspectedPoint ? " is-inspecting" : ""}`}
                aria-live="polite"
              >
                <span className="numerical-readout-badge">
                  {inspectedPoint ? "查看点" : "最新"}
                </span>
                <span>迭代 {displayedIteration}</span>
                <strong title={`原始值：${exactNumber(displayedValue)}`}>
                  {formatNumber(displayedValue)}
                </strong>
                <small>{metrics[metric].unit}</small>
              </div>

              <div className="numerical-chart-wrap">
                <svg
                  ref={svgRef}
                  className="numerical-chart"
                  viewBox={`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`}
                  tabIndex={0}
                  role="img"
                  aria-label={`${metrics[metric].label}（${isLog ? "对数纵轴" : "线性纵轴"}），迭代 ${firstIteration} 至 ${lastIteration}，当前读数迭代 ${displayedIteration} 数值 ${displayedValue}。支持鼠标悬停或左右方向键逐点查看。`}
                  onPointerMove={handlePointerMove}
                  onPointerLeave={() => setActiveIndex(null)}
                  onBlur={() => setActiveIndex(null)}
                  onKeyDown={handleChartKeyDown}
                >
                  <line
                    x1={PLOT_LEFT}
                    x2={PLOT_RIGHT}
                    y1={PLOT_TOP}
                    y2={PLOT_TOP}
                    className="numerical-grid-line"
                  />
                  {maximum !== minimum && (
                    <line
                      x1={PLOT_LEFT}
                      x2={PLOT_RIGHT}
                      y1={PLOT_MID_Y}
                      y2={PLOT_MID_Y}
                      className="numerical-grid-line"
                    />
                  )}
                  <line
                    x1={PLOT_LEFT}
                    x2={PLOT_RIGHT}
                    y1={PLOT_BOTTOM}
                    y2={PLOT_BOTTOM}
                    className="numerical-axis"
                  />
                  <line
                    x1={PLOT_LEFT}
                    x2={PLOT_LEFT}
                    y1={PLOT_TOP}
                    y2={PLOT_BOTTOM}
                    className="numerical-axis"
                  />
                  <line
                    x1={PLOT_LEFT - 3}
                    x2={PLOT_LEFT}
                    y1={PLOT_TOP}
                    y2={PLOT_TOP}
                    className="numerical-axis"
                  />
                  {maximum !== minimum && (
                    <>
                      <line
                        x1={PLOT_LEFT - 3}
                        x2={PLOT_LEFT}
                        y1={PLOT_MID_Y}
                        y2={PLOT_MID_Y}
                        className="numerical-axis"
                      />
                      <line
                        x1={PLOT_LEFT - 3}
                        x2={PLOT_LEFT}
                        y1={PLOT_BOTTOM}
                        y2={PLOT_BOTTOM}
                        className="numerical-axis"
                      />
                    </>
                  )}
                  <text
                    x={PLOT_RIGHT}
                    y="10"
                    textAnchor="end"
                    className="numerical-min-label"
                  >
                    最小 {formatNumber(minimum)}
                  </text>
                  <text
                    x={PLOT_LEFT - 6}
                    y={PLOT_TOP}
                    textAnchor="end"
                    dominantBaseline="middle"
                    className="numerical-y-tick"
                  >
                    {formatAxisTick(maximum)}
                  </text>
                  {maximum !== minimum && (
                    <>
                      <text
                        x={PLOT_LEFT - 6}
                        y={PLOT_MID_Y}
                        textAnchor="end"
                        dominantBaseline="middle"
                        className="numerical-y-tick"
                      >
                        {formatAxisTick(midValue)}
                      </text>
                      <text
                        x={PLOT_LEFT - 6}
                        y={PLOT_BOTTOM}
                        textAnchor="end"
                        dominantBaseline="middle"
                        className="numerical-y-tick"
                      >
                        {formatAxisTick(minimum)}
                      </text>
                    </>
                  )}
                  <text x={PLOT_LEFT} y="134" className="numerical-x-tick">
                    {firstIteration}
                  </text>
                  {plottedPoints.length > 1 && (
                    <text
                      x={PLOT_RIGHT}
                      y="134"
                      textAnchor="end"
                      className="numerical-x-tick"
                    >
                      {lastIteration}
                    </text>
                  )}
                  <text
                    x={(PLOT_LEFT + PLOT_RIGHT) / 2}
                    y="150"
                    textAnchor="middle"
                  >
                    迭代 · {localizeIterationUnit(run.iteration_unit)}
                    {isLog ? " · log10" : ""}
                  </text>
                  <polyline
                    points={polyline}
                    fill="none"
                    className="numerical-line"
                  />
                  {plottedPoints.length === 1 && (
                    <circle
                      cx={plottedPoints[0].x}
                      cy={plottedPoints[0].y}
                      r="3.2"
                      className="numerical-point"
                    />
                  )}
                  {inspectedPoint && (
                    <>
                      <line
                        x1={inspectedPoint.x}
                        x2={inspectedPoint.x}
                        y1={PLOT_TOP}
                        y2={PLOT_BOTTOM}
                        className="numerical-crosshair"
                      />
                      <circle
                        cx={inspectedPoint.x}
                        cy={inspectedPoint.y}
                        r="4"
                        className="numerical-hover-dot"
                      />
                    </>
                  )}
                </svg>
              </div>
              <p className="experiment-source-note">
                {run.truncated
                  ? "显示最近 500 条已接受迭代 · 悬停或方向键查看单点读数"
                  : "已接受迭代 · 悬停或方向键查看单点读数"}
              </p>
            </>
          ) : !showActiveSubphases ? (
            <div className="numerical-empty-state">
              <p className="experiment-muted">
                {hasRealIterProgress && runState === "running"
                  ? "已记录步数进度，等待有效数值指标点后绘制收敛曲线。"
                  : localizedReason}
              </p>
              {stageNote && <p className="numerical-stage-note">{stageNote}</p>}
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
