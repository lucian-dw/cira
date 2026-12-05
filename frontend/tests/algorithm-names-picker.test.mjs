import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  algorithmNames,
  formatAlgorithmTag,
  formatVariantLabel,
  variantGroupLabel,
  workflowAlgorithm,
} from "../src/lib/algorithmNames.ts";
import {
  algorithmMeta,
  scientificMethod,
} from "../src/lib/algorithmPresentation.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const indexPath = path.resolve(
  __dirname,
  "../../src/cira/resources/algorithm-index.json",
);
const packagedCatalog = JSON.parse(readFileSync(indexPath, "utf8")).algorithms;

// Build AlgorithmPicker once for DOM tests.
const { JSDOM } = require("jsdom");
const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://localhost/",
  pretendToBeVisual: true,
});
for (const name of [
  "window",
  "document",
  "HTMLElement",
  "SVGElement",
  "Node",
  "Event",
  "MouseEvent",
  "KeyboardEvent",
  "getComputedStyle",
  "MutationObserver",
]) {
  if (dom.window[name]) globalThis[name] = dom.window[name];
}
globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0);
globalThis.cancelAnimationFrame = clearTimeout;
if (!globalThis.HTMLElement.prototype.scrollIntoView) {
  globalThis.HTMLElement.prototype.scrollIntoView = () => {};
}

const React = require("react");
const {
  render,
  screen,
  fireEvent,
  within,
  cleanup,
} = require("@testing-library/react");

const cacheDir = path.join(__dirname, "../.cache/tests");
mkdirSync(cacheDir, { recursive: true });
const tempDir = mkdtempSync(path.join(cacheDir, "algo-picker-"));
require("esbuild").buildSync({
  entryPoints: {
    picker: path.join(
      __dirname,
      "../src/features/workflows/AlgorithmPicker.tsx",
    ),
    library: path.join(
      __dirname,
      "../src/features/setup/LibraryStep.tsx",
    ),
  },
  outdir: tempDir,
  outExtension: { ".js": ".cjs" },
  bundle: true,
  platform: "node",
  format: "cjs",
  jsx: "automatic",
  external: ["react", "react-dom", "react/jsx-runtime"],
  loader: { ".css": "empty" },
});
const AlgorithmPicker = require(path.join(tempDir, "picker.cjs")).default;
const LibraryStep = require(path.join(tempDir, "library.cjs")).default;

test.afterEach(cleanup);
test.after(() => {
  rmSync(tempDir, { recursive: true, force: true });
  dom.window.close();
});

test("covers all official algorithms in algorithm-index.json with unified names and zero presentation drift", () => {
  const uniquePairs = new Map();
  for (const row of packagedCatalog) {
    const key = `${row.library_id}:${row.algorithm_id}`;
    if (!uniquePairs.has(key)) uniquePairs.set(key, row);
  }
  assert.ok(uniquePairs.has("eit:lbfgsb_tv"));
  assert.ok(uniquePairs.has("fttt:inr"));
  assert.equal(algorithmNames.length, uniquePairs.size);

  for (const [, row] of uniquePairs) {
    const display = workflowAlgorithm(row.library_id, row.algorithm_id);
    assert.ok(display.short_name, `missing short_name for ${row.library_id}:${row.algorithm_id}`);
    assert.ok(display.subtitle_zh, `missing subtitle_zh for ${row.library_id}:${row.algorithm_id}`);
    assert.ok(display.group, `missing group for ${row.library_id}:${row.algorithm_id}`);
    assert.equal(
      display.label_zh,
      `${display.short_name} · ${display.subtitle_zh}`,
    );
    assert.doesNotMatch(display.label_zh, /[（）()]/, `no parentheses in ${display.label_zh}`);

    // Presentation layer stays in lockstep with algorithmNames.ts
    const meta = algorithmMeta(row.library_id, row.algorithm_id);
    assert.equal(meta.shortName, display.short_name);
    assert.equal(meta.subtitleZh, display.subtitle_zh);
    assert.equal(meta.label, display.label_zh);
    assert.equal(meta.family, display.group);
    assert.notEqual(meta.description, "查看算法说明、原生参数与运行要求。");
    assert.notEqual(meta.tuningFocus, "查看原生参数与停止条件。");

    const sci = scientificMethod(row.library_id, row.algorithm_id);
    assert.ok(sci);
    assert.equal(sci.shortName, display.short_name);
    assert.equal(sci.label, display.label_zh);
  }

  // Shared 7 solvers stay identical across CT, MRI, and Deconvolution
  for (const sharedId of [
    "cg",
    "cgls",
    "lsqr",
    "landweber",
    "fista",
    "admm",
    "pdhg",
  ]) {
    const ct = workflowAlgorithm("ct", sharedId);
    const mri = workflowAlgorithm("mri", sharedId);
    const deconv = workflowAlgorithm("deconvolution", sharedId);
    assert.equal(mri.short_name, ct.short_name);
    assert.equal(mri.subtitle_zh, ct.subtitle_zh);
    assert.equal(mri.group, ct.group);
    assert.equal(deconv.short_name, ct.short_name);
    assert.equal(deconv.subtitle_zh, ct.subtitle_zh);
    assert.equal(deconv.group, ct.group);
  }
});

