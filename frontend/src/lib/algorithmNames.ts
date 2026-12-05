// Single source of truth for canonical algorithm names across CT (33), MRI (14),
// Deconvolution (14), and USCT (6). Discovery, schemas, and availability always come from the live API.

export type AlgorithmDisplay = {
  short_name: string;
  subtitle_zh: string;
  variant_label: string;
  compact_label: string;
  label_zh: string;
  formal_name_en: string;
  group: string;
};

export type AlgorithmNameEntry = {
  library_id: "ct" | "mri" | "deconvolution" | "usct" | "fttt" | "eit";
  algorithm_id: string;
  variant: string;
  short_name: string;
  subtitle_zh: string;
  compact_label: string;
  label_zh: string;
  formal_name_en: string;
  group: string;
};

type BaseMethodSpec = {
  algorithm_id: string;
  default_variant: string;
  short_name: string;
  subtitle_zh: string;
  formal_name_en: string;
  group: string;
};

const SHARED_SOLVERS: readonly BaseMethodSpec[] = [
  {
    algorithm_id: "cg",
    default_variant: "parallel_2d",
    short_name: "CG",
    subtitle_zh: "正规方程共轭梯度",
    formal_name_en: "Conjugate Gradient (Normal Equations)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "cgls",
    default_variant: "parallel_2d",
    short_name: "CGLS",
    subtitle_zh: "共轭梯度最小二乘",
    formal_name_en: "Conjugate Gradient Least Squares (CGLS)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "lsqr",
    default_variant: "parallel_2d",
    short_name: "LSQR",
    subtitle_zh: "双对角最小二乘",
    formal_name_en: "LSQR (Golub–Kahan Bidiagonalization)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "landweber",
    default_variant: "parallel_2d",
    short_name: "Landweber",
    subtitle_zh: "梯度下降迭代",
    formal_name_en: "Landweber Iteration",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "fista",
    default_variant: "parallel_2d",
    short_name: "FISTA",
    subtitle_zh: "复合正则近端法",
    formal_name_en: "Fast Iterative Shrinkage-Thresholding Algorithm (FISTA)",
    group: "正则化与优化",
  },
  {
    algorithm_id: "admm",
    default_variant: "parallel_2d",
    short_name: "ADMM",
    subtitle_zh: "交替方向乘子法",
    formal_name_en: "Alternating Direction Method of Multipliers (ADMM)",
    group: "正则化与优化",
  },
  {
    algorithm_id: "pdhg",
    default_variant: "parallel_2d",
    short_name: "PDHG",
    subtitle_zh: "原始对偶混合梯度",
    formal_name_en: "Primal–Dual Hybrid Gradient (PDHG)",
    group: "正则化与优化",
  },
];

