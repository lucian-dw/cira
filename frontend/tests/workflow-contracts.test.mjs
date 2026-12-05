import test from "node:test";
import assert from "node:assert/strict";
import {
  proposalAnchors,
  proposalRevisionSignal,
  removeMethodFields,
  validationMatches,
  confirmedWorkflowId,
  draftPayload,
  editWorkflowSpec,
  parseNumericText,
  parseNumericList,
  metricUnit,
  isActiveWorkflow,
} from "../src/lib/workflowState.ts";
import { workflowAlgorithm } from "../src/lib/algorithmNames.ts";
import { api, ApiError } from "../src/lib/api.ts";

test("updating the same draft refreshes its revision without moving its conversation anchor", () => {
  const first = {
    tool: "propose_scientific_workflow", status: "completed", turn_id: "first", created: 1,
    result: { value: { draft_id: "draft-a", revision: 1 } },
  };
  const updated = { ...first, turn_id: "second", created: 2,
    result: { value: { draft_id: "draft-a", revision: 2 } } };
  assert.deepEqual([...proposalAnchors([first, updated])], [["draft-a", "first"]]);
  assert.notEqual(proposalRevisionSignal([first]), proposalRevisionSignal([first, updated]));
  assert.equal(proposalRevisionSignal([first, { ...updated, status: "running" }]), proposalRevisionSignal([first]));
});

test("deleting the first or middle method preserves remaining numeric and invalid edit buffers", () => {
  const buffers = {
    "methods.0.run_controls.max_iterations": "99",
    "methods.1.run_controls.max_iterations": "77",
    "methods.2.run_controls.max_iterations": "55",
    "methods.2.parameters.tol": "1e",
    "dataset.spacing_m": "0.1, 0.2",
  };
  assert.deepEqual(removeMethodFields(buffers, 0), {
    "methods.0.run_controls.max_iterations": "77",
    "methods.1.run_controls.max_iterations": "55",
    "methods.1.parameters.tol": "1e",
    "dataset.spacing_m": "0.1, 0.2",
  });
  assert.deepEqual(removeMethodFields(buffers, 1), {
    "methods.0.run_controls.max_iterations": "99",
    "methods.1.run_controls.max_iterations": "55",
    "methods.1.parameters.tol": "1e",
    "dataset.spacing_m": "0.1, 0.2",
  });
  assert.deepEqual(removeMethodFields({ "methods.2.parameters.tol": "Invalid number" }, 1), {
    "methods.1.parameters.tol": "Invalid number",
  });
});