test("formats variant labels, group labels, compact tags, and native unknown solvers accurately", () => {
  assert.equal(variantGroupLabel("ct"), "成像几何");
  assert.equal(variantGroupLabel("mri"), "采样轨迹");
  assert.equal(variantGroupLabel("deconvolution"), "边界条件");
  assert.equal(variantGroupLabel("usct"), "物理模型");

  assert.equal(formatVariantLabel("ct", "parallel_2d"), "平行束 2D");
  assert.equal(formatVariantLabel("ct", "fan_2d"), "扇束 2D");
  assert.equal(formatVariantLabel("ct", "parallel_3d"), "平行束 3D");
  assert.equal(formatVariantLabel("ct", "cone_3d"), "锥束 3D");
  assert.equal(formatVariantLabel("mri", "cartesian"), "Cartesian");
  assert.equal(formatVariantLabel("mri", "noncartesian"), "非 Cartesian");
  assert.equal(formatVariantLabel("deconvolution", "periodic"), "周期边界");
  assert.equal(formatVariantLabel("deconvolution", "zero"), "零边界");
  assert.equal(formatVariantLabel("deconvolution", "known_psf"), "已知 PSF");
  assert.equal(formatVariantLabel("usct", "wkb_fixed"), "WKB 固定背景");
  assert.equal(formatVariantLabel("usct", "wkb_nonlinear"), "WKB 重线性化");
  assert.equal(
    formatVariantLabel("usct", "full_green_fixed"),
    "Full-Green 固定背景",
  );
  assert.equal(
    formatVariantLabel("usct", "full_green_nonlinear"),
    "Full-Green 重线性化",
  );

  // CT stays concise in compact_label while exposing variant_label independently
  const ctFbp = workflowAlgorithm("ct", "fbp", "fan_2d");
  assert.equal(ctFbp.short_name, "FBP");
  assert.equal(ctFbp.variant_label, "扇束 2D");
  assert.equal(ctFbp.compact_label, "FBP");
  assert.equal(formatAlgorithmTag("ct", "fbp", "fan_2d"), "FBP");
  assert.equal(formatAlgorithmTag("ct", "fbp", "fan_2d", true), "FBP · 扇束 2D");

  // Multi-variant Born / MRI / Deconvolution show distinguishing variant in compact_label
  assert.equal(
    formatAlgorithmTag("usct", "born", "wkb_nonlinear"),
    "Born · WKB 重线性化",
  );
  assert.equal(formatAlgorithmTag("usct", "born", "wkb_nonlinear", false), "Born");
  assert.equal(
    workflowAlgorithm("mri", "cg_sense", "noncartesian").compact_label,
    "CG-SENSE · 非 Cartesian",
  );
  assert.equal(
    workflowAlgorithm("deconvolution", "richardson_lucy", "zero").compact_label,
    "Richardson–Lucy · 零边界",
  );

  // Unknown native solver respects fallbackDisplayName
  const native = workflowAlgorithm(
    "mri",
    "new_solver",
    "default",
    "New native solver",
  );
  assert.equal(native.short_name, "New native solver");
  assert.equal(native.label_zh, "New native solver");
  assert.equal(native.subtitle_zh, "");
  assert.equal(native.group, "");
});

