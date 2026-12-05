import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Check,
  ChevronRight,
  Cpu,
  Database,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Star,
  Waves,
  X,
} from "lucide-react";
import { api, ApiError, type Json } from "../lib/api";
import type { WorkflowController } from "../lib/useScientificWorkflows";
import {
  draftPayload,
  editWorkflowSpec,
  removeMethodFields,
  TERMINAL_WORKFLOW_STATES,
  workflowTimeline,
} from "../lib/workflowState";
import Select from "../components/ui/Select";
import { Disclosure } from "../components/ui/Disclosure";
import { MathTex } from "../lib/Markdown";
import {
  selectWorkflowMethod,
  selectWorkflowDataset,
  workflowObservationLabel,
  isClosedFormMethod,
  workflowDatasetKinds,
  workflowMethodSupported,
  workflowMethodBlocker,
  workflowMethodDevice,
} from "../lib/workflowSelection";
import { modalityLabels } from "../lib/imagingLibraries";
import {
  formatAlgorithmTag,
  workflowAlgorithm,
} from "../lib/algorithmNames";
import { algorithmMeta } from "../lib/algorithmPresentation";
import AlgorithmPicker from "./workflows/AlgorithmPicker";
import MapImport from "./workflows/MapImport";
import {
  Choice,
  EditContext,
  NumberField,
  Parameters,
  TextField,
  formatParameterGlance,
} from "./workflows/Fields";
import { workflowStatusLabels } from "./workflows/RunCard";
import {
  WORKFLOW_DATASET_LABELS as datasets,
  WorkflowRail,
  formatWorkflowMethodsLabel as methodLabel,
} from "./workflows/WorkflowRail";

export { WorkflowRail };
import {
  currentIterationOf,
  formatLiveElapsed,
  isClosedFormRun,
  maxIterationsOf,
  normalizeRunState,
} from "./workflows/NumericalProgress";
import "../styles/workflows.css";

// Preserve unsaved, non-secret edits when navigating sessions. Exactly one editor is mounted per draft.
const edits = new Map<
  string,
  { spec: Json; revision: number; dirty: boolean; text: Record<string, string> }
>();
const pendingSubmissions = new Map<string, number>();
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value));

const metricShortLabels: Record<string, string> = {
  "image.rmse": "RMSE",
  "voltage.rmse": "电压 RMSE",
  "image.psnr": "PSNR",
  "image.ssim": "SSIM",
};

const EVAL_FIELD_NAMES = new Set([
  "data_range",
  "evaluation_mode",
  "evaluation_region",
  "metric",
  "seeds",
  "per_run_seconds",
  "preparation_seconds",
  "total_seconds",
  "water_tolerance_mps",
  "dataset.shape",
  "dataset.transducers",
  "dataset.public_image_bounds",
]);

const reuseStageLabels: Record<string, string> = {
  data: "数据",
  acquisition: "采集",
  observation: "观测",
};

function formatLiveAnchorSegment(
  flow: Json,
  numerics?: Json,
  libraryId?: string,
): string {
  const runs: Json[] = Array.isArray(numerics?.runs) ? numerics.runs : [];
  if (!runs.length) return "";
  const lib = flow.plan?.library_id ?? libraryId ?? "";
  const totalRuns = runs.length;
  const completedRuns = runs.filter(
    (row) => normalizeRunState(row, false) === "completed",
  ).length;
  const runningRun = runs.find(
    (row) => normalizeRunState(row, false) === "running",
  );
  const queuedRun = runs.find(
    (row) => normalizeRunState(row, false) === "queued",
  );

  if (runningRun) {
    const algId = String(runningRun.algorithm_id ?? runningRun.algorithm ?? "");
    const algTag = algId
      ? formatAlgorithmTag(lib, algId, runningRun.variant, false)
      : "";
    const closed = isClosedFormRun(runningRun);
    const curIter = currentIterationOf(runningRun);
    const maxIter = maxIterationsOf(runningRun);
    const lastRecElapsed = Array.isArray(runningRun.records)
      ? runningRun.records.at(-1)?.elapsed_s
      : null;
    const elapsedSec =
      typeof runningRun.elapsed_s === "number" &&
      Number.isFinite(runningRun.elapsed_s)
        ? runningRun.elapsed_s
        : typeof runningRun.started_at === "number" &&
            Number.isFinite(runningRun.started_at)
          ? Math.max(0, Date.now() / 1000 - runningRun.started_at)
          : typeof lastRecElapsed === "number" && Number.isFinite(lastRecElapsed)
            ? lastRecElapsed
            : null;
    const elapsedText = formatLiveElapsed(elapsedSec);

    let methodText: string;
    if (!closed && curIter != null && curIter > 0 && maxIter != null) {
      methodText = `${algTag ? `${algTag} ` : ""}第 ${curIter}/${maxIter} 步`;
    } else if (!closed && curIter != null && curIter > 0) {
      methodText = `${algTag ? `${algTag} ` : ""}已迭代 ${curIter} 步`;
    } else if (closed) {
      methodText = `${algTag ? `${algTag} ` : ""}解析重建中`;
    } else {
      methodText = `${algTag ? `${algTag} ` : ""}计算中`;
    }

    const parts: string[] = [];
    if (totalRuns > 1) {
      parts.push(`${completedRuns}/${totalRuns} 完成`);
    }
    parts.push(methodText);
    if (elapsedText) {
      parts.push(elapsedText);
    }
    return parts.join(" · ");
  }

  if (queuedRun) {
    const algId = String(queuedRun.algorithm_id ?? queuedRun.algorithm ?? "");
    const algTag = algId
      ? formatAlgorithmTag(lib, algId, queuedRun.variant, false)
      : "";
    const queueLabel = `${algTag ? `${algTag} ` : ""}排队中`;
    return totalRuns > 1
      ? `${completedRuns}/${totalRuns} 完成 · ${queueLabel}`
      : queueLabel;
  }

  if (completedRuns > 0 && totalRuns > 1) {
    return `${completedRuns}/${totalRuns} 项反演完成`;
  }
  return "";
}

export function summarizeFlowAnchor(
  flow?: Json,
  numerics?: Json,
  libraryId?: string,
): {
  tone: "running" | "paused" | "complete" | "failed" | "cancelled" | "pending";
  label: string;
  reuseLabel: string;
} {
  if (!flow) {
    return {
      tone: "pending",
      label: "待确认 · 检查通过后启动",
      reuseLabel: "",
    };
  }
  const stages = workflowTimeline(flow);
  const reused = flow.timeline_plan
    ? stages.filter((step) => step.state === "reused").map((step) => step.label)
    : (flow.plan?.reuse?.stages ?? []).map((id: string) => reuseStageLabels[id] ?? id);
  const reuseLabel = reused.length ? `复用 ${reused.join(" / ")}` : "";
  const terminal = TERMINAL_WORKFLOW_STATES.has(flow.status);
  const completedCount = stages.filter((step) => step.done).length;
  const active = stages.find((step) => step.active);
  const failed = stages.find((step) => step.failed);
  if (!terminal) {
    const statusText = flow.paused
      ? "已暂停调度"
      : flow.status === "cancelling"
        ? "正在停止"
        : workflowStatusLabels[flow.status] ?? "运行中";
    const stagePrefix =
      active
        ? `第 ${active.index + 1} / ${stages.length} 阶段 · ${active.label}`
        : `已完成 ${completedCount} / ${stages.length} 阶段`;
    const liveSegment = active?.id === "reconstruct" ? formatLiveAnchorSegment(flow, numerics, libraryId) : "";
    let stageText: string;
    if (flow.paused) {
      stageText = liveSegment
        ? `${stagePrefix} · 已暂停调度 · ${liveSegment}`
        : `${stagePrefix} · 已暂停调度`;
    } else if (flow.status === "cancelling") {
      stageText = `${stagePrefix} · 正在停止`;
    } else if (liveSegment) {
      stageText = `${stagePrefix} · ${liveSegment}`;
    } else {
      stageText = `${stagePrefix} · ${statusText}`;
    }
    return {
      tone: flow.paused || flow.status === "cancelling" ? "paused" : "running",
      label: stageText,
      reuseLabel,
    };
  }
  const results: Json[] = flow.report?.results ?? [];
  const validCount = flow.report?.reference_metrics_count ?? 0;
  const totalCount = flow.report?.total_count ?? results.length;
  if (flow.timeline_plan && failed) {
    return { tone: "failed", label: `第 ${failed.index + 1} / ${stages.length} 阶段 · ${failed.label}失败`, reuseLabel };
  }
  if (flow.status === "completed" || flow.status === "completed_with_failures") {
    const suffix =
      !flow.timeline_plan && totalCount > 0
        ? `${validCount} / ${totalCount} 项有效评价`
        : `${completedCount} / ${stages.length} 阶段完成`;
    return {
      tone: flow.status === "completed_with_failures" ? "paused" : "complete",
      label:
        flow.status === "completed_with_failures"
          ? `已结束（含失败项） · ${suffix}`
          : `已完成 · ${suffix}`,
      reuseLabel,
    };
  }
  if (flow.status === "failed") {
    return {
      tone: "failed",
      label: "执行失败 · 查看右侧诊断与重试",
      reuseLabel,
    };
  }
  if (flow.status === "cancelled") {
    return {
      tone: "cancelled",
      label: "已停止 · 已完成结果已保留",
      reuseLabel,
    };
  }
  return {
    tone: "pending",
    label: workflowStatusLabels[flow.status] ?? String(flow.status),
    reuseLabel,
  };
}