test("only authoritative completed proposal tool results anchor drafts, once, to their originating turn", () => {
  const rows = [
    {
      tool: "propose_scientific_workflow",
      status: "running",
      turn_id: "wrong",
      created: 0,
      result: { value: { draft_id: "draft-a" } },
    },
    {
      tool: "read_file",
      status: "completed",
      turn_id: "wrong",
      created: 1,
      result: { value: { draft_id: "draft-b" } },
    },
    {
      tool: "propose_scientific_workflow",
      status: "completed",
      turn_id: "origin",
      created: 2,
      result: { value: { draft_id: "draft-a", revision: 1 } },
    },
    {
      tool: "propose_scientific_workflow",
      status: "completed",
      turn_id: "later",
      created: 3,
      result: { value: { draft_id: "draft-a" } },
    },
    {
      tool: "propose_scientific_workflow",
      status: "completed",
      turn_id: "invalid",
      created: 4,
      result: { value: { draft_id: 5 } },
    },
  ];
  assert.deepEqual([...proposalAnchors(rows)], [["draft-a", "origin"]]);
  assert.equal(
    proposalAnchors([{ text: "Run a CT experiment please" }]).size,
    0,
  );
});
test("confirmation is valid only for the saved, exact draft and revision", () => {
  const draft = { id: "draft-a", revision: 3 },
    v = { draft_id: "draft-a", revision: 3, valid: true };
  assert.equal(validationMatches(v, draft, false), true);
  assert.equal(validationMatches(v, draft, true), false);
  assert.equal(validationMatches({ ...v, revision: 2 }, draft, false), false);
  assert.equal(
    validationMatches({ ...v, draft_id: "other" }, draft, false),
    false,
  );
  assert.equal(validationMatches({ ...v, valid: false }, draft, false), false);
  assert.equal(confirmedWorkflowId("draft-abc", 3), "flow-abc-r3");
});
test("numeric buffers never silently replace empty, partial or nonfinite input with zero", () => {
  for (const value of ["", " ", "-", "1e", "Infinity", "NaN", "2foo"])
    assert.ok(parseNumericText(value).error, value);
  assert.equal(parseNumericText("1e-3").value, 0.001);
  assert.equal(parseNumericText("0").value, 0);
  assert.deepEqual(parseNumericText("", { nullable: true }), { value: null });
  assert.ok(parseNumericText("1.5", { integer: true }).error);
  assert.ok(parseNumericText("-1", { min: 0 }).error);
  assert.ok(parseNumericText("101", { max: 100 }).error);
  assert.ok(parseNumericList("1,,3").error);
  assert.ok(parseNumericList("1,2,", { integer: true }).error);
  assert.deepEqual(parseNumericList("1，2", { length: 2 }).value, [1, 2]);
  assert.ok(parseNumericList("1,2", { length: 3 }).error);
});
test("request whitelist excludes authority, results and server bookkeeping from draft saves", () => {
  assert.deepEqual(
    draftPayload({
      session_id: "s",
      objective: "goal",
      methods: [],
      revision: 9,
      authorization_ref: "fake",
      report: {},
      status: "ready",
      project_id: "p",
    }),
    { session_id: "s", objective: "goal", methods: [] },
  );
});
test("evaluation edits track explicit choices separately from automatic and legacy defaults", () => {
  const draft = {library_id:"mri", data_range:1, evaluation_mode:"magnitude", evaluation_overrides:[]};
  const selected = editWorkflowSpec(draft, {dataset:{asset_id:"new"}});
  assert.deepEqual(selected.evaluation_overrides, []);
  const edited = editWorkflowSpec(selected, {data_range:1});
  assert.deepEqual(edited.evaluation_overrides, ["data_range"]);
  assert.deepEqual(draftPayload(edited).evaluation_overrides, ["data_range"]);
  assert.deepEqual(editWorkflowSpec(edited, {evaluation_mode:"magnitude"}).evaluation_overrides,
    ["data_range", "evaluation_mode"]);
  const legacy = {...draft};
  delete legacy.evaluation_overrides;
  assert.deepEqual(editWorkflowSpec(legacy, {data_range:2}).evaluation_overrides,
    ["data_range", "evaluation_mode"]);
  assert.deepEqual(draft.evaluation_overrides, []);
});
test("cancelling remains active and metric units do not inherit USCT conventions", () => {
  assert.equal(isActiveWorkflow({ status: "cancelling" }), true);
  assert.equal(isActiveWorkflow({ status: "cancelling", paused: true }), true);
  assert.equal(isActiveWorkflow({ status: "cancelled" }), false);
  assert.equal(isActiveWorkflow({ status: "running", paused: true }), false);
  assert.equal(metricUnit("image.psnr", { units: "m/s" }), "dB");
  assert.equal(metricUnit("image.ssim", { units: "m/s" }), "无量纲");
  assert.equal(
    metricUnit("image.rmse", { metric: "image.rmse", units: "normalized" }),
    "normalized",
  );
  assert.equal(
    metricUnit("image.rmse", { metric: "other", units: "m/s" }),
    "单位待核验",
  );
});
test("HTTP helper preserves revision and mutation headers and exposes structured conflict", async () => {
  const old = globalThis.fetch;
  let sent;
  globalThis.fetch = async (url, options) => {
    sent = { url, options };
    return new Response(
      JSON.stringify({
        code: "stale_revision",
        error: "changed",
        current_revision: 4,
      }),
      { status: 409 },
    );
  };
  try {
    await assert.rejects(
      api(
        "/workflow-drafts/draft-a",
        "PATCH",
        { objective: "new" },
        undefined,
        { headers: { "If-Match": "3" } },
      ),
      (error) =>
        error instanceof ApiError &&
        error.status === 409 &&
        error.code === "stale_revision" &&
        error.details.current_revision === 4,
    );
    assert.equal(sent.options.headers["X-Research-Client"], "desktop");
    assert.equal(sent.options.headers["If-Match"], "3");
    assert.equal(sent.options.method, "PATCH");
    assert.equal(sent.url, "/api/workflow-drafts/draft-a");
  } finally {
    globalThis.fetch = old;
  }
});

test("Born presentation uses its actual variant, without inventing one for missing metadata", () => {
  assert.match(workflowAlgorithm("usct", "born", "full_green_fixed").compact_label, /Full-Green.*固定/);
  assert.equal(workflowAlgorithm("usct", "born").compact_label, "Born");
});