const CT_ONLY_METHODS: readonly BaseMethodSpec[] = [
  {
    algorithm_id: "fbp",
    default_variant: "parallel_2d",
    short_name: "FBP",
    subtitle_zh: "滤波反投影",
    formal_name_en: "Filtered Backprojection (FBP)",
    group: "解析重建",
  },
  {
    algorithm_id: "fdk",
    default_variant: "cone_3d",
    short_name: "FDK",
    subtitle_zh: "锥束三维解析",
    formal_name_en: "Feldkamp–Davis–Kress (FDK) Cone-Beam Reconstruction",
    group: "解析重建",
  },
  {
    algorithm_id: "sirt",
    default_variant: "parallel_2d",
    short_name: "SIRT",
    subtitle_zh: "同步迭代重建",
    formal_name_en: "Simultaneous Iterative Reconstruction Technique (SIRT)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "sart",
    default_variant: "parallel_2d",
    short_name: "SART",
    subtitle_zh: "联合代数重建",
    formal_name_en: "Simultaneous Algebraic Reconstruction Technique (SART)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "os_sart",
    default_variant: "parallel_2d",
    short_name: "OS-SART",
    subtitle_zh: "有序子集代数",
    formal_name_en:
      "Ordered-Subsets Simultaneous Algebraic Reconstruction Technique (OS-SART)",
    group: "代数与最小二乘",
  },
  {
    algorithm_id: "mlem",
    default_variant: "parallel_2d",
    short_name: "MLEM",
    subtitle_zh: "最大似然统计重建",
    formal_name_en: "Maximum-Likelihood Expectation-Maximization (MLEM)",
    group: "统计重建",
  },
  {
    algorithm_id: "osem",
    default_variant: "parallel_2d",
    short_name: "OSEM",
    subtitle_zh: "子集加速统计重建",
    formal_name_en: "Ordered-Subsets Expectation-Maximization (OSEM)",
    group: "统计重建",
  },
  {
    algorithm_id: "tikhonov",
    default_variant: "parallel_2d",
    short_name: "Tikhonov",
    subtitle_zh: "二次光滑正则",
    formal_name_en: "Tikhonov-Regularized Reconstruction",
    group: "正则化与优化",
  },
  {
    algorithm_id: "tv_fista",
    default_variant: "parallel_2d",
    short_name: "TV-FISTA",
    subtitle_zh: "全变分快速近端",
    formal_name_en:
      "Total-Variation-Regularized Fast Iterative Shrinkage-Thresholding Algorithm (TV-FISTA)",
    group: "正则化与优化",
  },
  {
    algorithm_id: "constrained_pdhg",
    default_variant: "parallel_2d",
    short_name: "Constrained PDHG",
    subtitle_zh: "残差球约束全变分",
    formal_name_en:
      "Residual-Constrained Total Variation Minimization via PDHG",
    group: "约束全变分",
  },
  {
    algorithm_id: "asd_pocs_tv",
    default_variant: "parallel_2d",
    short_name: "ASD-POCS",
    subtitle_zh: "投影交替全变分",
    formal_name_en:
      "Adaptive Steepest Descent POCS Total Variation (ASD-POCS)",
    group: "约束全变分",
  },
  {
    algorithm_id: "dip",
    default_variant: "parallel_2d",
    short_name: "DIP",
    subtitle_zh: "深度图像先验",
    formal_name_en: "Deep Image Prior (DIP)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "inr",
    default_variant: "parallel_2d",
    short_name: "INR",
    subtitle_zh: "坐标隐式神经表示",
    formal_name_en: "Implicit Neural Representation (SIREN INR)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "dps",
    default_variant: "parallel_2d",
    short_name: "DPS",
    subtitle_zh: "扩散后验采样",
    formal_name_en: "Diffusion Posterior Sampling (DPS)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "budgeted_dps",
    default_variant: "parallel_2d",
    short_name: "Budgeted DPS",
    subtitle_zh: "分批子集扩散采样",
    formal_name_en: "Budgeted Source-Subset Diffusion Posterior Sampling",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "ddim_dds",
    default_variant: "parallel_2d",
    short_name: "DDIM-DDS",
    subtitle_zh: "分解扩散采样",
    formal_name_en: "Decomposed Diffusion Sampler (DDIM-DDS)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "mcg",
    default_variant: "parallel_2d",
    short_name: "MCG",
    subtitle_zh: "流形约束梯度扩散",
    formal_name_en: "Manifold-Constrained Gradient Diffusion (MCG)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "pgdm",
    default_variant: "parallel_2d",
    short_name: "ΠGDM",
    subtitle_zh: "伪逆引导扩散",
    formal_name_en: "Pseudoinverse-Guided Diffusion Model (ΠGDM)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "psld",
    default_variant: "parallel_2d",
    short_name: "PSLD",
    subtitle_zh: "潜空间后验采样",
    formal_name_en: "Posterior Sampling with Latent Diffusion (PSLD)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "resample",
    default_variant: "parallel_2d",
    short_name: "ReSample",
    subtitle_zh: "潜空间硬约束重采样",
    formal_name_en: "Hard Data Consistency Latent Diffusion (ReSample)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "diffstategrad",
    default_variant: "parallel_2d",
    short_name: "DiffStateGrad",
    subtitle_zh: "低秩状态梯度扩散",
    formal_name_en: "Low-Rank Diffusion State Gradient (DiffStateGrad)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "reddiff",
    default_variant: "parallel_2d",
    short_name: "RED-diff",
    subtitle_zh: "扩散去噪正则优化",
    formal_name_en: "Regularization by Denoising Diffusion (RED-diff)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "hybridreg",
    default_variant: "parallel_2d",
    short_name: "HybridReg",
    subtitle_zh: "相关噪声混合正则",
    formal_name_en: "Correlated-Noise Hybrid Regularization (HybridReg)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "dmplug",
    default_variant: "parallel_2d",
    short_name: "DMPlug",
    subtitle_zh: "轨迹端到端噪声优化",
    formal_name_en: "Diffusion Model Plug-and-Play Noise Optimization (DMPlug)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "pmf_dds",
    default_variant: "parallel_2d",
    short_name: "pMF-DDS",
    subtitle_zh: "MeanFlow 分解扩散",
    formal_name_en: "Pixel MeanFlow Decomposed Diffusion Sampler (pMF-DDS)",
    group: "深度学习与扩散模型",
  },
  {
    algorithm_id: "pmf_lora_dds",
    default_variant: "parallel_2d",
    short_name: "pMF-LoRA-DDS",
    subtitle_zh: "在环 LoRA 自适应扩散",
    formal_name_en:
      "In-Loop LoRA Adaptive MeanFlow Diffusion (pMF-LoRA-DDS)",
    group: "深度学习与扩散模型",
  },
];