test("AlgorithmPicker deduplicates CT 65->33, supports search/keyboard navigation, and switches beam geometry", () => {
  const ctRows = packagedCatalog.filter((row) => row.library_id === "ct");
  assert.equal(ctRows.length, 65);
  const selected = [];

  render(
    React.createElement(AlgorithmPicker, {
      libraryId: "ct",
      catalog: ctRows,
      algorithmId: "fbp",
      variant: "parallel_2d",
      ariaLabel: "重建算法 1",
      onSelect: (row) => selected.push(row),
    }),
  );

  const combobox = screen.getByRole("combobox", { name: "重建算法 1" });
  assert.match(combobox.textContent, /FBP/);
  assert.match(combobox.textContent, /滤波反投影/);

  // Independent geometry segmented switcher for FBP (3 geometries)
  const switcher = screen.getByRole("group", { name: "成像几何" });
  const geoButtons = within(switcher).getAllByRole("button");
  assert.deepEqual(
    geoButtons.map((b) => b.textContent),
    ["平行束 2D", "扇束 2D", "平行束 3D"],
  );
  assert.equal(geoButtons[0].getAttribute("aria-pressed"), "true");
  fireEvent.click(geoButtons[0]);
  fireEvent.click(combobox);
  fireEvent.click(screen.getByRole("option", { selected: true }));
  assert.equal(selected.length, 0, "reselecting the current algorithm keeps its parameters");
  fireEvent.click(geoButtons[1]);
  assert.equal(selected.length, 1);
  assert.equal(selected[0].algorithm_id, "fbp");
  assert.equal(selected[0].variant, "fan_2d");

  // Open combobox -> 33 deduplicated options across 6 groups
  fireEvent.click(combobox);
  assert.equal(combobox.getAttribute("aria-expanded"), "true");
  const listbox = screen.getByRole("listbox", { name: "重建算法 1" });
  const options = within(listbox).getAllByRole("option");
  assert.equal(options.length, 33);

  // Search filtering by Chinese subtitle and short name
  const searchInput = screen.getByRole("textbox", { name: "搜索重建算法" });
  fireEvent.change(searchInput, { target: { value: "伪逆" } });
  const filtered = within(listbox).getAllByRole("option");
  assert.equal(filtered.length, 1);
  assert.match(filtered[0].textContent, /ΠGDM/);
  assert.match(filtered[0].textContent, /伪逆引导扩散/);

  // Keyboard Enter selects active filtered option and closes popover
  fireEvent.keyDown(searchInput, { key: "Enter" });
  assert.equal(selected.length, 2);
  assert.equal(selected[1].algorithm_id, "pgdm");
  assert.equal(combobox.getAttribute("aria-expanded"), "false");

  // Re-open, navigate with ArrowDown, dismiss with Escape without selecting
  fireEvent.keyDown(combobox, { key: "ArrowDown" });
  assert.equal(combobox.getAttribute("aria-expanded"), "true");
  const searchInput2 = screen.getByRole("textbox", { name: "搜索重建算法" });
  fireEvent.keyDown(searchInput2, { key: "ArrowDown" });
  fireEvent.keyDown(searchInput2, { key: "Escape" });
  assert.equal(combobox.getAttribute("aria-expanded"), "false");
  assert.equal(selected.length, 2);
});

test("AlgorithmPicker merges USCT Born 4->1 and switches between all 4 Born physical variants", () => {
  const usctRows = packagedCatalog.filter((row) => row.library_id === "usct");
  assert.equal(usctRows.length, 9);
  const selected = [];

  render(
    React.createElement(AlgorithmPicker, {
      libraryId: "usct",
      catalog: usctRows,
      algorithmId: "born",
      variant: "wkb_fixed",
      onSelect: (row) => selected.push(row),
    }),
  );

  // Born variant switcher shows all 4 physical models
  const switcher = screen.getByRole("group", { name: "物理模型" });
  const buttons = within(switcher).getAllByRole("button");
  assert.deepEqual(
    buttons.map((b) => b.textContent),
    ["WKB 固定背景", "WKB 重线性化", "Full-Green 固定背景", "Full-Green 重线性化"],
  );
  fireEvent.click(buttons[3]);
  assert.equal(selected.length, 1);
  assert.equal(selected[0].algorithm_id, "born");
  assert.equal(selected[0].variant, "full_green_nonlinear");

  // Listbox shows 6 deduplicated algorithms (Born once with 4 变体)
  fireEvent.click(screen.getByRole("combobox", { name: "重建算法" }));
  const options = screen.getAllByRole("option");
  assert.equal(options.length, 6);
  const bornOption = screen.getByRole("option", { name: /Born/ });
  assert.match(bornOption.textContent, /弱散射反演/);
  assert.match(bornOption.textContent, /4 变体/);
});

