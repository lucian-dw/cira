import test from "node:test";
import assert from "node:assert/strict";
import {
  extractDisplayMetrics,
  formatModalityLabel,
  isOpaqueVersionHash,
  isWildcardCondition,
  presentExperienceCard,
  presentReportRunRef,
  presentResultCard,
} from "../src/features/research/archivePresentation.ts";

test("filters wildcards, 40-char SHA hashes and internal keys while producing <= 4 Chinese pills", () => {
  const card = {
    card_id: "usct-observation-scale",
    topic: "先检查观测定义与空间尺度，再解释纹理恢复",
    conditions: {
      modality: "usct",
      observation_domain: "travel_time",
      physics_model: "eikonal",
      version: "71d763812811e144ad09575c582493466bc2012c",
      symptom: "model_mismatch",
      case_id: "*",
      physics_variant: "*",
      protocol_id: "*",
      partition: "*",
      algorithm: "bent_ray_gn",
      units: "m/s",
      observation_units: "s",
    },
    action: "固定拾取器与评价划分，核对单位、采样时刻和观测定义。",
    observation: "上游标定文档中，宽 Gaussian 的时延与几何模型较接近。",
    interpretation: "均匀介质标定通过，不代表复杂介质的波形峰值等于几何最早到时。",
    hypothesis: "观测泛函与前向模型不匹配可能限制小尺度纹理恢复。",
    counterexamples: ["低频 D 案例中，二阶离散没有保证每个粗网格结果更好。"],
    status: "candidate",
    version: 2,
    source_study_ids: [],
    source_session_ids: [],
  };

  const presented = presentExperienceCard(card);
  assert.equal(presented.statusLabel, "待复核");
  assert.equal(presented.statusTone, "candidate");
  assert.equal(presented.versionLabel, "v2");
  assert.ok(presented.tags.length <= 4);
  assert.deepEqual(
    presented.tags.map((tag) => tag.label),
    ["USCT", "Eikonal-GN", "走时观测", "模型失配"],
  );

  // Neither tags nor scope should ever contain wildcards or 40-char SHA hashes.
  for (const tag of presented.tags) {
    assert.notEqual(tag.label, "*");
    assert.equal(isOpaqueVersionHash(tag.label), false);
  }
  assert.equal(
    presented.scope.some((item) => item.key === "version" || item.value === "*"),
    false,
  );
  assert.deepEqual(
    presented.scope.map((item) => [item.label, item.value]),
    [
      ["成像领域", "USCT"],
      ["重建方法", "Eikonal-GN"],
      ["物理模型", "程函模型"],
      ["观测域", "走时观测"],
      ["关注现象", "模型失配"],
      ["重建量纲", "m/s"],
      ["观测单位", "s"],
    ],
  );

  assert.deepEqual(
    presented.sections.map((section) => section.label),
    ["观察记录", "研究解读", "建议动作", "研究假设", "反例与边界"],
  );
  assert.equal(presented.hasSources, false);
});

test("maps physics_model pill onto card face when algorithm is wildcard", () => {
  const card = {
    card_id: "usct-eikonal-general",
    topic: "程函模型走时核对",
    conditions: {
      modality: "usct",
      observation_domain: "travel_time",
      physics_model: "eikonal",
      algorithm: "*",
      symptom: "model_mismatch",
      version: "71d763812811e144ad09575c582493466bc2012c",
    },
    interpretation: "核对观测定义与走时基准。",
    status: "reviewed",
    version: 1,
    source_study_ids: ["study-1", "study-1"],
    source_session_ids: ["session-a"],
  };

  const presented = presentExperienceCard(card);
  assert.equal(presented.statusLabel, "已审阅");
  assert.equal(presented.statusTone, "reviewed");
  assert.deepEqual(
    presented.tags.map((tag) => tag.label),
    ["USCT", "走时观测", "程函模型", "模型失配"],
  );
  assert.equal(presented.hasSources, true);
  assert.deepEqual(presented.sourceStudyIds, ["study-1"]);
  assert.deepEqual(presented.sourceSessionIds, ["session-a"]);
});

test("handles wildcard-heavy parameter permission card cleanly", () => {
  const card = {
    card_id: "usct-parameter-permission",
    topic: "参数数值合法性与研究批准范围不同",
    conditions: {
      modality: "usct",
      observation_domain: "*",
      physics_model: "*",
      version: "71d763812811e144ad09575c582493466bc2012c",
      symptom: "parameter_admission",
      case_id: "*",
      physics_variant: "*",
      protocol_id: "*",
      partition: "*",
      algorithm: "*",
      units: "*",
      observation_units: "*",
    },
    interpretation: "模型能提出的参数是 schema 与 StudyPolicy 的交集。",
    status: "candidate",
  };

  const presented = presentExperienceCard(card);
  assert.deepEqual(
    presented.tags.map((tag) => tag.label),
    ["USCT", "参数准入"],
  );
  assert.deepEqual(
    presented.scope.map((item) => [item.label, item.value]),
    [
      ["成像领域", "USCT"],
      ["关注现象", "参数准入"],
    ],
  );
  assert.equal(presented.hasSources, false);
});