const MRI_ONLY_METHODS: readonly BaseMethodSpec[] = [
  {
    algorithm_id: "zero_filled",
    default_variant: "cartesian",
    short_name: "Zero-Filled",
    subtitle_zh: "零填充逆傅里叶",
    formal_name_en: "Zero-Filled Inverse Fourier Reconstruction",
    group: "基线重建",
  },
  {
    algorithm_id: "cg_sense",
    default_variant: "cartesian",
    short_name: "CG-SENSE",
    subtitle_zh: "并行成像共轭梯度",
    formal_name_en: "Conjugate-Gradient SENSE (CG-SENSE)",
    group: "并行成像",
  },
  {
    algorithm_id: "grappa",
    default_variant: "cartesian",
    short_name: "GRAPPA",
    subtitle_zh: "k空间自校准插值",
    formal_name_en:
      "Generalized Autocalibrating Partially Parallel Acquisitions (GRAPPA)",
    group: "并行成像",
  },
  {
    algorithm_id: "espirit",
    default_variant: "cartesian",
    short_name: "ESPIRiT",
    subtitle_zh: "线圈灵敏度估计",
    formal_name_en: "ESPIRiT Coil Sensitivity Calibration",
    group: "线圈校准",
  },
  {
    algorithm_id: "cs_tv",
    default_variant: "cartesian",
    short_name: "CS-TV",
    subtitle_zh: "全变分压缩感知",
    formal_name_en: "Total-Variation Compressed Sensing (CS-TV)",
    group: "稀疏正则化",
  },
  {
    algorithm_id: "cs_wavelet",
    default_variant: "cartesian",
    short_name: "CS-Wavelet",
    subtitle_zh: "小波压缩感知",
    formal_name_en: "Wavelet Compressed Sensing (CS-Wavelet)",
    group: "稀疏正则化",
  },
  {
    algorithm_id: "varnet",
    default_variant: "cartesian",
    short_name: "VarNet",
    subtitle_zh: "端到端变分网络",
    formal_name_en: "End-to-End Variational Network (VarNet)",
    group: "学习型重建",
  },
];

