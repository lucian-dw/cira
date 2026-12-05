import test from "node:test";
import assert from "node:assert/strict";
import {
  parseNumericText,
  parseNumericList,
  workflowStage,
} from "../../lib/workflowState.ts";

test("native exclusive schema bounds reject both endpoints without changing a numeric buffer", () => {
  for (const input of ["0", "2", "-0.2", "2.1"])
    assert.ok(
      parseNumericText(input, { exclusiveMin: 0, exclusiveMax: 2 }).error,
    );
  assert.equal(
    parseNumericText("0.2", { exclusiveMin: 0, exclusiveMax: 2 }).value,
    0.2,
  );
  assert.equal(
    parseNumericText("1e-3", { exclusiveMin: 0, exclusiveMax: 2 }).value,
    0.001,
  );
  assert.ok(parseNumericText("1e", { exclusiveMin: 0 }).error);
});
test("positive dimensional list inputs keep exact arity and apply native bounds to every item", () => {
  assert.deepEqual(
    parseNumericList("0.1,0.2", { exclusiveMin: 0, length: 2 }).value,
    [0.1, 0.2],
  );
  assert.ok(parseNumericList("0.1,0", { exclusiveMin: 0, length: 2 }).error);
  assert.ok(parseNumericList("0.1", { exclusiveMin: 0, length: 2 }).error);
  assert.ok(parseNumericList("0.1,0.2,", { exclusiveMin: 0, length: 2 }).error);
});
test("k-Wave running substeps contribute only to the corresponding stage", () => {
  const flow = { nodes: { "kwave-0-simulate": { state: "running" } } };
  assert.equal(workflowStage(flow, "acquisition").state, "running");
  assert.equal(workflowStage(flow, "observation"), undefined);
  assert.equal(
    workflowStage(
      { nodes: { "kwave-0-extract": { state: "running" } } },
      "observation",
    ).state,
    "running",
  );
});
test("finished substeps do not fabricate aggregate completion; canonical receipts win", () => {
  assert.equal(
    workflowStage(
      { nodes: { "kwave-0-simulate": { state: "succeeded" } } },
      "acquisition",
    ),
    undefined,
  );
  assert.equal(
    workflowStage(
      {
        nodes: {
          acquisition: { state: "reused" },
          "kwave-0-simulate": { state: "running" },
        },
      },
      "acquisition",
    ).state,
    "reused",
  );
  assert.equal(workflowStage(undefined, "data"), undefined);
});
