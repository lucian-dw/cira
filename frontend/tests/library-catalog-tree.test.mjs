import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildLibraryCatalogTree,
  formatVariantLabel,
  getModalityBranch,
  normalizeFamilyName,
  summarizeLibraryOverview,
} from "../src/features/setup/libraryCatalogTree.ts";

const __dirname = dirname(fileURLToPath(import.meta.url));
const indexPath = resolve(
  __dirname,
  "../../src/cira/resources/algorithm-index.json",
);
const packagedCatalog = JSON.parse(readFileSync(indexPath, "utf8")).algorithms;

test("groups packaged imaging-lab catalog into 3 modalities, deduplicates all variants, and uses unified two-tier names", () => {
  const tree = buildLibraryCatalogTree(packagedCatalog, "ct");
  assert.equal(tree.libraryId, "ct");
  assert.equal(tree.totalAlgorithmCount, 61);
  assert.deepEqual(
    tree.branches.map((branch) => [
      branch.id,
      branch.label,
      branch.algorithmCount,
      branch.items.length,
    ]),
    [
      ["ct", "CT", 33, 33],
      ["mri", "MRI", 14, 14],
      ["deconvolution", "反卷积", 14, 14],
    ],
  );

  const ct = getModalityBranch(tree, "ct");
  assert.ok(ct);
  assert.equal(ct.items.length, 33);
  assert.equal(ct.variantCount, 65);
  assert.deepEqual(
    ct.families.map((family) => family.name),
    [
      "解析重建",
      "代数与最小二乘",
      "统计重建",
      "正则化与优化",
      "约束全变分",
      "深度学习与扩散模型",
    ],
  );
  assert.equal(
    ct.families.reduce((sum, family) => sum + family.items.length, 0),
    33,
  );

  // Every item across all 3 imaging-lab modalities exposes shortName, subtitleZh, and clean label
  for (const branch of tree.branches) {
    for (const family of branch.families) {
      assert.doesNotMatch(
        family.name,
        /^(analytical|analytical_3d|iterative|statistical|variational|constrained_variational|deep)$/,
      );
      for (const item of family.items) {
        assert.ok(item.shortName);
        assert.ok(item.subtitleZh);
        assert.equal(item.label, `${item.shortName} · ${item.subtitleZh}`);
      }
    }
  }
});

test("groups packaged USCT catalog into 4 canonical families and merges Born 4 variants into 1 item", () => {
  const tree = buildLibraryCatalogTree(packagedCatalog, "usct");
  assert.equal(tree.libraryId, "usct");
  assert.equal(tree.totalAlgorithmCount, 6);
  assert.equal(tree.totalVariantCount, 9);

  const usct = getModalityBranch(tree, "usct");
  assert.ok(usct);
  assert.equal(usct.items.length, 6);
  assert.deepEqual(
    usct.families.map((family) => [
      family.name,
      family.items.length,
      family.variantCount,
    ]),
    [
      ["直线射线走时层析", 3, 3],
      ["弯曲射线走时层析", 1, 1],
      ["Born 散射反演", 1, 4],
      ["全波形反演", 1, 1],
    ],
  );

  const born = usct.items.find((item) => item.algorithmId === "born");
  assert.ok(born);
  assert.equal(born.shortName, "Born");
  assert.equal(born.subtitleZh, "弱散射反演");
  assert.equal(born.label, "Born · 弱散射反演");
  assert.deepEqual(born.variants, [
    "wkb_fixed",
    "wkb_nonlinear",
    "full_green_fixed",
    "full_green_nonlinear",
  ]);
  assert.deepEqual(born.variantLabels, [
    "WKB 固定背景",
    "WKB 重线性化",
    "Full-Green 固定背景",
    "Full-Green 重线性化",
  ]);

  const overview = summarizeLibraryOverview(tree);
  assert.deepEqual(
    overview.familyHighlights.map((f) => [f.name, f.itemCount, f.variantCount]),
    [
      ["直线射线走时层析", 3, 3],
      ["弯曲射线走时层析", 1, 1],
      ["Born 散射反演", 1, 4],
      ["全波形反演", 1, 1],
    ],
  );
});

test("deduplicates CT geometry variants while preserving variant labels and variant-specific blockers/dependencies", () => {
  const sample = [
    {
      library_id: "ct",
      algorithm_id: "fbp",
      variant: "fan_2d",
      family: "analytical",
      display_name: "FBP",
      deployment_blockers: ["Fan geometry calibration required"],
    },
    {
      library_id: "ct",
      algorithm_id: "fbp",
      variant: "parallel_2d",
      family: "analytical",
      display_name: "FBP",
    },
    {
      library_id: "ct",
      algorithm_id: "fbp",
      variant: "parallel_3d",
      family: "analytical",
      display_name: "FBP",
      missing_dependencies: ["astra-toolbox"],
      python_executable: "/env/ct/bin/python",
      dependency_install_command:
        "/env/ct/bin/python -m pip install astra-toolbox",
    },
  ];
  const tree = buildLibraryCatalogTree(sample, "ct");
  const ct = getModalityBranch(tree, "ct");
  assert.ok(ct);
  assert.equal(ct.items.length, 1);

  const fbp = ct.items[0];
  assert.equal(fbp.shortName, "FBP");
  assert.equal(fbp.subtitleZh, "滤波反投影");
  assert.equal(fbp.label, "FBP · 滤波反投影");
  assert.equal(fbp.family, "解析重建");
  assert.equal(fbp.variant, "parallel_2d");
  assert.deepEqual(fbp.variants, ["parallel_2d", "fan_2d", "parallel_3d"]);
  assert.deepEqual(fbp.variantLabels, ["平行束 2D", "扇束 2D", "平行束 3D"]);
  assert.equal(fbp.entry.deployment_blockers, undefined);
  assert.deepEqual(fbp.entries[1].deployment_blockers, [
    "Fan geometry calibration required",
  ]);
  assert.deepEqual(fbp.entries[2].missing_dependencies, ["astra-toolbox"]);
  assert.equal(fbp.entries[2].python_executable, "/env/ct/bin/python");
});