const DECONVOLUTION_ONLY_METHODS: readonly BaseMethodSpec[] = [
  {
    algorithm_id: "wiener_hunt",
    default_variant: "periodic",
    short_name: "Wiener–Hunt",
    subtitle_zh: "频域维纳解析",
    formal_name_en: "Wiener–Hunt Frequency-Domain Deconvolution",
    group: "解析反卷积",
  },
  {
    algorithm_id: "richardson_lucy",
    default_variant: "periodic",
    short_name: "Richardson–Lucy",
    subtitle_zh: "泊松乘性迭代",
    formal_name_en: "Richardson–Lucy Poisson Deconvolution",
    group: "Poisson 反卷积",
  },
  {
    algorithm_id: "rl_tv",
    default_variant: "periodic",
    short_name: "RL-TV",
    subtitle_zh: "全变分泊松迭代",
    formal_name_en: "TV-Regularized Richardson–Lucy Deconvolution (RL-TV)",
    group: "Poisson 反卷积",
  },
  {
    algorithm_id: "tv_admm",
    default_variant: "periodic",
    short_name: "TV-ADMM",
    subtitle_zh: "全变分交替方向",
    formal_name_en: "Total-Variation ADMM Deconvolution (TV-ADMM)",
    group: "正则化反卷积",
  },
  {
    algorithm_id: "hyper_laplacian",
    default_variant: "periodic",
    short_name: "Hyper-Laplacian",
    subtitle_zh: "超拉普拉斯稀疏先验",
    formal_name_en: "Hyper-Laplacian Prior Deconvolution",
    group: "正则化反卷积",
  },
  {
    algorithm_id: "blind_dcp",
    default_variant: "periodic",
    short_name: "Blind-DCP",
    subtitle_zh: "暗通道先验盲反卷积",
    formal_name_en: "Dark-Channel Prior Blind Deconvolution (Blind-DCP)",
    group: "盲反卷积",
  },
  {
    algorithm_id: "blind_l0",
    default_variant: "periodic",
    short_name: "Blind-L0",
    subtitle_zh: "L0 梯度盲反卷积",
    formal_name_en: "Near-L0 Gradient Prior Blind Deconvolution (Blind-L0)",
    group: "盲反卷积",
  },
];

const USCT_METHODS: readonly BaseMethodSpec[] = [
  {
    algorithm_id: "straight_cgls",
    default_variant: "cgls",
    short_name: "CGLS",
    subtitle_zh: "直线射线走时",
    formal_name_en: "Straight-Ray Conjugate Gradient Least Squares (CGLS)",
    group: "直线射线走时层析",
  },
  {
    algorithm_id: "straight_sart",
    default_variant: "sart",
    short_name: "SART",
    subtitle_zh: "直线射线走时",
    formal_name_en:
      "Straight-Ray Simultaneous Algebraic Reconstruction Technique (SART)",
    group: "直线射线走时层析",
  },
  {
    algorithm_id: "straight_sirt",
    default_variant: "sirt",
    short_name: "SIRT",
    subtitle_zh: "直线射线走时",
    formal_name_en:
      "Straight-Ray Simultaneous Iterative Reconstruction Technique (SIRT)",
    group: "直线射线走时层析",
  },
  {
    algorithm_id: "bent_ray_gn",
    default_variant: "eikonal_gn",
    short_name: "Eikonal-GN",
    subtitle_zh: "弯曲射线走时",
    formal_name_en:
      "Bent-Ray Eikonal Gauss–Newton Reconstruction (Eikonal-GN)",
    group: "弯曲射线走时层析",
  },
  {
    algorithm_id: "born",
    default_variant: "wkb_fixed",
    short_name: "Born",
    subtitle_zh: "弱散射反演",
    formal_name_en: "Born Scattering Inversion",
    group: "Born 散射反演",
  },
  {
    algorithm_id: "fwi_wust",
    default_variant: "wust",
    short_name: "FWI",
    subtitle_zh: "频域全波形反演",
    formal_name_en: "Frequency-Domain Full-Waveform Inversion (FWI)",
    group: "全波形反演",
  },
];

function toEntry(
  library_id: AlgorithmNameEntry["library_id"],
  spec: BaseMethodSpec,
  defaultVariantOverride?: string,
): AlgorithmNameEntry {
  return {
    library_id,
    algorithm_id: spec.algorithm_id,
    variant: defaultVariantOverride ?? spec.default_variant,
    short_name: spec.short_name,
    subtitle_zh: spec.subtitle_zh,
    compact_label: spec.short_name,
    label_zh: `${spec.short_name} · ${spec.subtitle_zh}`,
    formal_name_en: spec.formal_name_en,
    group: spec.group,
  };
}