function buildKeyParamGlance(
  spec: Json,
  catalogRows: Json[],
): string {
  const firstMethod: Json | undefined = spec.methods?.[0];
  const parts: string[] = [];
  if (firstMethod) {
    const row = catalogRows.find(
      (item) =>
        item.algorithm_id === firstMethod.algorithm_id &&
        (!firstMethod.variant || item.variant === firstMethod.variant),
    );
    const closed = isClosedFormMethod(
      spec.library_id,
      firstMethod.algorithm_id,
      row ?? firstMethod.native_description,
    );
    if (!closed && firstMethod.run_controls?.max_iterations != null) {
      parts.push(`K_max = ${firstMethod.run_controls.max_iterations}`);
    }
    const overrides = Object.entries(firstMethod.parameters ?? {}).filter(
      ([, v]) => v !== undefined && v !== null && v !== "",
    );
    if (overrides.length > 0) {
      for (const [k, v] of overrides.slice(0, 3)) {
        parts.push(formatParameterGlance(k, v));
      }
      if (overrides.length > 3) {
        parts.push(`+${overrides.length - 3} 项参数`);
      }
    } else if (parts.length === 0 || !closed) {
      parts.push("原生默认参数");
    }
  }
  const metric = metricShortLabels[spec.metric] ?? spec.metric ?? "RMSE";
  parts.push(`评价 ${metric}`);
  if ((spec.seeds?.length ?? 1) > 1) {
    parts.push(`${spec.seeds.length} 组种子`);
  }
  return parts.join(" · ");
}

export type WorkflowPanelProps = {
  draft: Json;
  flows: Json[];
  controller: WorkflowController;
  persona: string;
  autoEdit?: boolean;
  focusSignal?: number;
  dockMode?: "inline" | "rail";
  onSetup: () => void;
  onResult: (studyId: string) => void;
  onDraft: (draft: Json) => void;
  onOpenRail?: (draftId: string) => void;
};

export default function WorkflowPanel(props: WorkflowPanelProps) {
  // Compatibility for old call sites: a rail can never instantiate an editor.
  if (props.dockMode === "rail")
    return (
      <WorkflowRail
        draft={props.draft}
        flows={props.flows}
        controller={props.controller}
        onResult={props.onResult}
        onEdit={props.onOpenRail}
      />
    );
  return <InlineWorkflow {...props} />;
}

