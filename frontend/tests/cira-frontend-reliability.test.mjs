import test from "node:test";
import assert from "node:assert/strict";
import { composerState } from "../src/lib/composerState.ts";
import { STORAGE_KEYS, readStorageJson, writeStorageJson } from "../src/lib/storageKeys.ts";
import { cleanRemoteHost } from "../src/lib/useWorkspaceLocation.ts";

test("composerState picks latest turn by started timestamp even if turns array is out of order", () => {
  const olderInterrupted = {
    turn_id: "t-old",
    session_id: "s1",
    started: 100,
    ended: 110,
    finish_reason: "interrupted",
    partial_text: "",
    steps: 1,
    provider: "deepseek",
    model: "deepseek-flash",
  };
  const newestCompleted = {
    turn_id: "t-new",
    session_id: "s1",
    started: 200,
    ended: 220,
    finish_reason: "completed",
    partial_text: "Done",
    steps: 1,
    provider: "deepseek",
    model: "deepseek-flash",
  };

  // Simulate loadOlder having placed an older interrupted turn at index 0.
  const state = composerState({
    session: { status: "idle" },
    approvals: [],
    turns: [olderInterrupted, newestCompleted],
  });
  assert.equal(state.canResume, false);
  assert.equal(state.canStopReply, false);
});

test("storageKeys reads corrupted JSON safely with fallback and uses cira.* namespace", () => {
  const store = new Map([["cira.attachments.removed.s1", "{broken-json"]]);
  const fakeStorage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => { store.set(k, v); },
  };
  assert.equal(STORAGE_KEYS.theme, "cira.theme");
  assert.deepEqual(
    readStorageJson(fakeStorage, STORAGE_KEYS.removedAttachments("s1"), []),
    [],
  );
  writeStorageJson(fakeStorage, STORAGE_KEYS.removedAttachments("s1"), ["att-1"]);
  assert.deepEqual(
    readStorageJson(fakeStorage, STORAGE_KEYS.removedAttachments("s1"), []),
    ["att-1"],
  );
});

test("cleanRemoteHost strips transport prefixes and ignores local", () => {
  assert.equal(cleanRemoteHost("local"), undefined);
  assert.equal(cleanRemoteHost("ssh:gpu-a100"), "gpu-a100");
  assert.equal(cleanRemoteHost("remote:im2"), "im2");
  assert.equal(cleanRemoteHost("  "), undefined);
});