test("AlgorithmPicker marks unsupported methods aria-disabled, blocks selection, and exposes blocked variants", () => {
  const mriCatalog = [
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "cartesian",
      task_types: ["reconstruction"],
    },
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "noncartesian",
      task_types: ["reconstruction"],
      missing_dependencies: ["torchkbnufft"],
    },
    {
      library_id: "mri",
      algorithm_id: "espirit",
      variant: "cartesian",
      task_type: "calibration",
    },
    {
      library_id: "mri",
      algorithm_id: "varnet",
      variant: "cartesian",
      task_types: ["reconstruction"],
      deployment_blockers: ["Checkpoint staging unsupported"],
    },
    {
      library_id: "mri",
      algorithm_id: "new_solver",
      variant: "default",
      display_name: "New native solver",
      task_types: ["reconstruction"],
    },
  ];
  const selected = [];

  render(
    React.createElement(AlgorithmPicker, {
      libraryId: "mri",
      catalog: mriCatalog,
      algorithmId: "cg_sense",
      variant: "cartesian",
      ariaLabel: "重建算法 1",
      onSelect: (row) => selected.push(row),
    }),
  );

  // Blocked variant button is disabled and shows blocker note
  const switcher = screen.getByRole("group", { name: "采样轨迹" });
  const nonCartBtn = within(switcher).getByRole("button", {
    name: "非 Cartesian",
  });
  assert.equal(nonCartBtn.disabled, true);
  assert.match(screen.getByRole("note").textContent, /缺少 torchkbnufft/);

  fireEvent.click(screen.getByRole("combobox", { name: "重建算法 1" }));
  const espirit = screen.getByRole("option", { name: /ESPIRiT/ });
  assert.equal(espirit.getAttribute("aria-disabled"), "true");
  assert.match(espirit.textContent, /此任务类型尚未接入重建流程/);
  fireEvent.click(espirit);
  assert.equal(selected.length, 0);

  const varnet = screen.getByRole("option", { name: /VarNet/ });
  assert.equal(varnet.getAttribute("aria-disabled"), "true");
  assert.match(varnet.textContent, /Checkpoint staging unsupported/);
  fireEvent.click(varnet);
  assert.equal(selected.length, 0);

  // Native unknown solver keeps exact accessible name and is selectable
  const native = screen.getByRole("option", { name: "New native solver" });
  assert.notEqual(native.getAttribute("aria-disabled"), "true");
  fireEvent.click(native);
  assert.equal(selected.length, 1);
  assert.equal(selected[0].algorithm_id, "new_solver");
});

test("LibraryStep renders two-tier algorithm chips, merges Born 4 variants and MRI variants, and shows variant pills + dependency details", async () => {
  const usctRows = packagedCatalog.filter((row) => row.library_id === "usct");
  const sampleCatalog = [
    ...usctRows,
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "cartesian",
      family: "cg_sense",
      runnable: true,
    },
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "noncartesian",
      family: "cg_sense",
      runnable: false,
      availability: "dependency_missing",
      missing_dependencies: ["torchkbnufft"],
      python_executable: "/env/mri/bin/python",
      dependency_install_command: "/env/mri/bin/python -m pip install torchkbnufft",
    },
  ];
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        algorithms: sampleCatalog,
        bindings: [{ library_id: "ct", status: "ready" }],
        runtimes: [],
        sources: [],
        install_jobs: [],
      }),
      { headers: { "Content-Type": "application/json" } },
    );

  try {
    render(
      React.createElement(LibraryStep, {
        environment: { environment_id: "local" },
        onChange() {},
      }),
    );

    await screen.findByText("USCT 超声层析");

    // Click Born family overview tile -> opens USCT catalog on Born family with 1 deduplicated Born chip
    fireEvent.click(screen.getByRole("button", { name: /Born 散射反演/ }));
    const bornChip = screen.getByRole("button", { name: /Born.*弱散射反演.*4 变体/ });
    fireEvent.click(bornChip);
    const usctDetail = screen.getByRole("region", { name: "算法说明" });
    assert.match(usctDetail.textContent, /物理模型/);
    assert.match(usctDetail.textContent, /WKB 固定背景/);
    assert.match(usctDetail.textContent, /Full-Green 重线性化/);

    // Switch imaging-lab to MRI -> 1 deduplicated CG-SENSE chip with 2 变体 & aggregated missing dependency
    fireEvent.click(screen.getByRole("button", { name: "MRI 1" }));
    const senseChip = screen.getByRole("button", { name: /CG-SENSE.*并行成像共轭梯度.*2 变体/ });
    fireEvent.click(senseChip);
    const regions = screen.getAllByRole("region", { name: "算法说明" });
    const mriDetail = regions.find((r) => r.id === "method-detail-ct");
    assert.ok(mriDetail);
    assert.match(mriDetail.textContent, /采样轨迹/);
    assert.match(mriDetail.textContent, /Cartesian/);
    assert.match(mriDetail.textContent, /非 Cartesian/);
    assert.match(mriDetail.textContent, /非 Cartesian · 缺少 torchkbnufft/);
    assert.match(mriDetail.textContent, /pip install torchkbnufft/);
  } finally {
    globalThis.fetch = prevFetch;
  }
});