function InlineWorkflow({
  draft,
  flows,
  controller,
  autoEdit,
  focusSignal,
  onSetup,
  onResult,
  onOpenRail,
}: WorkflowPanelProps) {
  const cached = edits.get(draft.id);
  const [spec, setSpec] = useState<Json>(() =>
    clone(cached?.dirty ? cached.spec : draft),
  );
  const [revision, setRevision] = useState(
    cached?.dirty ? cached.revision : draft.revision,
  );
  const [dirty, setDirty] = useState(cached?.dirty ?? false);
  const [text, setText] = useState<Record<string, string>>(
    cached?.dirty ? cached.text : {},
  );
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [methodEditorEpoch, setMethodEditorEpoch] = useState(0);
  const [activeMethodIndex, setActiveMethodIndex] = useState(0);
  const [validation, setValidation] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [uncertain, setUncertain] = useState(() =>
    pendingSubmissions.has(draft.id),
  );
  const submittedRevision = useRef<number | null>(
    pendingSubmissions.get(draft.id) ?? null,
  );
  const [busy, setBusy] = useState("");
  const draftFlows = flows.filter((flow) => flow.draft_id === draft.id);
  const approved = draftFlows.find(
    (flow) => flow.draft_revision === revision,
  );
  const latestFlow = [...draftFlows].sort(
    (a, b) => (b.started ?? b.created ?? 0) - (a.started ?? a.created ?? 0),
  )[0];
  const trackedFlow = approved ?? latestFlow;

  const [modalOpen, setModalOpen] = useState(() => !!autoEdit);
  const [evalOpen, setEvalOpen] = useState(false);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [assetPath, setAssetPath] = useState("");

  const lock = useRef(false);
  const alive = useRef(true);
  const summary = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const anchorEditBtn = useRef<HTMLButtonElement>(null);
  const rootId = `experiment-${draft.id}`;

  const methods: Json[] = spec.methods ?? [];
  const safeMethodIndex = Math.min(
    activeMethodIndex,
    Math.max(0, methods.length - 1),
  );
  const activeMethod: Json | undefined = methods[safeMethodIndex];

  const isEIT = spec.library_id === "eit";
  const isCT = spec.library_id === "ct";
  const isUSCT = spec.library_id === "usct";
  const isArrayImaging = ["mri", "deconvolution"].includes(spec.library_id);
  const modalityLabel = modalityLabels[spec.library_id] ?? spec.library_id;

  const libraryRows = useMemo(
    () =>
      controller.catalog.filter((row) => row.library_id === spec.library_id),
    [controller.catalog, spec.library_id],
  );

  const variantCountByAlgorithm = useMemo(() => {
    const counts = new Map<string, Set<string>>();
    for (const row of libraryRows) {
      const algId = String(row.algorithm_id ?? "");
      const v = String(row.variant ?? "").trim();
      if (!algId || !v || v.toLowerCase() === "default") continue;
      let set = counts.get(algId);
      if (!set) {
        set = new Set();
        counts.set(algId, set);
      }
      set.add(v);
    }
    return counts;
  }, [libraryRows]);

  const assets = controller.assets.filter(
    (asset) =>
      asset.library_id === spec.library_id &&
      asset.kind === spec.dataset.kind &&
      (!asset.archived || asset.id === spec.dataset.asset_id) &&
      asset.visibility !== "private_test",
  );
  const selectedAsset = assets.find(
    (asset) => asset.id === spec.dataset?.asset_id,
  );
  const runtime = controller.environment?.scientific_runtime ?? {};
  const kwaveConfigured =
    !!(spec.observation?.kwave_path || runtime.kwave_path) &&
    !!(
      runtime.matlab_executable || controller.environment?.capabilities?.matlab
    );
  const needsFrequency = methods.some((method) =>
    libraryRows.some(
      (row) =>
        row.algorithm_id === method.algorithm_id &&
        row.required_observation_domains?.includes("frequency"),
    ),
  );

  const openModal = useCallback(() => {
    setModalOpen(true);
    requestAnimationFrame(() =>
      heading.current?.focus({ preventScroll: true }),
    );
  }, []);

  const closeModal = useCallback(() => {
    setModalOpen(false);
    requestAnimationFrame(() =>
      anchorEditBtn.current?.focus({ preventScroll: true }),
    );
  }, []);

  const focusError = useCallback(
    (fieldErrors?: Json[]) => {
      setModalOpen(true);
      const list = fieldErrors ?? validation?.field_errors ?? [];
      if (
        list.some((item: Json) => EVAL_FIELD_NAMES.has(item.field)) ||
        Object.keys(errors).some((key) => EVAL_FIELD_NAMES.has(key))
      ) {
        setEvalOpen(true);
      }
      const methodErr = list.find((item: Json) =>
        /^methods\.(\d+)\./.test(String(item.field ?? "")),
      );
      if (methodErr) {
        const match = /^methods\.(\d+)\./.exec(String(methodErr.field));
        if (match) setActiveMethodIndex(Number(match[1]));
      }
      requestAnimationFrame(() => {
        const invalid = document
          .getElementById(rootId)
          ?.querySelector<HTMLElement>('[aria-invalid="true"]');
        let parent = invalid?.parentElement;
        while (parent && parent.id !== rootId) {
          if (parent instanceof HTMLDetailsElement) parent.open = true;
          parent = parent.parentElement;
        }
        (invalid ?? summary.current)?.focus();
      });
    },
    [errors, rootId, validation?.field_errors],
  );

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    edits.set(draft.id, { spec, revision, dirty, text });
  }, [draft.id, spec, revision, dirty, text]);

  useEffect(() => {
    if (!dirty && !busy && draft.revision !== revision) {
      setSpec(clone(draft));
      setRevision(draft.revision);
      setText({});
      setValidation(null);
    } else if (dirty && draft.revision !== revision) setConflict(true);
  }, [draft.revision, dirty, busy, revision]);

  useEffect(() => {
    if (autoEdit || focusSignal !== undefined) {
      setModalOpen(true);
      requestAnimationFrame(() =>
        heading.current?.focus({ preventScroll: true }),
      );
    }
  }, [autoEdit, focusSignal]);

  useEffect(() => {
    if (!modalOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      closeModal();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [modalOpen, closeModal]);

  useEffect(() => {
    if (safeMethodIndex !== activeMethodIndex) {
      setActiveMethodIndex(safeMethodIndex);
    }
  }, [safeMethodIndex, activeMethodIndex]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const discardChanges = () => {
    setSpec(clone(draft));
    setRevision(draft.revision);
    setDirty(false);
    setText({});
    setErrors({});
    setValidation(null);
    setError("");
    setConflict(false);
    setActiveMethodIndex(0);
    setMethodEditorEpoch((old) => old + 1);
    edits.delete(draft.id);
  };

  const update = (changes: Json) => {
    setSpec((old) => editWorkflowSpec(old, changes));
    setDirty(true);
    setValidation(null);
  };

  const fieldError = useCallback(
    (name: string, message?: string) =>
      setErrors((old) => {
        if (old[name] === message || (!message && !old[name])) return old;
        const next = { ...old };
        if (message) next[name] = message;
        else delete next[name];
        return next;
      }),
    [],
  );

  const changeMethod = (index: number, value: Json, observation?: Json) => {
    if (
      methods[index]?.algorithm_id !== value.algorithm_id ||
      methods[index]?.variant !== value.variant
    ) {
      setText((old) =>
        Object.fromEntries(
          Object.entries(old).filter(
            ([key]) => !key.startsWith(`methods.${index}.`),
          ),
        ),
      );
      setErrors((old) =>
        Object.fromEntries(
          Object.entries(old).filter(
            ([key]) => !key.startsWith(`methods.${index}.`),
          ),
        ),
      );
    }
    update({
      methods: methods.map((method, at) => (at === index ? value : method)),
      ...(observation ? { observation } : {}),
    });
  };

  const handleAddMethod = () => {
    if (methods.length >= 12) return;
    const usedIds = new Set(methods.map((m) => m.algorithm_id));
    const currentDomain = spec.observation?.domain;
    const candidate = libraryRows.find(
      (row) =>
        workflowMethodSupported(row) &&
        !usedIds.has(row.algorithm_id) &&
        (!row.required_observation_domains?.length ||
          !currentDomain ||
          row.required_observation_domains.includes(currentDomain)),
    );
    let nextMethod: Json;
    if (candidate) {
      nextMethod = {
        algorithm_id: candidate.algorithm_id,
        variant: candidate.variant || null,
        parameters: {},
        advanced: [],
        origin_by_field: {},
        device: workflowMethodDevice(candidate, activeMethod?.device),
        runtime_root:
          candidate.algorithm_id === "fwi_wust"
            ? runtime.runtime_root || null
            : null,
        matlab_executable:
          candidate.algorithm_id === "fwi_wust"
            ? runtime.matlab_executable || null
            : null,
        run_controls: isClosedFormMethod(
          spec.library_id,
          candidate.algorithm_id,
          candidate,
        )
          ? {}
          : { max_iterations: methods[0]?.run_controls?.max_iterations ?? 20 },
      };
    } else {
      nextMethod = {
        ...clone(methods[0]),
        parameters: {},
        advanced: [],
        origin_by_field: {},
      };
    }
    const nextIndex = methods.length;
    update({
      task_mode: "compare",
      methods: [...methods, nextMethod],
    });
    setActiveMethodIndex(nextIndex);
  };

  const removeMethod = (index: number) => {
    if (methods.length <= 1) return;
    setText((old) => removeMethodFields(old, index));
    setErrors((old) => removeMethodFields(old, index));
    // Remount field-local text state against the remapped buffers.
    setMethodEditorEpoch((old) => old + 1);
    setActiveMethodIndex((current) => {
      if (current > index) return current - 1;
      if (current >= methods.length - 1) return Math.max(0, methods.length - 2);
      return current;
    });
    update({ methods: methods.filter((_, at) => at !== index) });
  };

  const action = async (name: string, fn: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(name);
    setError("");
    try {
      await fn();
    } catch (err) {
      if (!alive.current) return;
      setError(String(err));
      if (err instanceof ApiError && err.status === 409) setConflict(true);
      focusError(err instanceof ApiError ? err.details?.field_errors : undefined);
    } finally {
      lock.current = false;
      if (alive.current) setBusy("");
    }
  };

  const save = async () => {
    if (Object.keys(errors).length) {
      focusError();
      throw new Error("请修正标出的输入后再检查。");
    }
    if (!dirty) return { ...spec, id: draft.id, revision };
    const saved = await api(
      `/workflow-drafts/${encodeURIComponent(draft.id)}`,
      "PATCH",
      draftPayload(spec),
      undefined,
      { headers: { "If-Match": String(revision) } },
    );
    if (alive.current) {
      setSpec(clone(saved));
      setRevision(saved.revision);
      setDirty(false);
      setText({});
      setConflict(false);
      setValidation(null);
      controller.upsertDraft(saved);
    }
    return saved;
  };

  const acceptSubmission = (flow: Json) => {
    controller.upsertFlow(flow);
    pendingSubmissions.delete(draft.id);
    submittedRevision.current = null;
    setModalOpen(false);
    setUncertain(false);
    setError("");
    onOpenRail?.(draft.id);
    requestAnimationFrame(() =>
      anchorEditBtn.current?.focus({ preventScroll: true }),
    );
  };

  const reconcile = async () => {
    const targetRevision = submittedRevision.current;
    if (targetRevision === null) return;
    const flow = await api<Json | null>(
      `/workflow-drafts/${encodeURIComponent(draft.id)}/submission?revision=${targetRevision}`,
    );
    if (!alive.current) return;
    if (flow) acceptSubmission(flow);
    else {
      pendingSubmissions.delete(draft.id);
      submittedRevision.current = null;
      setUncertain(false);
      setError(`第 ${targetRevision} 版待启动，请点击检查并运行。`);
    }
  };

  const execute = () =>
    action("confirming", async () => {
      if (isCT && spec.dataset.kind === "synthetic")
        throw new Error(
          "请选择已登记的 CT 投影数据；当前后端尚未接入 CT 合成数据生成。",
        );
      const saved = await save();
      if (!alive.current) return;
      if (
        isArrayImaging &&
        ["data_range", "evaluation_mode"].some(
          (name) => saved[name] !== spec[name],
        )
      ) {
        setModalOpen(true);
        setEvalOpen(true);
        setError(
          "已按数据文件更新未手动指定的评价设置。请检查评价动态范围" +
            (spec.library_id === "mri" ? "与 MRI 评价表示" : "") +
            "，再点击检查并运行。",
        );
        return;
      }
      // Keep the submitted revision, not the render's pre-save revision, for recovery.
      const targetRevision = saved.revision;
      submittedRevision.current = targetRevision;
      pendingSubmissions.set(draft.id, targetRevision);
      try {
        const flow = await api(
          `/workflow-drafts/${encodeURIComponent(draft.id)}/confirm`,
          "POST",
          { revision: targetRevision },
        );
        if (alive.current) acceptSubmission(flow);
        else pendingSubmissions.delete(draft.id);
      } catch (err) {
        if (!alive.current) return;
        if (!(err instanceof ApiError) || err.status >= 500) {
          setUncertain(true);
          try {
            await reconcile();
          } catch {
            setError(`r${targetRevision} 提交回执待核对，请先核对执行记录。`);
          }
          return;
        }
        pendingSubmissions.delete(draft.id);
        submittedRevision.current = null;
        if (err.details.field_errors) {
          setValidation({
            valid: false,
            field_errors: err.details.field_errors,
          });
        }
        throw err;
      }
    });

  const pickDataset = (kind: string) => {
    update(selectWorkflowDataset(spec, kind, controller.assets));
  };

  const hasMethodError = (idx: number) => {
    const prefix = `methods.${idx}.`;
    if (Object.keys(errors).some((key) => key.startsWith(prefix))) return true;
    return (validation?.field_errors ?? []).some((item: Json) =>
      String(item.field ?? "").startsWith(prefix),
    );
  };

  const formatMethodPillLabel = (method: Json) => {
    const row = libraryRows.find(
      (item) =>
        item.algorithm_id === method.algorithm_id &&
        (!method.variant || item.variant === method.variant),
    );
    const fallbackName = String(row?.display_name ?? row?.name ?? "").trim();
    const display = workflowAlgorithm(
      spec.library_id,
      method.algorithm_id,
      method.variant,
      fallbackName || undefined,
    );
    if (!display.group) return display.compact_label;
    const multiVariants =
      (variantCountByAlgorithm.get(method.algorithm_id)?.size ?? 0) > 1;
    return formatAlgorithmTag(
      spec.library_id,
      method.algorithm_id,
      method.variant,
      multiVariants ? true : undefined,
    );
  };

  const firstStudy = trackedFlow?.study_ids?.[0];
  const trackedNumerics = trackedFlow
    ? controller.numerics[trackedFlow.id]
    : undefined;
  const anchorSummary = summarizeFlowAnchor(
    trackedFlow,
    trackedNumerics,
    spec.library_id,
  );
  const anchorStatusLabel = dirty
    ? "有未保存修改"
    : trackedFlow
      ? anchorSummary.label
      : `待确认 · 第 ${revision} 版`;
  const datasetBaseName = datasets[spec.dataset?.kind] ?? spec.dataset?.kind;
  const datasetSummary = selectedAsset
    ? `${datasetBaseName} · ${selectedAsset.name}`
    : datasetBaseName;
  const keyParamGlance = buildKeyParamGlance(spec, libraryRows);
  const evalSummaryText = [
    metricShortLabels[spec.metric] ?? spec.metric ?? "RMSE",
    isEIT ? "有效电压测量" : spec.data_range != null ? `动态范围 ${spec.data_range}` : "",
    spec.per_run_seconds != null ? `单次上限 ${spec.per_run_seconds}s` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const activeCatalogRow = activeMethod
    ? libraryRows.find(
        (row) =>
          row.algorithm_id === activeMethod.algorithm_id &&
          (!activeMethod.variant || row.variant === activeMethod.variant),
      ) ??
      libraryRows.find((row) => row.algorithm_id === activeMethod.algorithm_id)
    : undefined;

  const activeMeta = activeMethod
    ? algorithmMeta(
        spec.library_id,
        activeMethod.algorithm_id,
        activeMethod.variant ?? undefined,
      )
    : null;

  const supportedDevices: string[] = activeCatalogRow?.supported_devices ?? (isEIT ? ["cpu"] : ["cpu", "cuda"]);
  const deviceOptions = [
    { value: "cpu", label: "CPU" },
    { value: "cuda", label: "CUDA (GPU)" },
  ].map((option) => ({ ...option, disabled: !supportedDevices.includes(option.value) }));

  const datasetKinds = workflowDatasetKinds(spec);

  return (
    <article
      id={rootId}
      data-draft-id={draft.id}
      data-pending-draft={!approved && !draftFlows.length ? "true" : undefined}
      className={`experiment-card compact-experiment${modalOpen ? " is-modal-open" : ""}`}
    >
      {/* 主对话流中的紧凑实验方案摘要锚点卡 */}
      <div
        className="experiment-anchor-shell"
        aria-hidden={modalOpen || undefined}
      >
        <div className="experiment-anchor-head">
          <span className="experiment-modality-badge">{modalityLabel}</span>
          <span
            className={`experiment-anchor-status ${
              dirty ? "is-dirty" : `is-${anchorSummary.tone}`
            }`}
            title={anchorStatusLabel}
          >
            {dirty ? (
              <>
                <span className="experiment-dirty-dot" aria-hidden="true" />
                <span className="experiment-anchor-status-text">
                  有未保存修改
                </span>
              </>
            ) : (
              <>
                {anchorSummary.tone === "complete" ? (
                  <Check size={12} aria-hidden="true" />
                ) : anchorSummary.tone === "failed" ? (
                  <AlertCircle size={12} aria-hidden="true" />
                ) : anchorSummary.tone === "running" ? (
                  <Activity size={12} aria-hidden="true" />
                ) : null}
                <span className="experiment-anchor-status-text">
                  {anchorStatusLabel}
                </span>
              </>
            )}
          </span>
          {anchorSummary.reuseLabel && (
            <span className="experiment-reuse-badge">
              <RefreshCw size={11} aria-hidden="true" />
              {anchorSummary.reuseLabel}
            </span>
          )}
        </div>

        <p className="experiment-anchor-spec">
          {datasetSummary} · {workflowObservationLabel(spec)}
        </p>

        <div className="experiment-anchor-methods" aria-label="已选重建算法">
          {methods.map((method, idx) => (
            <span
              key={`${idx}-${method.algorithm_id}-${method.variant ?? "default"}`}
              className={`experiment-method-pill${idx === 0 ? " is-primary" : ""}`}
            >
              {idx === 0 && methods.length > 1 && (
                <Star size={10} aria-hidden="true" />
              )}
              <span>{formatMethodPillLabel(method)}</span>
            </span>
          ))}
        </div>

        <p className="experiment-anchor-params">{keyParamGlance}</p>

        <div className="experiment-summary-bottom experiment-anchor-actions">
          {!trackedFlow ? (
            <>
              <button
                ref={anchorEditBtn}
                type="button"
                className="experiment-anchor-btn is-primary"
                onClick={openModal}
              >
                <SlidersHorizontal size={13} aria-hidden="true" />
                <span>配置实验</span>
                {dirty && (
                  <span
                    className="experiment-dirty-dot"
                    aria-label="有未保存修改"
                  />
                )}
              </button>
              {uncertain ? (
                <button
                  type="button"
                  className="experiment-anchor-btn"
                  disabled={!!busy}
                  onClick={() => void action("reconciling", reconcile)}
                >
                  核对执行记录
                </button>
              ) : (
                <button
                  type="button"
                  className="experiment-anchor-btn"
                  disabled={!!busy || conflict}
                  onClick={() => void execute()}
                >
                  <Play size={12} aria-hidden="true" />
                  <span>{busy === "confirming" ? "启动中…" : "直接运行"}</span>
                </button>
              )}
            </>
          ) : (
            <>
              {onOpenRail && (
                <button
                  type="button"
                  className="experiment-anchor-btn is-primary"
                  onClick={() => onOpenRail(draft.id)}
                >
                  <Activity size={13} aria-hidden="true" />
                  <span>查看进度</span>
                </button>
              )}
              <button
                ref={anchorEditBtn}
                type="button"
                className="experiment-anchor-btn"
                onClick={openModal}
              >
                <SlidersHorizontal size={13} aria-hidden="true" />
                <span>调整配置</span>
                {dirty && (
                  <span
                    className="experiment-dirty-dot"
                    aria-label="有未保存修改"
                  />
                )}
              </button>
              {firstStudy && (
                <button
                  type="button"
                  className="text-link experiment-anchor-result"
                  onClick={() => onResult(firstStudy)}
                >
                  查看结果 <ChevronRight size={13} aria-hidden="true" />
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* 居中宽实验配置工作台模态窗（~880px，直接挂载于 InlineWorkflow 内） */}
      {modalOpen && (
        <div
          className="experiment-modal-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeModal();
          }}
        >
          <div
            className="experiment-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby={`${rootId}-modal-title`}
          >
            {/* 1. 固定顶栏 */}
            <header className="experiment-modal-header">
              <div className="experiment-card-title">
                <span className="experiment-modality-badge">
                  {modalityLabel}
                </span>
                <h2 id={`${rootId}-modal-title`} ref={heading} tabIndex={-1}>
                  {modalityLabel} 实验配置
                </h2>
                <span
                  className={`experiment-draft-state ${
                    dirty
                      ? "is-dirty"
                      : approved
                        ? "is-confirmed"
                        : "is-pending"
                  }`}
                >
                  {dirty
                    ? "有未保存修改"
                    : approved
                      ? `已确认 · 第 ${revision} 版`
                      : `待确认 · 第 ${revision} 版`}
                </span>
              </div>
              <div className="experiment-header-actions">
                {dirty && (
                  <button
                    type="button"
                    className="experiment-reset-btn"
                    disabled={!!busy || uncertain}
                    onClick={discardChanges}
                    title="放弃未保存的改动，还原至上次草稿版本"
                  >
                    <RotateCcw size={13} aria-hidden="true" />
                    恢复默认
                  </button>
                )}
                <button
                  type="button"
                  className="icon-button experiment-modal-close"
                  aria-label="关闭实验配置"
                  onClick={closeModal}
                >
                  <X size={16} aria-hidden="true" />
                </button>
              </div>
            </header>

            {/* 可滚动工作区主体 */}
            <div className="experiment-modal-body">
              <EditContext.Provider
                value={{
                  text,
                  writeText: (key, value) => {
                    setText((old) => ({ ...old, [key]: value }));
                    setDirty(true);
                    setValidation(null);
                  },
                  error: fieldError,
                  clearText: (key) =>
                    setText((old) => {
                      const next = { ...old };
                      delete next[key];
                      return next;
                    }),
                }}
              >
                <fieldset
                  className="experiment-fieldset"
                  disabled={!!busy || uncertain}
                >
                  {/* 2. 上部紧凑「数据与观测」2 列条带 */}
                  <section
                    className="experiment-data-strip"
                    aria-label="数据与观测"
                  >
                    <div className="experiment-strip-grid">
                      {/* 左列：数据选择 */}
                      <div className="experiment-strip-col">
                        <div className="experiment-strip-label">
                          <Database size={14} aria-hidden="true" />
                          <span>
                            {isEIT ? "电极测量算例（NPZ / HDF5）" : spec.library_id === "fttt" ? "首达走时算例（HDF5）" : isCT
                              ? "投影数据"
                              : isArrayImaging
                                ? "数组数据"
                                : "声速图"}
                          </span>
                        </div>
                        {datasetKinds.length > 1 && (
                          <div
                            className="experiment-source-options"
                            role="group"
                            aria-label="选择数据集"
                          >
                            {datasetKinds.map((kind) => (
                              <button
                                type="button"
                                key={kind}
                                disabled={isCT && kind === "synthetic"}
                                aria-pressed={spec.dataset.kind === kind}
                                className={`experiment-source-chip ${spec.dataset.kind === kind ? "is-selected" : ""}`}
                                onClick={() => pickDataset(kind)}
                              >
                                <span
                                  className="selection-dot"
                                  aria-hidden="true"
                                />
                                {datasets[kind]}
                              </button>
                            ))}
                          </div>
                        )}
                        {spec.dataset.kind === "synthetic" ? (
                          <p className="experiment-source-note">
                            {isCT
                              ? "当前后端尚未接入 CT 合成数据生成，请选择已登记的 CT 投影数据。"
                              : "当前方案使用合成模体，可直接运行验证流程。"}
                          </p>
                        ) : (
                          <div className="experiment-strip-asset">
                            <Choice
                              label="数据文件"
                              value={spec.dataset.asset_id ?? ""}
                              options={[
                                {
                                  value: "",
                                  label: assets.length
                                    ? "选择已登记数据…"
                                    : "尚无已登记数据",
                                },
                                ...assets.map((asset) => ({
                                  value: asset.id,
                                  label: asset.archived ? `${asset.name}（已归档）` : asset.name,
                                })),
                              ]}
                              onChange={(asset_id) =>
                                update({
                                  dataset: { ...spec.dataset, asset_id },
                                })
                              }
                            />
                            <Disclosure
                              open={registerOpen}
                              onOpenChange={setRegisterOpen}
                              className="experiment-inline-disclosure"
                              trigger={({ open, buttonProps }) => (
                                <button
                                  {...buttonProps}
                                  className="experiment-inline-trigger"
                                >
                                  <ChevronRight
                                    size={13}
                                    className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                                    aria-hidden="true"
                                  />
                                  <span>登记数据路径</span>
                                </button>
                              )}
                            >
                              <div className="experiment-register-box">
                                <TextField
                                  label="当前工作空间路径"
                                  value={assetPath}
                                  onChange={setAssetPath}
                                  placeholder={
                                    isCT
                                      ? "/数据目录/catalog.json…"
                                      : isArrayImaging
                                        ? "/数据目录/request.json…"
                                        : "/数据目录或算例文件…"
                                  }
                                  hint={
                                    isArrayImaging
                                      ? "路径相对于任务文件解析；先在工作空间中放好任务文件与引用数组。"
                                      : "选择已授权的数据目录。"
                                  }
                                />
                                <button
                                  type="button"
                                  className="secondary experiment-register-btn"
                                  disabled={!assetPath.trim()}
                                  onClick={() =>
                                    void action("registering", async () => {
                                      const asset = await api(
                                        "/data-assets/register",
                                        "POST",
                                        {
                                          source_path: assetPath,
                                          kind: spec.dataset.kind,
                                          library_id: spec.library_id,
                                          project_id: draft.project_id,
                                          visibility: "local_sensitive",
                                        },
                                      );
                                      await controller.refreshCapabilities();
                                      update({
                                        dataset: {
                                          ...spec.dataset,
                                          asset_id: asset.id,
                                        },
                                      });
                                      setAssetPath("");
                                      setRegisterOpen(false);
                                    })
                                  }
                                >
                                  登记并选用
                                </button>
                              </div>
                            </Disclosure>
                          </div>
                        )}
                      </div>

                      {/* 右列：观测方式与物理契约 */}
                      <div className="experiment-strip-col">
                        <div className="experiment-strip-label">
                          <Waves size={14} aria-hidden="true" />
                          <span>{isUSCT ? "模拟观测" : "观测方式"}</span>
                        </div>
                        {!isUSCT ? (
                          <div className="experiment-observation-readonly">
                            <span className="experiment-static-value">
                              {workflowObservationLabel(spec)}
                            </span>
                          </div>
                        ) : (
                          <div
                            className="experiment-observation-options"
                            role="group"
                            aria-label="选择观测生成方式"
                          >
                            <button
                              type="button"
                              aria-pressed={
                                spec.observation.strategy === "surrogate_tof"
                              }
                              className={`experiment-observation-choice ${spec.observation.strategy === "surrogate_tof" ? "is-selected" : ""}`}
                              disabled={
                                spec.dataset.kind === "case" || needsFrequency
                              }
                              onClick={() =>
                                update({
                                  observation: {
                                    ...spec.observation,
                                    strategy: "surrogate_tof",
                                    domain: "features",
                                  },
                                })
                              }
                            >
                              <span
                                className="selection-dot"
                                aria-hidden="true"
                              />
                              <span>
                                <strong>ToF</strong>
                                <small>直线射线走时</small>
                              </span>
                            </button>
                            <button
                              type="button"
                              aria-pressed={
                                spec.observation.strategy === "kwave"
                              }
                              aria-describedby={`${rootId}-kwave`}
                              className={`experiment-observation-choice ${spec.observation.strategy === "kwave" ? "is-selected" : ""}`}
                              disabled={spec.dataset.kind === "case"}
                              onClick={() =>
                                update({
                                  observation: {
                                    ...spec.observation,
                                    strategy: "kwave",
                                    kwave_path:
                                      spec.observation.kwave_path ||
                                      runtime.kwave_path ||
                                      "",
                                    matlab:
                                      runtime.matlab_executable ||
                                      spec.observation.matlab,
                                  },
                                })
                              }
                            >
                              <span
                                className="selection-dot"
                                aria-hidden="true"
                              />
                              <span>
                                <strong>k-Wave</strong>
                                <small>
                                  {kwaveConfigured
                                    ? "二维声波数值仿真"
                                    : "选择并配置环境"}
                                </small>
                              </span>
                            </button>
                            {["existing", "import_pressure"].includes(
                              spec.observation.strategy,
                            ) && (
                              <span className="experiment-existing-observation">
                                {workflowObservationLabel(spec)}
                              </span>
                            )}
                          </div>
                        )}

                        {isArrayImaging && (
                          <p className="experiment-source-note experiment-contract-note">
                            {spec.library_id === "mri"
                              ? "引用 k-space、mask 与灵敏度图数组；Cartesian mask 必须与 k-space 同形，参考数组可选（仅用于独立评价）。"
                              : "已知 PSF 需声明原点、边界、gain 与 background；盲反卷积使用独立 task_type 与 kernel_shape，可提供 initial_psf，不自动归一化。"}
                          </p>
                        )}
                        {spec.dataset.kind === "case" && (
                          <p className="experiment-source-note experiment-contract-note">
                            {isCT
                              ? "请选用已登记的 CT 投影 catalog。"
                              : "读取含声速图与观测的 USCT HDF5 算例。"}
                          </p>
                        )}
                      </div>
                    </div>

                    {/* 条件性扩展：USCT 声速图导入 / OpenBreastUS 切片设置 / k-Wave 波形设置 */}
                    {spec.dataset.kind !== "synthetic" &&
                      ["property_map", "nbpslice2d", "fttt_case", "eit_case"].includes(
                        spec.dataset.kind,
                      ) && (
                        <MapImport
                          dataset={spec.dataset}
                          asset={selectedAsset}
                          environment={controller.environment}
                          projectId={draft.project_id}
                          onChange={(dataset) => update({ dataset })}
                          refresh={controller.refreshCapabilities}
                        />
                      )}

                    {spec.dataset.kind === "openbreastus" && (
                      <Disclosure
                        defaultOpen={
                          !spec.dataset.files?.length ||
                          !spec.dataset.dataset_name ||
                          !(
                            spec.dataset.source_spacing_m ||
                            spec.dataset.spacing_m
                          )
                        }
                        className="experiment-inline-disclosure"
                        trigger={({ open, buttonProps }) => (
                          <button
                            {...buttonProps}
                            className="experiment-inline-trigger"
                          >
                            <ChevronRight
                              size={13}
                              className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                              aria-hidden="true"
                            />
                            <span>切片读取设置</span>
                          </button>
                        )}
                      >
                        <div className="experiment-eval-grid">
                          <TextField
                            label="体数据文件"
                            value={(spec.dataset.files ?? []).join(", ")}
                            hint="相对路径，多个文件以逗号分隔"
                            onChange={(value) =>
                              update({
                                dataset: {
                                  ...spec.dataset,
                                  files: value
                                    .split(/[,，]/)
                                    .map((v) => v.trim())
                                    .filter(Boolean),
                                },
                              })
                            }
                          />
                          <TextField
                            label="HDF5 数据集名称"
                            value={spec.dataset.dataset_name ?? ""}
                            onChange={(dataset_name) =>
                              update({
                                dataset: { ...spec.dataset, dataset_name },
                              })
                            }
                          />
                          <NumberField
                            name="dataset.source_spacing_m"
                            label="源像素间距（dy、dx）"
                            symbol="(\Delta y, \Delta x)"
                            unit="m"
                            value={spec.dataset.source_spacing_m}
                            list
                            length={2}
                            exclusiveMin={0}
                            nullable={!!spec.dataset.spacing_m}
                            hint={
                              spec.dataset.spacing_m
                                ? `旧计划输出网格间距：${spec.dataset.spacing_m.join(", ")} m。填写源间距可切换为保持视野。`
                                : "源标定值；重采样后保持物理视野"
                            }
                            onChange={(source_spacing_m) =>
                              update({
                                dataset: {
                                  ...spec.dataset,
                                  source_spacing_m,
                                  spacing_m: null,
                                },
                              })
                            }
                          />
                          <NumberField
                            name="dataset.sample_indices"
                            label="切片索引"
                            value={spec.dataset.sample_indices}
                            list
                            integer
                            min={0}
                            onChange={(sample_indices) =>
                              update({
                                dataset: { ...spec.dataset, sample_indices },
                              })
                            }
                          />
                          <Choice
                            label="切片轴"
                            value={String(spec.dataset.sample_axis)}
                            options={[0, 1, 2].map((value) => ({
                              value: String(value),
                              label: String(value),
                            }))}
                            onChange={(value) =>
                              update({
                                dataset: {
                                  ...spec.dataset,
                                  sample_axis: Number(value),
                                },
                              })
                            }
                          />
                          <Choice
                            label="图像轴次序"
                            value={spec.dataset.image_axes}
                            options={[
                              { value: "yx", label: "y, x" },
                              { value: "xy", label: "x, y" },
                            ]}
                            onChange={(image_axes) =>
                              update({
                                dataset: { ...spec.dataset, image_axes },
                              })
                            }
                          />
                          <Choice
                            label="源文件声速单位"
                            value={spec.dataset.sound_speed_units}
                            options={[
                              { value: "m/s", label: "m/s" },
                              { value: "km/s", label: "km/s" },
                            ]}
                            onChange={(sound_speed_units) =>
                              update({
                                dataset: {
                                  ...spec.dataset,
                                  sound_speed_units,
                                },
                              })
                            }
                          />
                        </div>
                      </Disclosure>
                    )}

                    {isUSCT && spec.observation.strategy === "kwave" && (
                      <Disclosure
                        defaultOpen={!kwaveConfigured}
                        className="experiment-inline-disclosure"
                        trigger={({ open, buttonProps }) => (
                          <button
                            {...buttonProps}
                            id={`${rootId}-kwave`}
                            className="experiment-inline-trigger"
                          >
                            <ChevronRight
                              size={13}
                              className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                              aria-hidden="true"
                            />
                            <span>波形观测设置</span>
                          </button>
                        )}
                      >
                        <div className="experiment-eval-grid">
                          <TextField
                            label="MATLAB 可执行文件"
                            value={spec.observation.matlab}
                            onChange={(matlab) =>
                              update({
                                observation: { ...spec.observation, matlab },
                              })
                            }
                          />
                          <TextField
                            label="k-Wave 目录"
                            value={spec.observation.kwave_path}
                            onChange={(kwave_path) =>
                              update({
                                observation: {
                                  ...spec.observation,
                                  kwave_path,
                                },
                              })
                            }
                          />
                          <Choice
                            label="波传播计算设备"
                            value={spec.observation.kwave_backend}
                            options={[
                              { value: "cpu", label: "CPU" },
                              { value: "gpu", label: "GPU" },
                            ]}
                            onChange={(kwave_backend) =>
                              update({
                                observation: {
                                  ...spec.observation,
                                  kwave_backend,
                                },
                              })
                            }
                          />
                          <NumberField
                            name="observation.source_frequency_hz"
                            label="源中心频率"
                            unit="Hz"
                            value={spec.observation.source_frequency_hz}
                            min={1}
                            onChange={(source_frequency_hz) =>
                              update({
                                observation: {
                                  ...spec.observation,
                                  source_frequency_hz,
                                },
                              })
                            }
                          />
                          <NumberField
                            name="observation.maximum_frequency_hz"
                            label="模拟最高频率"
                            unit="Hz"
                            value={spec.observation.maximum_frequency_hz}
                            min={1}
                            onChange={(maximum_frequency_hz) =>
                              update({
                                observation: {
                                  ...spec.observation,
                                  maximum_frequency_hz,
                                },
                              })
                            }
                          />
                          <NumberField
                            name="observation.frequencies_hz"
                            label="提取频率"
                            unit="Hz"
                            value={spec.observation.frequencies_hz}
                            list
                            min={1}
                            onChange={(frequencies_hz) =>
                              update({
                                observation: {
                                  ...spec.observation,
                                  frequencies_hz,
                                },
                              })
                            }
                          />
                        </div>
                        <button
                          type="button"
                          className="text-link"
                          onClick={onSetup}
                        >
                          管理算法运行环境
                        </button>
                      </Disclosure>
                    )}
                  </section>

                  {/* 3. 中部多算法标签栏 + 当前算法调参工作区 */}
                  <section
                    className="experiment-algo-workbench"
                    aria-label="重建算法与参数"
                  >
                    <div
                      className="experiment-method-tabs"
                      role="tablist"
                      aria-label="重建算法列表"
                    >
                      {methods.map((method, idx) => {
                        const isActive = idx === safeMethodIndex;
                        const err = hasMethodError(idx);
                        return (
                          <div
                            key={`${idx}-${method.algorithm_id}-${method.variant ?? "default"}`}
                            className={`experiment-method-tab${isActive ? " is-active" : ""}${err ? " has-error" : ""}`}
                          >
                            <button
                              type="button"
                              role="tab"
                              id={`${rootId}-tab-${idx}`}
                              aria-selected={isActive}
                              aria-controls={`${rootId}-method-panel`}
                              className="experiment-method-tab-btn"
                              onClick={() => setActiveMethodIndex(idx)}
                            >
                              {idx === 0 && (
                                <Star
                                  size={11}
                                  className="experiment-tab-star"
                                  aria-hidden="true"
                                />
                              )}
                              <span>{formatMethodPillLabel(method)}</span>
                              {err && (
                                <span
                                  className="experiment-tab-error-dot"
                                  aria-label="该算法存在校验错误"
                                />
                              )}
                            </button>
                            {methods.length > 1 && (
                              <button
                                type="button"
                                className="experiment-tab-remove"
                                aria-label={`移除算法 ${idx + 1}`}
                                title="移除该对照算法"
                                onClick={() => removeMethod(idx)}
                              >
                                <X size={12} aria-hidden="true" />
                              </button>
                            )}
                          </div>
                        );
                      })}
                      <button
                        type="button"
                        className="experiment-add-method-tab"
                        disabled={methods.length >= 12}
                        onClick={handleAddMethod}
                      >
                        <Plus size={13} aria-hidden="true" />
                        <span>添加对照算法</span>
                      </button>
                    </div>

                    {activeMethod && (
                      <div
                        id={`${rootId}-method-panel`}
                        role="tabpanel"
                        aria-labelledby={`${rootId}-tab-${safeMethodIndex}`}
                        aria-label={`重建算法 ${safeMethodIndex + 1}`}
                        className="experiment-method-panel"
                        key={`${methodEditorEpoch}-${safeMethodIndex}-${activeMethod.algorithm_id}`}
                      >
                        {/* 第一行：AlgorithmPicker 分组可搜索选择器 + 变体分段切换 */}
                        <div className="experiment-picker-row">
                          <AlgorithmPicker
                            libraryId={spec.library_id}
                            catalog={libraryRows}
                            algorithmId={activeMethod.algorithm_id}
                            variant={activeMethod.variant}
                            disabled={!!busy || uncertain}
                            ariaLabel={`重建算法 ${safeMethodIndex + 1}`}
                            showVariantSwitcher
                            onSelect={(row) => {
                              if (!workflowMethodSupported(row)) return;
                              const nextSpec = selectWorkflowMethod(
                                spec,
                                safeMethodIndex,
                                row,
                                runtime,
                              );
                              changeMethod(
                                safeMethodIndex,
                                nextSpec.methods[safeMethodIndex],
                                nextSpec.observation,
                              );
                            }}
                          />
                        </div>

                        {/* 第二行：算法简短说明 + KaTeX 数学公式条 + 可展开调参要点 */}
                        {activeMeta && (
                          <div className="experiment-algo-meta">
                            <p className="experiment-algo-desc">
                              {activeMeta.description}
                            </p>
                            {activeMeta.formula && (
                              <div className="experiment-formula-bar">
                                <MathTex tex={activeMeta.formula} />
                              </div>
                            )}
                            {activeMeta.tuningFocus && (
                              <Disclosure
                                className="experiment-tuning-disclosure"
                                trigger={({ open, buttonProps }) => (
                                  <button
                                    {...buttonProps}
                                    className="experiment-tuning-trigger"
                                  >
                                    <ChevronRight
                                      size={13}
                                      className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                                      aria-hidden="true"
                                    />
                                    <span>调参要点</span>
                                  </button>
                                )}
                              >
                                <p className="experiment-tuning-copy">
                                  {activeMeta.tuningFocus}
                                </p>
                              </Disclosure>
                            )}
                          </div>
                        )}

                        {activeMethod.algorithm_id === "fwi_wust" &&
                          spec.observation.strategy === "kwave" && (
                            <p className="experiment-source-note">
                              计算域覆盖阵列与 PML，外圈补水并保留原像素间距。
                            </p>
                          )}
                        {activeMethod.algorithm_id === "fwi_wust" && (
                          <Disclosure
                            defaultOpen={
                              !activeMethod.runtime_root ||
                              !activeMethod.matlab_executable
                            }
                            className="experiment-inline-disclosure"
                            trigger={({ open, buttonProps }) => (
                              <button
                                {...buttonProps}
                                className="experiment-inline-trigger"
                              >
                                <ChevronRight
                                  size={13}
                                  className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                                  aria-hidden="true"
                                />
                                <span>FWI 运行时</span>
                              </button>
                            )}
                          >
                            <div className="experiment-eval-grid">
                              <TextField
                                label="WUST 目录"
                                value={activeMethod.runtime_root ?? ""}
                                onChange={(runtime_root) =>
                                  changeMethod(safeMethodIndex, {
                                    ...activeMethod,
                                    runtime_root,
                                  })
                                }
                              />
                              <TextField
                                label="MATLAB 可执行文件"
                                value={activeMethod.matlab_executable ?? ""}
                                onChange={(matlab_executable) =>
                                  changeMethod(safeMethodIndex, {
                                    ...activeMethod,
                                    matlab_executable,
                                  })
                                }
                              />
                            </div>
                          </Disclosure>
                        )}
                        {spec.library_id === "ct" &&
                          !isClosedFormMethod(
                            "ct",
                            activeMethod.algorithm_id,
                            activeCatalogRow ?? activeMethod.native_description,
                          ) && (
                            <p className="experiment-source-note">
                              优化约束使用算法原生默认值；可在参数中指定上下界。数据的公共取值范围不会自动施加为约束，空值表示不设该边界。
                            </p>
                          )}
                        {activeCatalogRow &&
                          !workflowMethodSupported(activeCatalogRow) && (
                            <p className="experiment-warning" role="status">
                              {workflowMethodBlocker(activeCatalogRow)}
                              。请选择当前部署支持的重建算法。
                            </p>
                          )}

                        {/* 第三行：计算设备 / 最大迭代步数 + 2 列核心参数网格 + 高级参数折叠 */}
                        <div className="experiment-method-controls">
                          <div className="experiment-control-tile">
                            <div className="experiment-control-tile-head">
                              <Cpu size={13} aria-hidden="true" />
                              <span>计算设备</span>
                            </div>
                            <Select
                              aria-label="计算设备"
                              value={activeMethod.device ?? "cpu"}
                              options={deviceOptions}
                              onValueChange={(device) =>
                                changeMethod(safeMethodIndex, {
                                  ...activeMethod,
                                  device,
                                })
                              }
                            />
                          </div>
                          {isClosedFormMethod(
                            spec.library_id,
                            activeMethod.algorithm_id,
                            activeCatalogRow ?? activeMethod.native_description,
                          ) ? (
                            <div className="experiment-control-tile is-note">
                              <span className="experiment-control-tile-head">
                                迭代预算
                              </span>
                              <p className="experiment-source-note">
                                {isArrayImaging
                                  ? "固定步骤方法，不设外层迭代上限；仍受运行时间预算约束。"
                                  : "解析重建，无迭代上限；仍受运行时间预算约束。"}
                              </p>
                            </div>
                          ) : (
                            <div className="experiment-control-tile">
                              <NumberField
                                name={`methods.${safeMethodIndex}.run_controls.max_iterations`}
                                label="最大迭代步数"
                                symbol="K_{\max}"
                                value={activeMethod.run_controls?.max_iterations}
                                integer
                                min={isArrayImaging || isEIT || spec.library_id === "fttt" ? 1 : 0}
                                hint="达到上限后保留可用结果"
                                onChange={(max_iterations) =>
                                  changeMethod(safeMethodIndex, {
                                    ...activeMethod,
                                    run_controls: {
                                      ...activeMethod.run_controls,
                                      max_iterations,
                                    },
                                  })
                                }
                              />
                            </div>
                          )}
                        </div>

                        <Parameters
                          key={`${activeCatalogRow?.catalog_revision ?? ""}:${activeCatalogRow?.catalog_status ?? ""}`}
                          method={activeMethod}
                          library={spec.library_id}
                          index={safeMethodIndex}
                          onChange={(value) =>
                            changeMethod(safeMethodIndex, value)
                          }
                        />
                      </div>
                    )}
                  </section>

                  {/* 4. 底部收口「评价指标与运行预算」折叠区（DOM 常驻保障 evaluation_overrides 审阅） */}
                  <Disclosure
                    open={evalOpen}
                    onOpenChange={setEvalOpen}
                    className="experiment-eval-disclosure"
                    panelClassName="experiment-eval-panel"
                    trigger={({ open, buttonProps }) => (
                      <button
                        {...buttonProps}
                        className="experiment-eval-trigger"
                      >
                        <span className="experiment-eval-trigger-left">
                          <ChevronRight
                            size={14}
                            className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                            aria-hidden="true"
                          />
                          <SlidersHorizontal size={13} aria-hidden="true" />
                          <span>评价指标与运行预算</span>
                        </span>
                        <span className="experiment-eval-summary">
                          {evalSummaryText}
                        </span>
                      </button>
                    )}
                  >
                    <div className="experiment-eval-body">
                      <div className="experiment-eval-objective">
                        <TextField
                          label="研究目标"
                          value={spec.objective ?? ""}
                          onChange={(objective) => update({ objective })}
                        />
                      </div>
                      <div className="experiment-eval-grid">
                        {isUSCT && spec.dataset.kind !== "case" && (
                          <>
                            <NumberField
                              name="dataset.shape"
                              label="重建网格"
                              symbol="N_y \times N_x"
                              value={spec.dataset.shape}
                              list
                              length={2}
                              integer
                              min={1}
                              hint="两个正整数；原生默认 32 × 32"
                              onChange={(shape) =>
                                update({
                                  dataset: { ...spec.dataset, shape },
                                })
                              }
                            />
                            <NumberField
                              name="dataset.transducers"
                              label="换能器数"
                              symbol="N_{\mathrm{tr}}"
                              value={spec.dataset.transducers}
                              integer
                              min={4}
                              hint="原生默认 16，至少 4 个"
                              onChange={(transducers) =>
                                update({
                                  dataset: { ...spec.dataset, transducers },
                                })
                              }
                            />
                          </>
                        )}
                        {isCT && (
                          <NumberField
                            name="dataset.public_image_bounds"
                            label="公共数据取值范围（可选）"
                            value={spec.dataset.public_image_bounds}
                            nullable
                            list
                            length={2}
                            hint="留空读取算例元数据；优化约束请在算法参数中单独设置"
                            onChange={(public_image_bounds) =>
                              update({
                                dataset: {
                                  ...spec.dataset,
                                  public_image_bounds,
                                },
                              })
                            }
                          />
                        )}
                        <NumberField
                          name="seeds"
                          label="随机种子"
                          value={spec.seeds}
                          list
                          integer
                          hint="多个种子以逗号分隔"
                          onChange={(seeds) => update({ seeds })}
                        />
                        {spec.library_id === "mri" && (
                          <Choice
                            label="MRI 评价表示"
                            value={spec.evaluation_mode ?? "magnitude"}
                            options={[
                              { value: "magnitude", label: "幅值 · 比较绝对值" },
                              { value: "complex", label: "复数 · 保留相位差" },
                            ]}
                            hint="不拟合尺度或对齐相位；原始复数输出始终保留。复数评价不提供 SSIM。"
                            onChange={(evaluation_mode) =>
                              update({
                                evaluation_mode,
                                ...(evaluation_mode === "complex" &&
                                spec.metric === "image.ssim"
                                  ? { metric: "image.rmse" }
                                  : {}),
                              })
                            }
                          />
                        )}
                        <Choice
                          label="评价指标"
                          value={spec.metric}
                          options={isEIT ? [{ value: "voltage.rmse", label: "电压 RMSE（V）" }] : [
                            { value: "image.rmse", label: "RMSE" },
                            { value: "image.psnr", label: "PSNR" },
                            ...(spec.evaluation_mode === "complex"
                              ? []
                              : [{ value: "image.ssim", label: "SSIM" }]),
                          ]}
                          onChange={(metric) => update({ metric })}
                        />
                        {!isEIT && <Choice
                          label="主评价区域"
                          value={spec.evaluation_region ?? "full_image"}
                          options={
                            spec.library_id === "usct"
                              ? [
                                  { value: "auto", label: "前景组织（默认）" },
                                  { value: "foreground", label: "前景组织" },
                                  { value: "full_image", label: "全图" },
                                ]
                              : [
                                  { value: "auto", label: "全图（默认）" },
                                  { value: "full_image", label: "全图" },
                                ]
                          }
                          onChange={(evaluation_region) =>
                            update({ evaluation_region })
                          }
                        />}
                        {spec.library_id === "usct" && (
                          <NumberField
                            name="water_tolerance_mps"
                            label="背景水域容差"
                            unit="m/s"
                            value={spec.water_tolerance_mps ?? 0.1}
                            min={0}
                            hint={
                              spec.dataset.kind === "case"
                                ? "参考水声速由算例元数据确定；自动模式下缺少声明时使用全图评价"
                                : `参考水声速 ${spec.dataset.reference_sound_speed_mps ?? 1500} m/s；仅排除与图像边界连通的水域`
                            }
                            onChange={(water_tolerance_mps) =>
                              update({ water_tolerance_mps })
                            }
                          />
                        )}
                        {!isEIT && <NumberField
                          name="data_range"
                          label="评价动态范围"
                          symbol="L"
                          value={spec.data_range}
                          exclusiveMin={0}
                          hint="用于固定 PSNR / SSIM 评价尺度"
                          onChange={(data_range) => update({ data_range })}
                        />}
                        <NumberField
                          name="per_run_seconds"
                          label="单次运行上限"
                          unit="s"
                          value={spec.per_run_seconds}
                          exclusiveMin={0}
                          onChange={(per_run_seconds) =>
                            update({ per_run_seconds })
                          }
                        />
                        <NumberField
                          name="preparation_seconds"
                          label="数据准备上限"
                          unit="s"
                          value={spec.preparation_seconds}
                          exclusiveMin={0}
                          onChange={(preparation_seconds) =>
                            update({ preparation_seconds })
                          }
                        />
                        <NumberField
                          name="total_seconds"
                          label="实验总时限"
                          unit="s"
                          value={spec.total_seconds}
                          exclusiveMin={0}
                          onChange={(total_seconds) =>
                            update({ total_seconds })
                          }
                        />
                        <Choice
                          label="数据与观测复用"
                          value={spec.regeneration ?? "none"}
                          options={[
                            {
                              value: "none",
                              label: "自动复用已完成且兼容的数据与观测",
                            },
                            {
                              value: "observations",
                              label: "保留数据，重新生成观测",
                            },
                            { value: "all", label: "重新准备数据与观测" },
                          ]}
                          onChange={(regeneration) => update({ regeneration })}
                        />
                      </div>
                      <p className="experiment-source-note experiment-eval-meta">
                        {spec.comparison === "matched_model_validation"
                          ? "模型匹配验证"
                          : spec.comparison === "same_acquisition"
                            ? "同一采集条件比较"
                            : "质量与资源取舍"}{" "}
                        · {controller.environment?.display_name ?? "当前工作空间"}
                      </p>
                    </div>
                  </Disclosure>
                </fieldset>
              </EditContext.Provider>
            </div>

            {/* 5. 固定底栏：左侧实时校验与状态，右侧保存草稿 + 检查并运行 */}
            <footer className="experiment-modal-footer">
              <div
                className="experiment-modal-status"
                ref={summary}
                tabIndex={-1}
                role={error || validation?.valid === false ? "alert" : undefined}
              >
                {controller.catalogError && (
                  <p className="experiment-warning">
                    算法与数据目录读取失败。
                    <button
                      type="button"
                      className="text-link"
                      onClick={() => void controller.refreshCapabilities()}
                    >
                      重试
                    </button>
                  </p>
                )}
                {error && (
                  <p className="experiment-error">
                    <AlertCircle size={14} aria-hidden="true" />
                    <span>{error}</span>
                  </p>
                )}
                {conflict && (
                  <p className="experiment-warning">
                    草稿已有新版本。
                    <button
                      type="button"
                      className="text-link"
                      onClick={() =>
                        void action("reloading", async () => {
                          const latest = await api(
                            `/workflow-drafts/${encodeURIComponent(draft.id)}`,
                          );
                          setSpec(clone(latest));
                          setRevision(latest.revision);
                          setDirty(false);
                          setText({});
                          setErrors({});
                          setValidation(null);
                          setConflict(false);
                          controller.upsertDraft(latest);
                        })
                      }
                    >
                      载入最新版本
                    </button>
                  </p>
                )}
                {validation?.field_errors?.map((item: Json, index: number) => (
                  <p className="experiment-error" key={index}>
                    <AlertCircle size={14} aria-hidden="true" />
                    <span>
                      {item.field === "library_id"
                        ? "算法库尚未完成配置，请先检查算法库。"
                        : item.field === "dataset.asset_id"
                          ? "请选择已登记的数据文件。"
                          : `${item.field}：${item.message}`}
                    </span>
                  </p>
                ))}
                {!error &&
                  !conflict &&
                  !controller.catalogError &&
                  !validation?.field_errors?.length && (
                    <span
                      className="experiment-modal-hint"
                      aria-live="polite"
                    >
                      {Object.keys(errors).length > 0
                        ? `存在 ${Object.keys(errors).length} 处输入格式错误，请修正后保存或运行`
                        : uncertain
                          ? `正在核对 r${submittedRevision.current} 的执行记录`
                          : dirty
                            ? "有未保存修改；检查通过后将按新配置启动"
                            : approved
                              ? "已按当前版本启动实验；可调整参数后再次运行"
                              : "运行前自动检查数据、算法与资源预算"}
                    </span>
                  )}
              </div>
              <div className="experiment-modal-actions">
                {uncertain ? (
                  <button
                    type="button"
                    className="secondary"
                    disabled={!!busy}
                    onClick={() => void action("reconciling", reconcile)}
                  >
                    核对执行记录
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="secondary"
                      disabled={!!busy || conflict || !dirty}
                      onClick={() =>
                        void action("saving", async () => {
                          await save();
                        })
                      }
                    >
                      {busy === "saving" ? "正在保存…" : "保存草稿"}
                    </button>
                    <button
                      type="button"
                      className="primary"
                      disabled={!!busy || conflict}
                      onClick={() => void execute()}
                    >
                      {busy === "confirming" ? "正在检查并启动…" : "检查并运行"}
                      {!busy && <Check size={15} aria-hidden="true" />}
                    </button>
                  </>
                )}
              </div>
            </footer>
          </div>
        </div>
      )}
    </article>
  );
}

/** Retained for old integrations; intent comes from the conversation, never a second modality picker. */
export function NewExperiment({
  onClose,
}: {
  sid: string;
  persona: string;
  controller: WorkflowController;
  onCreated: (draft: Json) => void;
  onClose: () => void;
}) {
  return (
    <section className="experiment-new">
      <p>在对话中描述数据与重建目标，我会据此生成实验方案。</p>
      <button type="button" className="text-link" onClick={onClose}>
        返回对话
      </button>
    </section>
  );
}