test("formats JSON-serialized L1 run observation and action narratives readably", () => {
  const card = {
    card_id: "run-123",
    topic: "usct run observation: run-123",
    conditions: {
      modality: "usct",
      algorithm: "straight_cgls",
      partition: "validation",
      project_id: "proj-internal-99",
    },
    observation: JSON.stringify({
      execution: "completed",
      evaluation: "valid",
      stop_reason: "max_iter",
      metrics: { "image.rmse": 12.3456, "image.psnr": 28.41 },
    }),
    action: JSON.stringify({ parameters: { max_iter: 40 }, seed: 7 }),
    interpretation: "一次独立评价运行记录。",
    status: "candidate",
  };

  const presented = presentExperienceCard(card);
  assert.deepEqual(
    presented.tags.map((tag) => tag.label),
    ["USCT", "CGLS", "验证集"],
  );
  // project_id must never leak into scope summary
  assert.equal(
    presented.scope.some((item) => item.key === "project_id"),
    false,
  );
  const obs = presented.sections.find((s) => s.id === "observation");
  assert.ok(obs?.content.includes("评价状态：评价有效"));
  assert.ok(obs?.content.includes("停止条件：达到迭代上限"));
  assert.ok(obs?.content.includes("RMSE 12.35"));
  const act = presented.sections.find((s) => s.id === "action");
  assert.ok(act?.content.includes("max_iter=40"));
  assert.ok(act?.content.includes("随机种子：7"));
});

test("isWildcardCondition, isOpaqueVersionHash and formatModalityLabel cover edge cases", () => {
  assert.equal(isWildcardCondition("*"), true);
  assert.equal(isWildcardCondition("  "), true);
  assert.equal(isWildcardCondition("ANY"), true);
  assert.equal(isWildcardCondition("eikonal"), false);

  assert.equal(
    isOpaqueVersionHash("71d763812811e144ad09575c582493466bc2012c"),
    true,
  );
  assert.equal(isOpaqueVersionHash("sha256:abcdef1234567890"), true);
  assert.equal(
    isOpaqueVersionHash("550e8400-e29b-41d4-a716-446655440000"),
    true,
  );
  assert.equal(isOpaqueVersionHash("v2.1.0"), false);
  assert.equal(isOpaqueVersionHash("eikonal"), false);

  assert.equal(formatModalityLabel("usct"), "USCT");
  assert.equal(formatModalityLabel("deconvolution"), "反卷积");
  assert.equal(formatModalityLabel("fake"), "MOCK");
});

test("presentResultCard omits empty metadata and prioritizes RMSE / PSNR / SSIM", () => {
  const result = presentResultCard(
    {
      run_id: "flow-abc-r1-2-run",
      study_id: "study-42",
      status: "completed",
      spec: {
        backend: "usct",
        algorithm_id: "bent_ray_gn",
        physics_variant: "eikonal_gn",
        inputs: { native_case_id: "nbp_slice_01" },
        evaluation: {
          region: "foreground",
          partition: "validation",
          units: "m/s",
        },
      },
      result: {
        evaluation_status: "valid",
        metrics: {
          "image.ssim": 0.91234,
          "image.psnr": 31.236,
          "image.rmse": 8.4567,
          "image.nan_val": Number.NaN,
        },
      },
    },
    { completed: "完成" },
  );

  assert.equal(result.title, "Eikonal-GN · 第 1 版 · 运行 2");
  assert.equal(result.domainLabel, "USCT");
  assert.equal(result.statusText, "完成");
  assert.equal(result.statusTone, "success");
  assert.equal(result.evaluationText, "评价有效");
  assert.equal(result.evaluationTone, "success");
  assert.deepEqual(
    result.metrics.map((m) => [m.label, m.formatted]),
    [
      ["RMSE", "8.457"],
      ["PSNR", "31.24"],
      ["SSIM", "0.9123"],
    ],
  );
  assert.deepEqual(result.metaItems, ["nbp_slice_01", "前景组织", "验证集", "m/s"]);
  assert.equal(result.hasSources, true);

  // When study_id is missing, hasSources must be false so no filler footer renders.
  const orphan = presentResultCard({
    run_id: "run-orphan",
    status: "failed",
    spec: { backend: "fake" },
  });
  assert.equal(orphan.domainLabel, "MOCK");
  assert.equal(orphan.hasSources, false);
  assert.equal(orphan.statusTone, "danger");
});

test("presentReportRunRef builds concise human summary for DetailSheet report cards", () => {
  const ref = presentReportRunRef(
    {
      study_id: "study-9",
      run_id: "flow-1234-r1-1-run",
      status: "completed",
      evaluation_status: "valid",
      stop_reason: "converged",
      simulated: false,
      metrics: { "image.rmse": 0.0421, "image.psnr": 27.51 },
    },
    { completed: "完成" },
  );

  assert.equal(ref.statusText, "完成");
  assert.equal(ref.statusTone, "success");
  assert.equal(ref.evaluationText, "评价有效");
  assert.equal(ref.stopReasonText, "求解器报告收敛");
  assert.equal(ref.simulated, false);
  assert.deepEqual(
    ref.metrics.map((m) => m.label),
    ["RMSE", "PSNR"],
  );

  assert.deepEqual(extractDisplayMetrics(null), []);
});