test("merges MRI sampling variants and deconvolution boundary variants per algorithm_id while preserving variantLabels and native names", () => {
  const sample = [
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "cartesian",
      family: "cg_sense",
    },
    {
      library_id: "mri",
      algorithm_id: "cg_sense",
      variant: "noncartesian",
      family: "cg_sense",
      missing_dependencies: ["torchkbnufft"],
    },
    {
      library_id: "mri",
      algorithm_id: "new_solver",
      variant: "cartesian",
      family: "new_solver",
      display_name: "New native solver",
    },
    {
      library_id: "deconvolution",
      algorithm_id: "richardson_lucy",
      variant: "periodic",
      family: "richardson_lucy",
    },
    {
      library_id: "deconvolution",
      algorithm_id: "richardson_lucy",
      variant: "zero",
      family: "richardson_lucy",
    },
  ];

  const tree = buildLibraryCatalogTree(sample, "ct");
  const mri = getModalityBranch(tree, "mri");
  const deconv = getModalityBranch(tree, "deconvolution");
  assert.ok(mri && deconv);

  // MRI merges cartesian & noncartesian under 1 CG-SENSE item with both variantLabels + aggregated deps
  assert.equal(mri.algorithmCount, 2);
  assert.equal(mri.items.length, 2);
  assert.equal(mri.variantCount, 3);
  assert.deepEqual(
    mri.families.map((f) => f.name),
    ["并行成像", "其他方法"],
  );
  const sense = mri.families[0].items[0];
  assert.equal(sense.shortName, "CG-SENSE");
  assert.equal(sense.subtitleZh, "并行成像共轭梯度");
  assert.equal(sense.label, "CG-SENSE · 并行成像共轭梯度");
  assert.deepEqual(sense.variantLabels, ["Cartesian", "非 Cartesian"]);
  assert.equal(sense.entry.missing_dependencies, undefined);
  assert.deepEqual(sense.entries[1].missing_dependencies, ["torchkbnufft"]);

  const nativeSolver = mri.families[1].items[0];
  assert.equal(nativeSolver.shortName, "New native solver");
  assert.equal(nativeSolver.subtitleZh, "");
  assert.equal(nativeSolver.label, "New native solver");
  assert.equal(nativeSolver.family, "其他方法");

  // Deconvolution merges periodic and zero boundaries into 1 item preserving both variantLabels
  assert.equal(deconv.algorithmCount, 1);
  assert.equal(deconv.items.length, 1);
  assert.equal(deconv.variantCount, 2);
  assert.equal(deconv.items[0].shortName, "Richardson–Lucy");
  assert.equal(deconv.items[0].subtitleZh, "泊松乘性迭代");
  assert.equal(deconv.items[0].label, "Richardson–Lucy · 泊松乘性迭代");
  assert.deepEqual(deconv.items[0].variantLabels, ["周期边界", "零边界"]);
});

test("produces accurate modality badges, family highlights, variant formatting, and empty catalog handling", () => {
  const emptyTree = buildLibraryCatalogTree([], "ct");
  assert.equal(emptyTree.totalAlgorithmCount, 0);
  assert.equal(emptyTree.totalVariantCount, 0);
  const emptyOverview = summarizeLibraryOverview(emptyTree, "ct");
  assert.deepEqual(
    emptyOverview.modalityBadges.map((b) => [b.id, b.algorithmCount]),
    [
      ["ct", 0],
      ["mri", 0],
      ["deconvolution", 0],
    ],
  );
  assert.deepEqual(emptyOverview.familyHighlights, []);

  assert.equal(formatVariantLabel("ct", "cone_3d"), "锥束 3D");
  assert.equal(formatVariantLabel("mri", "noncartesian"), "非 Cartesian");
  assert.equal(formatVariantLabel("deconvolution", "zero"), "零边界");
  assert.equal(formatVariantLabel("usct", "wkb_fixed"), "WKB 固定背景");
  assert.equal(formatVariantLabel("mri", "default"), "");
  assert.equal(
    normalizeFamilyName("ct", "unknown_x", "deep"),
    "深度学习与扩散模型",
  );
  assert.equal(
    normalizeFamilyName("mri", "custom_op", "custom_op"),
    "其他方法",
  );
  assert.equal(
    normalizeFamilyName("mri", "custom_op", "自定义正则"),
    "自定义正则",
  );
});