/** Canonical display names, scoped to each numerical backend. */
export const algorithmNames: readonly AlgorithmNameEntry[] = [
  ...CT_ONLY_METHODS.map((spec) => toEntry("ct", spec)),
  ...SHARED_SOLVERS.map((spec) => toEntry("ct", spec)),
  ...MRI_ONLY_METHODS.map((spec) => toEntry("mri", spec)),
  ...SHARED_SOLVERS.map((spec) => toEntry("mri", spec, "cartesian")),
  ...DECONVOLUTION_ONLY_METHODS.map((spec) => toEntry("deconvolution", spec)),
  ...SHARED_SOLVERS.map((spec) => toEntry("deconvolution", spec, "periodic")),
  ...CT_ONLY_METHODS.filter((s) => ["dip", "inr", "dps"].includes(s.algorithm_id))
    .map((s) => toEntry("fttt", s, s.algorithm_id)),
  toEntry("eit", { algorithm_id: "lbfgsb_tv", default_variant: "cem", short_name: "L-BFGS-B TV",
    subtitle_zh: "全变分电导率重建", formal_name_en: "Bounded L-BFGS with smoothed total variation",
    group: "有限元电导率反演" }),
  ...USCT_METHODS.map((spec) => toEntry("usct", spec)),
];

const ENTRY_BY_KEY = new Map<string, AlgorithmNameEntry>(
  algorithmNames.map((entry) => [
    `${entry.library_id}:${entry.algorithm_id}`,
    entry,
  ]),
);

const BORN_VARIANT_ENGLISH: Record<string, string> = {
  wkb_fixed: "Fixed-Background Born Inversion (WKB)",
  wkb_nonlinear: "Relinearized Born Inversion (WKB; Gauss–Newton)",
  full_green_fixed: "Fixed-Background Born Inversion (Full-Green)",
  full_green_nonlinear: "Relinearized Born Inversion (Full-Green; Gauss–Newton)",
};

const VARIANT_LABELS_BY_LIBRARY: Record<string, Record<string, string>> = {
  eit: { cem: "完整电极模型 (CEM)", continuum: "连续边界模型" },
  ct: {
    parallel_2d: "平行束 2D",
    fan_2d: "扇束 2D",
    parallel_3d: "平行束 3D",
    cone_3d: "锥束 3D",
  },
  mri: {
    cartesian: "Cartesian",
    noncartesian: "非 Cartesian",
  },
  deconvolution: {
    periodic: "周期边界",
    zero: "零边界",
    known_psf: "已知 PSF",
  },
  usct: {
    wkb_fixed: "WKB 固定背景",
    wkb_nonlinear: "WKB 重线性化",
    full_green_fixed: "Full-Green 固定背景",
    full_green_nonlinear: "Full-Green 重线性化",
    eikonal_gn: "程函 Gauss–Newton",
    wust: "频域 FWI",
    cgls: "直线射线 CGLS",
    sart: "直线射线 SART",
    sirt: "直线射线 SIRT",
  },
};

const ALL_VARIANT_LABELS: Record<string, string> = Object.assign(
  {},
  ...Object.values(VARIANT_LABELS_BY_LIBRARY),
);

const VARIANT_GROUP_LABELS: Record<string, string> = {
  ct: "成像几何",
  eit: "边界模型",
  mri: "采样轨迹",
  deconvolution: "边界条件",
  usct: "物理模型",
};

export const CANONICAL_FAMILY_ORDER: Record<string, readonly string[]> = {
  ct: [
    "解析重建",
    "代数与最小二乘",
    "统计重建",
    "正则化与优化",
    "约束全变分",
    "深度学习与扩散模型",
  ],
  mri: [
    "基线重建",
    "并行成像",
    "线圈校准",
    "稀疏正则化",
    "代数与最小二乘",
    "正则化与优化",
    "学习型重建",
  ],
  deconvolution: [
    "解析反卷积",
    "Poisson 反卷积",
    "正则化反卷积",
    "盲反卷积",
    "代数与最小二乘",
    "正则化与优化",
  ],
  usct: [
    "直线射线走时层析",
    "弯曲射线走时层析",
    "Born 散射反演",
    "全波形反演",
  ],
};

