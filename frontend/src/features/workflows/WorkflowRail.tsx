import { useState } from "react";
import { Activity, ChevronRight, SlidersHorizontal } from "lucide-react";
import type { Json } from "../../lib/api";
import type { WorkflowController } from "../../lib/useScientificWorkflows";
import { workflowAlgorithm } from "../../lib/algorithmNames";
import { workflowObservationLabel } from "../../lib/workflowSelection";
import Select from "../../components/ui/Select";
import RunCard, { workflowStatusLabels } from "./RunCard";

export const WORKFLOW_DATASET_LABELS: Record<string, string> = {
  openbreastus: "OpenBreastUS",
  nbpslice2d: "NBPSlice2D",
  case: "已有观测算例",
  property_map: "数值声速图",
  eit_case: "电极测量算例",
  fttt_case: "首达走时算例",
  ct_case: "CT 投影数据",
  mri_case: "MRI 数组任务",
  deconvolution_case: "反卷积数组任务",
  synthetic: "合成模体",
};

export function formatWorkflowMethodsLabel(spec: Json): string {
  return (spec.methods ?? [])
    .map(
      (method: Json) =>
        workflowAlgorithm(spec.library_id, method.algorithm_id, method.variant)
          .compact_label,
    )
    .join(" / ");
}

export function WorkflowRail({
  draft,
  flows,
  controller,
  onResult,
  onEdit,
  onSourceRun,
}: {
  draft?: Json;
  flows: Json[];
  controller: WorkflowController;
  onResult: (studyId: string) => void;
  onSourceRun?: (runId: string) => void;
  onEdit?: (draftId: string) => void;
}) {
  const [selectedFlowId, setSelectedFlowId] = useState<string | null>(null);
  const selected = draft
    ? flows.filter((flow) => flow.draft_id === draft.id)
    : flows;
  const revisions = [...selected].sort(
    (a, b) => (b.started ?? b.created ?? 0) - (a.started ?? a.created ?? 0),
  );
  const flow =
    revisions.find((row) => row.id === selectedFlowId) ?? revisions[0];
  if (flow)
    return (
      <div className="workflow-rail">
        {revisions.length > 1 && (
          <div className="workflow-rail-revision">
            <Select
              aria-label="执行版本"
              value={flow.id}
              onValueChange={setSelectedFlowId}
              options={revisions.map((row) => ({
                value: row.id,
                label: `第 ${row.draft_revision} 版 · ${row.paused ? "已暂停调度" : (workflowStatusLabels[row.status] ?? row.status)}`,
              }))}
            />
          </div>
        )}
        <RunCard
          key={flow.id}
          flow={flow}
          controller={controller}
          onResult={onResult}
          onSourceRun={onSourceRun}
          onDraft={(value) => onEdit?.(value.id)}
          onEditConfig={draft && onEdit ? () => onEdit(draft.id) : undefined}
        />
      </div>
    );
  return (
    <section
      className="workflow-rail workflow-rail-pending"
      aria-label="实验流程"
    >
      {draft ? (
        <div className="workflow-pending-card">
          <div className="workflow-pending-head">
            <span className="workflow-status-pill is-pending">待确认方案</span>
            <span className="workflow-pending-hint">
              {controller.loading ? "正在读取实验记录…" : "在对话中确认后启动"}
            </span>
          </div>
          <p className="workflow-pending-methods">
            {formatWorkflowMethodsLabel(draft)}
          </p>
          <p className="workflow-pending-meta">
            {WORKFLOW_DATASET_LABELS[draft.dataset?.kind] ?? draft.dataset?.kind}{" "}
            · {workflowObservationLabel(draft)}
          </p>
          {onEdit && (
            <button
              type="button"
              className="workflow-action-btn workflow-pending-btn"
              onClick={() => onEdit(draft.id)}
            >
              <SlidersHorizontal size={13} aria-hidden="true" />
              <span>返回对话配置</span>
              <ChevronRight size={13} aria-hidden="true" />
            </button>
          )}
        </div>
      ) : (
        <div className="rail-empty">
          <Activity size={18} aria-hidden="true" />
          <span>{controller.loading ? "读取中…" : "暂无实验"}</span>
        </div>
      )}
      {controller.error && (
        <p className="experiment-warning">
          实验记录暂不可读。
          <button
            type="button"
            className="text-link"
            onClick={() => void controller.refresh()}
          >
            重试
          </button>
        </p>
      )}
    </section>
  );
}