export const VARIANT_PRIORITY: Record<string, readonly string[]> = {
  ct: ["parallel_2d", "fan_2d", "parallel_3d", "cone_3d"],
  mri: ["cartesian", "noncartesian"],
  deconvolution: ["periodic", "zero", "known_psf"],
  usct: [
    "wkb_fixed",
    "wkb_nonlinear",
    "full_green_fixed",
    "full_green_nonlinear",
    "eikonal_gn",
    "wust",
    "cgls",
    "sart",
    "sirt",
  ],
};

export function formatVariantLabel(
  libraryId: string,
  variant?: string | null,
): string {
  const clean = (variant ?? "").trim();
  if (!clean || clean.toLowerCase() === "default") return "";
  const lib = (libraryId ?? "").trim().toLowerCase();
  const libMap = VARIANT_LABELS_BY_LIBRARY[lib];
  if (libMap && clean in libMap) return libMap[clean];
  return ALL_VARIANT_LABELS[clean] ?? clean;
}

export function variantGroupLabel(libraryId: string): string {
  const lib = (libraryId ?? "").trim().toLowerCase();
  return VARIANT_GROUP_LABELS[lib] ?? "变体";
}

function hasDistinguishingVariant(
  lib: string,
  algId: string,
  variantLabel: string,
): boolean {
  if (!variantLabel) return false;
  if (lib === "usct" && algId === "born") return true;
  if (lib === "mri" || lib === "deconvolution" || lib === "eit") return true;
  return false;
}

export function workflowAlgorithm(
  library: string,
  id: string,
  variant?: string | null,
  fallbackDisplayName?: string,
): AlgorithmDisplay {
  const lib = (library ?? "").trim().toLowerCase();
  const algId = (id ?? "").trim();
  const rawVariant = (variant ?? "").trim();
  const variant_label = formatVariantLabel(lib, rawVariant);

  const entry =
    ENTRY_BY_KEY.get(`${lib}:${algId}`) ??
    (!lib
      ? algorithmNames.find((row) => row.algorithm_id === algId)
      : undefined);

  if (!entry) {
    const fallback = (fallbackDisplayName ?? "").trim() || algId;
    return {
      short_name: fallback,
      subtitle_zh: "",
      variant_label,
      compact_label: fallback,
      label_zh: fallback,
      formal_name_en: fallback,
      group: "",
    };
  }

  const baseLabel = `${entry.short_name} · ${entry.subtitle_zh}`;
  const distinguishing = hasDistinguishingVariant(
    entry.library_id,
    entry.algorithm_id,
    variant_label,
  );
  const formal_name_en =
    entry.library_id === "usct" &&
    entry.algorithm_id === "born" &&
    rawVariant &&
    BORN_VARIANT_ENGLISH[rawVariant]
      ? BORN_VARIANT_ENGLISH[rawVariant]
      : entry.formal_name_en;

  return {
    short_name: entry.short_name,
    subtitle_zh: entry.subtitle_zh,
    variant_label,
    compact_label: distinguishing
      ? `${entry.short_name} · ${variant_label}`
      : entry.short_name,
    label_zh: distinguishing ? `${baseLabel} · ${variant_label}` : baseLabel,
    formal_name_en,
    group: entry.group,
  };
}

export function formatAlgorithmTag(
  libraryId: string,
  id: string,
  variant?: string | null,
  showVariant?: boolean,
): string {
  const display = workflowAlgorithm(libraryId, id, variant);
  if (showVariant === true && display.variant_label) {
    return `${display.short_name} · ${display.variant_label}`;
  }
  if (showVariant === false) {
    return display.short_name;
  }
  return display.compact_label;
}
