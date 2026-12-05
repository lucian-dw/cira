import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ChevronRight, RotateCcw } from "lucide-react";
import Select, { type SelectOption } from "../../components/ui/Select";
import { Disclosure } from "../../components/ui/Disclosure";
import { api, type Json } from "../../lib/api";
import { MathTex } from "../../lib/Markdown";
import { parseNumericList, parseNumericText } from "../../lib/workflowState";
import { catalogDetailMessage } from "../../lib/imagingLibraries";

export const parameterLabels: Record<string, string> = {
  // 约束与物理边界
  min_value: "重建优化约束下界",
  max_value: "重建优化约束上界",
  sound_speed_bounds_mps: "声速边界",
  pml_m: "PML 厚度",
  initialization: "初始场构建方式",
  initial_sound_speed_mps: "背景初始均匀声速",
  initial_value: "重建场初始常值",
  nonnegative: "非负约束",
  enforce_nonnegative: "强制非负约束",
  clip: "结果幅值截断",

  // 正则化与稀疏先验
  regularization: "空间平滑正则算子",
  regularization_length_wavelengths: "波长尺度平滑长度",
  regularizer: "正则化泛函类型",
  strength: "先验正则化强度",
  reg_strength: "正则化权重系数",
  reg_weight: "正则化权重",
  lambda: "正则化系数",
  lam: "正则化系数",
  reg_lambda: "正则化权重",
  tv_weight: "全变分权重",
  tv_mode: "全变分范数形式",
  tv_num_iterations: "TV 近端内迭代上限",
  tv_iters: "TV 近端内迭代次数",
  tv_tolerance: "TV 内层收敛容差",
  tv_step: "SART 约束 TV 步长",
  tv_step_decay: "TV 步长衰减系数",
  tv_updates: "每轮 TV 梯度更新次数",
  wavelet: "小波基函数",
  wavelet_level: "小波分解层级",
  level: "小波多尺度分解层级",
  l0_weight: "L0 梯度稀疏权重",
  dcp_weight: "暗通道先验权重",
  p_norm: "超拉普拉斯范数指数",
  balance: "正则平衡因子",
  alpha: "先验形状参数",
  beta: "分裂罚参数",
  gamma: "衰减与梯度系数",
  mu: "二次项权重",
  delta: "Huber 平滑过渡阈值",
  damping: "阻尼正则系数",
  threshold: "阈值截断系数",
  rank: "低秩截断阶数",
  subspace_rank: "低秩子空间阶数",

  // 优化步长、迭代与容差
  max_iterations: "最大迭代次数",
  num_iterations: "迭代次数",
  inner_iterations: "内层迭代次数",
  outer_iterations: "外层迭代次数",
  cg_max_iterations: "内层 CG 迭代上限",
  cg_iters: "内层 CG 迭代步数",
  cg_inner: "内层 CG 迭代步数",
  cg_steps: "CG 数据一致性步数",
  cg_tolerance: "内层 CG 收敛容差",
  cg_tol: "内层 CG 收敛容差",
  admm_iters: "ADMM 迭代次数",
  admm_rho: "ADMM 罚参数",
  rho: "ADMM 增广拉格朗日罚参数",
  tau: "PDHG 原始步长",
  sigma: "σ 参数",
  step_size: "近端梯度步长",
  relaxation: "迭代松弛步长系数",
  relaxation_factor: "迭代松弛因子",
  relaxation_decay: "松弛步长衰减率",
  scale: "尺度系数",
  max_update_mps: "单步声速更新上限",
  update_ratio: "自适应更新比上限",
  tolerance: "相对收敛容差",
  tol: "求解器收敛容差",
  atol: "算子绝对容差",
  btol: "右端项相对容差",
  nll_tolerance: "似然求解容差",
  nll_max_iterations: "似然求解迭代上限",
  feasibility_tolerance: "残差可行域容差",
  power_iterations: "算子范数幂迭代步数",
  eps: "数值稳定正下界",

  // 数据保真、噪声与子集
  data_fidelity: "数据保真似然项",
  weight_source: "统计权重来源",
  robust_loss: "走时稳健损失函数",
  frequency_schedule_hz: "多尺度反演频率序列",
  noise_variance: "噪声方差估计",
  nsr: "噪信比参数",
  epsilon: "残差球约束半径",
  epsilon_source: "约束半径标定方式",
  residual_metric: "残差球度量方式",
  block_size: "投影分块大小",
  order_strategy: "子集遍历顺序",
  subset_count: "有序角度子集数",
  num_subsets: "有序角度子集数",
  n_subsets: "有序角度子集数",
  schedule_actions: "子集调度序列",

  // CT 解析与几何
  filter_type: "频域斜坡滤波器窗函数",
  filter_name: "频域斜坡滤波器",
  short_scan: "短扫描 Parker 加权",
  voxel_supersampling: "体素超采样倍率",
  variant: "算子原生变体",

  // MRI 并行成像与线圈校准
  coil_dim: "线圈维度索引",
  calib_size: "自校准区大小",
  kernel_width: "插值核宽度",
  sampling: "k-space 采样模式",

  // 反卷积 PSF 与多尺度
  kernel_shape: "PSF 卷积核尺寸",
  psf_shape: "PSF 核尺寸",
  psf_size: "PSF 核大小",
  kernel_size: "卷积核大小",
  num_scales: "多尺度金字塔层数",
  psf_reg: "PSF 正则化权重",
  kernel_reg: "卷积核正则权重",
  boundary: "卷积边界条件",

  // 深度学习与扩散模型
  steps: "采样步数",
  num_steps: "反向采样步数",
  num_inference_steps: "推理采样步数",
  ddim_steps: "DDIM 采样步数",
  guidance_scale: "测量引导权重",
  zeta: "数据一致性步长",
  eta: "随机噪声强度",
  lr: "优化学习率",
  learning_rate: "优化学习率",
  seed: "随机种子",
  sigma_min: "最小噪声水平",
  sigma_max: "最大噪声水平",
  input_channels: "输入特征通道数",
  hidden_features: "隐藏层宽度",
  hidden_layers: "隐藏层深度",
  weights: "预训练权重标识",
  image_scale: "图像缩放系数",
  image_offset: "图像偏置常数",
  lora_rank: "LoRA 低秩维度",
  lora_lr: "LoRA 学习率",
  lora_steps: "LoRA 微调步数",
};

export const parameterSymbols: Record<string, string> = {
  sound_speed_bounds_mps: "[c_{\\min}, c_{\\max}]",
  initialization: "c^{(0)}(x)",
  regularization: "\\mathcal{R}(u)",
  regularization_length_wavelengths: "\\ell_{\\mathrm{reg}} / \\lambda_w",
  max_update_mps: "\\Delta c_{\\max}",
  initial_sound_speed_mps: "c_0",
  frequency_schedule_hz: "\\{f_k\\}",
  robust_loss: "\\rho_{\\mathrm{loss}}(r)",
  relaxation: "\\omega",
  relaxation_factor: "\\omega",
  scale: "\\alpha_{\\mathrm{scale}}",
  step_size: "\\gamma",
  data_fidelity: "\\mathcal{D}(Au, b)",
  weight_source: "W",
  regularizer: "\\Psi(u)",
  strength: "\\lambda",
  reg_strength: "\\lambda",
  reg_weight: "\\lambda",
  lambda: "\\lambda",
  lam: "\\lambda",
  reg_lambda: "\\lambda",
  tv_weight: "\\lambda_{\\mathrm{TV}}",
  l0_weight: "\\lambda_0",
  dcp_weight: "\\lambda_{\\mathrm{DCP}}",
  tol: "\\varepsilon_{\\mathrm{tol}}",
  tolerance: "\\varepsilon_{\\mathrm{tol}}",
  damping: "\\beta_{\\mathrm{damp}}",
  atol: "\\varepsilon_a",
  btol: "\\varepsilon_b",
  block_size: "B_{\\mathrm{ray}}",
  order_strategy: "\\pi_{\\mathrm{sub}}",
  eps: "\\varepsilon",
  subset_count: "N_{\\mathrm{sub}}",
  num_subsets: "N_{\\mathrm{sub}}",
  n_subsets: "N_{\\mathrm{sub}}",
  initial_value: "u^{(0)}",
  power_iterations: "K_{\\mathrm{pow}}",
  tv_mode: "\\|\\nabla u\\|_{\\mathrm{TV}}",
  tv_num_iterations: "K_{\\mathrm{TV}}",
  tv_iters: "K_{\\mathrm{TV}}",
  tv_tolerance: "\\varepsilon_{\\mathrm{TV}}",
  nll_tolerance: "\\varepsilon_{\\mathrm{NLL}}",
  nll_max_iterations: "K_{\\mathrm{NLL}}",
  level: "J_{\\mathrm{wav}}",
  wavelet: "\\psi",
  wavelet_level: "J_{\\mathrm{wav}}",
  delta: "\\delta",
  rho: "\\rho",
  admm_rho: "\\rho",
  cg_max_iterations: "K_{\\mathrm{CG}}",
  cg_iters: "K_{\\mathrm{CG}}",
  cg_inner: "K_{\\mathrm{CG}}",
  cg_steps: "K_{\\mathrm{CG}}",
  cg_tolerance: "\\varepsilon_{\\mathrm{CG}}",
  cg_tol: "\\varepsilon_{\\mathrm{CG}}",
  admm_iters: "K_{\\mathrm{ADMM}}",
  inner_iterations: "K_{\\mathrm{in}}",
  outer_iterations: "K_{\\mathrm{out}}",
  max_iterations: "K_{\\max}",
  num_iterations: "K",
  tau: "\\tau",
  sigma: "\\sigma",
  epsilon: "\\epsilon",
  epsilon_source: "\\epsilon_{\\mathrm{src}}",
  residual_metric: "\\|\\cdot\\|_M",
  feasibility_tolerance: "\\varepsilon_{\\mathrm{feas}}",
  relaxation_decay: "\\eta_\\omega",
  tv_step: "\\gamma_{\\mathrm{TV}}",
  tv_step_decay: "\\eta_{\\mathrm{TV}}",
  tv_updates: "N_{\\mathrm{TV}}",
  update_ratio: "r_{\\mathrm{up}}",
  filter_type: "h_{\\mathrm{filter}}(\\xi)",
  filter_name: "h_{\\mathrm{filter}}(\\xi)",
  short_scan: "w_{\\mathrm{Parker}}",
  voxel_supersampling: "M_{\\mathrm{vox}}",
  nonnegative: "u \\ge 0",
  enforce_nonnegative: "u \\ge 0",
  noise_variance: "\\sigma_n^2",
  nsr: "\\mathrm{NSR}",
  balance: "\\beta_{\\mathrm{bal}}",
  beta: "\\beta",
  alpha: "\\alpha",
  gamma: "\\gamma",
  mu: "\\mu",
  p_norm: "p",
  kernel_shape: "(k_y, k_x)",
  psf_shape: "(k_y, k_x)",
  psf_size: "k_{\\mathrm{PSF}}",
  kernel_size: "k",
  num_scales: "S",
  psf_reg: "\\lambda_k",
  kernel_reg: "\\lambda_k",
  steps: "T",
  num_steps: "T",
  num_inference_steps: "T",
  ddim_steps: "T_{\\mathrm{DDIM}}",
  guidance_scale: "\\zeta",
  zeta: "\\zeta",
  eta: "\\eta",
  lr: "\\eta_{\\mathrm{lr}}",
  learning_rate: "\\eta_{\\mathrm{lr}}",
  coil_dim: "d_{\\mathrm{coil}}",
  calib_size: "N_{\\mathrm{ACS}}",
  kernel_width: "w_k",
  rank: "r",
  subspace_rank: "r",
  threshold: "\\theta",
  sigma_min: "\\sigma_{\\min}",
  sigma_max: "\\sigma_{\\max}",
  lora_rank: "r_{\\mathrm{LoRA}}",
  lora_lr: "\\eta_{\\mathrm{LoRA}}",
  lora_steps: "K_{\\mathrm{LoRA}}",
};

const eitParameterLabels: Record<string, string> = {
  mode: "反演模式", alpha: "全变分正则权重", tv_epsilon: "全变分平滑参数",
  lower: "相对电导率下界", upper: "相对电导率上界",
  ftol: "目标函数容差", gtol: "梯度容差", calibration_max_iterations: "背景校准迭代上限",
};

const nativeTitles: Record<string, string> = {
  "Standard deviation of Gaussian perturbations added to the model-space image estimate.": "模型图像扰动标准差",
  "PDHG dual step; coupled to tau and actual operator norm": "PDHG 对偶步长",
  "FBP analytic scale; None uses geometry-derived scale": "FBP 解析缩放系数",
};

const parameterGlanceSymbols: Record<string, string> = {
  reg_strength: "λ",
  reg_weight: "λ",
  lambda: "λ",
  lam: "λ",
  reg_lambda: "λ",
  strength: "λ",
  tv_weight: "λ_TV",
  l0_weight: "λ_0",
  dcp_weight: "λ_DCP",
  relaxation: "ω",
  relaxation_factor: "ω",
  step_size: "γ",
  tolerance: "ε",
  tol: "ε",
  rho: "ρ",
  tau: "τ",
  sigma: "σ",
  beta: "β",
  alpha: "α",
  mu: "μ",
  delta: "δ",
  epsilon: "ϵ",
  zeta: "ζ",
  eta: "η",
  lr: "lr",
  learning_rate: "lr",
  balance: "β",
  nsr: "NSR",
  noise_variance: "σ²",
  damping: "β_damp",
};

export function formatParameterGlance(name: string, value: unknown): string {
  const key = parameterGlanceSymbols[name] ?? parameterLabels[name] ?? name;
  const formatted = Array.isArray(value)
    ? `[${value.join(", ")}]`
    : typeof value === "boolean"
      ? value
        ? "开启"
        : "关闭"
      : String(value);
  return `${key} = ${formatted}`;
}

const valueLabels: Record<string, string> = {
  difference: "差分反演",
  absolute: "绝对反演",
  none: "无",
  identity: "单位算子",
  laplacian: "Laplacian 平滑",
  huber: "Huber",
  isotropic: "各向同性",
  anisotropic: "各向异性",
  ordered: "顺序",
  random: "随机",
  configured: "使用算例配置",
  phase_cgls: "相位 CGLS",
  scalar: "均匀初始场",
  reference: "参考背景场",
  l2: "L2 最小二乘",
  wls: "加权最小二乘",
  tv: "全变分 TV",
  tikhonov: "Tikhonov",
  h1: "H¹ 平滑",
  haar_l1: "Haar 小波 L1",
  periodic: "周期边界",
  zero: "零填充边界",
  reflect: "镜像反射边界",
  symmetric: "对称边界",
  nearest: "边缘延续",
  cartesian: "笛卡尔采样",
  noncartesian: "非笛卡尔采样",
  radial: "径向采样",
  spiral: "螺旋采样",
  ram_lak: "Ram-Lak 斜坡",
  shepp_logan: "Shepp-Logan",
  cosine: "余弦窗",
  hamming: "Hamming 窗",
  hann: "Hann 窗",
  db1: "Haar (db1)",
  db2: "db2",
  db4: "db4",
  haar: "Haar 小波",
};

const ADVANCED_PARAMETER_KEYS = new Set([
  "atol",
  "btol",
  "power_iterations",
  "tv_num_iterations",
  "tv_iters",
  "tv_tolerance",
  "nll_tolerance",
  "nll_max_iterations",
  "cg_max_iterations",
  "cg_tolerance",
  "cg_tol",
  "cg_iters",
  "cg_inner",
  "inner_iterations",
  "feasibility_tolerance",
  "eps",
  "seed",
  "voxel_supersampling",
  "relaxation_decay",
  "tv_step_decay",
  "update_ratio",
  "order_strategy",
  "initial_value",
  "image_scale",
  "image_offset",
]);

function valuesEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (a == null && b == null) return true;
  if (a == null || b == null) return false;
  return JSON.stringify(a) === JSON.stringify(b);
}

export type EditContextValue = {
  text: Record<string, string>;
  writeText: (key: string, value: string) => void;
  error: (key: string, message?: string) => void;
  clearText: (key: string) => void;
};
export const EditContext = createContext<EditContextValue>({
  text: {},
  writeText() {},
  error() {},
  clearText() {},
});

export function Field({
  label,
  symbol,
  unit,
  hint,
  compact = false,
  children,
}: {
  label: string;
  symbol?: string;
  unit?: string;
  hint?: string;
  compact?: boolean;
  children: ReactNode;
}) {
  return (
    <label
      className={`experiment-field ${compact ? "experiment-field-compact" : ""}`}
    >
      <span className="experiment-field-copy">
        <span className="experiment-field-label-row">
          <span>{label}</span>
          {symbol && <MathTex tex={symbol} />}
          {unit && <small>{unit}</small>}
        </span>
        {hint && <small className="param-tuning-hint">{hint}</small>}
      </span>
      {children}
    </label>
  );
}
export function Choice({
  label,
  symbol,
  value,
  options,
  onChange,
  hint,
  disabled,
}: {
  label: string;
  symbol?: string;
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  hint?: string;
  disabled?: boolean;
}) {
  return (
    <Field label={label} symbol={symbol} hint={hint}>
      <Select
        aria-label={label}
        value={value}
        options={options}
        onValueChange={onChange}
        disabled={disabled}
      />
    </Field>
  );
}
export function TextField({
  label,
  symbol,
  value,
  onChange,
  hint,
  placeholder,
}: {
  label: string;
  symbol?: string;
  value: string;
  onChange: (value: string) => void;
  hint?: string;
  placeholder?: string;
}) {
  return (
    <Field label={label} symbol={symbol} hint={hint}>
      <input
        name={label}
        autoComplete="off"
        spellCheck={false}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
      />
    </Field>
  );
}

type NumericInputProps = {
  id: string;
  name: string;
  value: number | number[] | null | undefined;
  onChange: (value: any) => void;
  integer?: boolean;
  min?: number;
  max?: number;
  exclusiveMin?: number;
  exclusiveMax?: number;
  nullable?: boolean;
  list?: boolean;
  length?: number;
  hintId?: string;
  unit?: string;
  fullWidth?: boolean;
};

function NumericInputControl({
  id,
  name,
  value,
  onChange,
  integer,
  min,
  max,
  exclusiveMin,
  exclusiveMax,
  nullable,
  list,
  length,
  hintId,
  unit,
  fullWidth = false,
}: NumericInputProps) {
  const context = useContext(EditContext);
  const format = (v: typeof value) =>
    Array.isArray(v) ? v.join(", ") : v == null ? "" : String(v);
  const [text, setText] = useState(() => context.text[name] ?? format(value));
  const parse = (input: string) =>
    list
      ? parseNumericList(input, {
          integer,
          min,
          max,
          exclusiveMin,
          exclusiveMax,
          nullable,
          length,
        })
      : parseNumericText(input, {
          integer,
          min,
          max,
          exclusiveMin,
          exclusiveMax,
          nullable,
        });
  const parsed = parse(text);
  useEffect(() => {
    if (context.text[name] === undefined) setText(format(value));
  }, [JSON.stringify(value), context.text[name]]);
  useEffect(() => {
    context.error(name, parsed.error);
    return () => context.error(name);
  }, [name, parsed.error]);

  return (
    <>
      <div
        className={`math-param-input-wrap${fullWidth ? " is-full-width" : ""}`}
      >
        <input
          id={id}
          name={name}
          autoComplete="off"
          spellCheck={false}
          className={`math-compact-input ${list ? "math-list-input" : ""}${fullWidth ? " is-card-input" : ""}`}
          style={
            fullWidth
              ? undefined
              : {
                  width: `${Math.min(list ? 26 : 12, Math.max(list ? 14 : 7, text.length + 3))}ch`,
                }
          }
          inputMode={list ? "text" : integer ? "numeric" : "decimal"}
          type="text"
          value={text}
          placeholder={nullable ? "默认" : undefined}
          aria-invalid={!!parsed.error}
          aria-describedby={
            [hintId ?? "", parsed.error ? `${id}-error` : ""]
              .filter(Boolean)
              .join(" ") || undefined
          }
          onChange={(event) => {
            const input = event.target.value;
            setText(input);
            context.writeText(name, input);
            const next = parse(input);
            context.error(name, next.error);
            if (!next.error) onChange(next.value);
          }}
        />
        {unit && unit !== "1" && (
          <span className="math-input-unit">{unit}</span>
        )}
      </div>
      {parsed.error && (
        <span className="experiment-field-error" id={`${id}-error`}>
          {parsed.error}
        </span>
      )}
    </>
  );
}

export function NumberField({
  name,
  label,
  symbol,
  unit,
  value,
  onChange,
  integer,
  min,
  max,
  exclusiveMin,
  exclusiveMax,
  nullable,
  list,
  length,
  hint,
}: {
  name: string;
  label: string;
  symbol?: string;
  unit?: string;
  value: number | number[] | null | undefined;
  onChange: (value: any) => void;
  integer?: boolean;
  min?: number;
  max?: number;
  exclusiveMin?: number;
  exclusiveMax?: number;
  nullable?: boolean;
  list?: boolean;
  length?: number;
  hint?: string;
  presets?: { label: string; value: number | number[] }[];
}) {
  const id = useId();
  return (
    <div className="math-param-card">
      <div className="math-param-copy">
        <label htmlFor={id} className="math-param-label">
          {label}
          {symbol && <MathTex tex={symbol} />}
        </label>
        {hint && (
          <small className="math-param-effect" id={`${id}-hint`}>
            {hint}
          </small>
        )}
      </div>
      <NumericInputControl
        id={id}
        name={name}
        value={value}
        onChange={onChange}
        integer={integer}
        min={min}
        max={max}
        exclusiveMin={exclusiveMin}
        exclusiveMax={exclusiveMax}
        nullable={nullable}
        list={list}
        length={length}
        hintId={hint ? `${id}-hint` : undefined}
        unit={unit}
      />
    </div>
  );
}

function JsonParameter({
  name,
  value,
  onChange,
}: {
  name: string;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const context = useContext(EditContext);
  const [text, setText] = useState(
    () => context.text[name] ?? JSON.stringify(value ?? null),
  );
  const [error, setError] = useState("");
  useEffect(() => {
    if (context.text[name] === undefined) {
      setText(JSON.stringify(value ?? null));
    }
  }, [JSON.stringify(value), context.text[name]]);
  useEffect(() => {
    let message = "";
    try {
      JSON.parse(text);
    } catch {
      message = "请输入完整的 JSON 参数值。";
    }
    setError(message);
    context.error(name, message);
    return () => context.error(name);
  }, [name, text]);
  return (
    <>
      <textarea
        name={name}
        aria-label={name}
        className="param-json-input"
        value={text}
        rows={2}
        spellCheck={false}
        aria-invalid={!!error}
        onChange={(event) => {
          setText(event.target.value);
          context.writeText(name, event.target.value);
          try {
            const next = JSON.parse(event.target.value);
            setError("");
            context.error(name);
            onChange(next);
          } catch {
            const message = "请输入完整的 JSON 参数值。";
            setError(message);
            context.error(name, message);
          }
        }}
      />
      {error && <span className="experiment-field-error">{error}</span>}
    </>
  );
}

/** Bounds and defaults are taken verbatim from the selected native algorithm schema. */
function schemaHint(schema: Json, defaultValue: unknown) {
  const parts: string[] = [];
  if (defaultValue != null) {
    const formatted = Array.isArray(defaultValue)
      ? defaultValue.join(", ")
      : typeof defaultValue === "boolean"
        ? defaultValue
          ? "开启"
          : "关闭"
        : valueLabels[String(defaultValue)] ?? String(defaultValue);
    parts.push(`默认 ${formatted}`);
  }
  const lower = schema.exclusiveMinimum ?? schema.minimum;
  const upper = schema.exclusiveMaximum ?? schema.maximum;
  if (lower != null && upper != null)
    parts.push(
      `${lower} ${schema.exclusiveMinimum != null ? "<" : "≤"} x ${schema.exclusiveMaximum != null ? "<" : "≤"} ${upper}`,
    );
  else if (lower != null)
    parts.push(`${schema.exclusiveMinimum != null ? ">" : "≥"} ${lower}`);
  else if (upper != null)
    parts.push(`${schema.exclusiveMaximum != null ? "<" : "≤"} ${upper}`);
  if (schema.type === "integer") parts.push("整数");
  if (defaultValue == null) parts.push("留空使用原生默认");
  return parts.join(" · ");
}

function ParameterCard({
  name,
  raw,
  method,
  description,
  index,
  onChange,
}: {
  name: string;
  raw: Json;
  method: Json;
  description: Json;
  index: number;
  onChange: (method: Json) => void;
}) {
  const edit = useContext(EditContext);
  const inputId = useId();
  const alternatives = raw.anyOf ?? raw.oneOf;
  const schema = {
    ...raw,
    ...(alternatives?.find((row: Json) => row.type && row.type !== "null") ??
      {}),
  };
  const type = Array.isArray(schema.type)
    ? schema.type.find((value: string) => value !== "null")
    : schema.type;
  const nullable =
    alternatives?.some((row: Json) => row.type === "null") ||
    (Array.isArray(schema.type) && schema.type.includes("null"));
  const advanced = schema.exposure === "advanced" || schema.x_advanced === true;
  const overridden = Object.hasOwn(method.parameters ?? {}, name);
  const defaultValue =
    description?.default_parameters?.[name] ?? schema.default;
  const value = overridden ? method.parameters[name] : defaultValue;
  const isModified = overridden && !valuesEqual(value, defaultValue);
  const path = `methods.${index}.parameters.${name}`;
  const nativeDescription = String(schema.description ?? "");
  const brief = nativeDescription.split(/[。（\n]/, 1)[0].trim();
  const title = (method.algorithm_id === "lbfgsb_tv" ? eitParameterLabels[name] : undefined) ?? nativeTitles[nativeDescription] ??
    (/[\u4e00-\u9fff]/.test(brief) && brief.length <= 30 ? brief : undefined) ??
    parameterLabels[name] ?? schema.title ?? name;
  const symbol = parameterSymbols[name];
  const required =
    (method.algorithm_id === "fwi_wust" &&
      ["pml_m", "sound_speed_bounds_mps"].includes(name)) ||
    !!description?.config_schema?.required?.includes(name);

  const isNumericArray =
    type === "array" &&
    (schema.items?.type === "number" ||
      schema.items?.type === "integer" ||
      schema.prefixItems?.every((item: Json) =>
        ["number", "integer"].includes(item.type),
      ) ||
      (schema.items?.type !== "array" &&
        Array.isArray(value) &&
        value.every((item) => typeof item === "number")));

  const hint = required && method.algorithm_id === "fwi_wust"
    ? "按计算域设置"
    : !schema.enum &&
        type !== "boolean" &&
        !["integer", "number", "string"].includes(type) &&
        !isNumericArray
      ? "JSON 参数"
      : schemaHint(schema, defaultValue);

  const change = (next: unknown) => {
    const parameters = { ...method.parameters };
    const origins = { ...method.origin_by_field };
    if (
      next === null &&
      !nullable &&
      !description?.config_schema?.required?.includes(name)
    ) {
      delete parameters[name];
      delete origins[name];
    } else {
      parameters[name] = next;
      origins[name] = "user_override";
    }
    onChange({
      ...method,
      parameters,
      origin_by_field: origins,
      advanced: advanced
        ? [...new Set([...(method.advanced ?? []), name])]
        : method.advanced,
    });
  };

  const reset = () => {
    edit.clearText(path);
    edit.error(path);
    const parameters = { ...method.parameters };
    const origin_by_field = { ...method.origin_by_field };
    delete parameters[name];
    delete origin_by_field[name];
    onChange({
      ...method,
      parameters,
      origin_by_field,
      advanced: (method.advanced ?? []).filter((key: string) => key !== name),
    });
  };

  const usesHtmlLabel =
    type === "boolean" ||
    ["integer", "number", "string"].includes(type) ||
    isNumericArray;

  return (
    <div
      className={`experiment-parameter experiment-param-card${isModified ? " is-modified" : ""}`}
      data-param-name={name}
    >
      <div className="param-card-head" title={nativeDescription || undefined}>
        {usesHtmlLabel && !schema.enum ? (
          <label htmlFor={inputId} className="param-card-title">
            <span className="param-card-label-text">{title}</span>
            {symbol && <MathTex tex={symbol} />}
          </label>
        ) : (
          <span className="param-card-title">
            <span className="param-card-label-text">{title}</span>
            {symbol && <MathTex tex={symbol} />}
          </span>
        )}
        {isModified && (
          <span className="param-card-badges">
            <span className="param-modified-badge">已修改</span>
            <button
              type="button"
              className="param-reset-btn"
              onClick={reset}
              title="恢复默认"
              aria-label={`恢复默认 ${title}`}
            >
              <RotateCcw size={12} aria-hidden="true" />
            </button>
          </span>
        )}
      </div>

      <div className="param-card-control">
        {schema.enum ? (
          <Select
            aria-label={title}
            value={String(value ?? "")}
            options={schema.enum.map((item: unknown) => ({
              value: String(item),
              label: valueLabels[String(item)] ?? String(item),
            }))}
            onValueChange={(next) =>
              change(schema.enum.find((item: unknown) => String(item) === next))
            }
          />
        ) : type === "boolean" ? (
          <label className="param-bool-toggle">
            <input
              id={inputId}
              type="checkbox"
              name={path}
              checked={!!value}
              onChange={(event) => change(event.target.checked)}
            />
            <span className="param-bool-state">
              {value ? "开启" : "关闭"}
            </span>
          </label>
        ) : ["integer", "number"].includes(type) ? (
          <NumericInputControl
            id={inputId}
            name={path}
            unit={schema.units}
            hintId={hint ? `${inputId}-hint` : undefined}
            value={value}
            fullWidth
            nullable={
              !required &&
              (nullable ||
                (value == null &&
                  !description?.config_schema?.required?.includes(name)))
            }
            integer={type === "integer"}
            min={schema.minimum}
            max={schema.maximum}
            exclusiveMin={schema.exclusiveMinimum}
            exclusiveMax={schema.exclusiveMaximum}
            onChange={change}
          />
        ) : isNumericArray ? (
          <NumericInputControl
            id={inputId}
            name={path}
            unit={schema.units}
            hintId={hint ? `${inputId}-hint` : undefined}
            value={value}
            list
            fullWidth
            nullable={
              !required &&
              (nullable ||
                (value == null &&
                  !description?.config_schema?.required?.includes(name)))
            }
            integer={schema.items?.type === "integer"}
            length={
              schema.minItems === schema.maxItems ? schema.minItems : undefined
            }
            min={schema.items?.minimum}
            exclusiveMin={schema.items?.exclusiveMinimum}
            onChange={change}
          />
        ) : type === "string" ? (
          <input
            id={inputId}
            name={path}
            className="param-text-input"
            autoComplete="off"
            spellCheck={false}
            value={value ?? ""}
            aria-describedby={hint ? `${inputId}-hint` : undefined}
            onChange={(event) => change(event.target.value)}
          />
        ) : (
          <JsonParameter name={path} value={value} onChange={change} />
        )}
      </div>

      {hint && (
        <small className="param-card-hint" id={`${inputId}-hint`}>
          {hint}
        </small>
      )}
    </div>
  );
}

export function Parameters({
  method,
  library,
  index,
  onChange,
}: {
  method: Json;
  library: string;
  index: number;
  onChange: (method: Json) => void;
}) {
  const [description, setDescription] = useState<Json | null>(null);
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState("");
  const [advancedOpen, setAdvancedOpen] = useState(false);

  // Pin parameters that were already user-modified when loading this algorithm
  // so typing inside an expanded advanced section never unmounts the active input.
  const identityKey = `${library}:${method.algorithm_id}:${method.variant ?? ""}`;
  const pinnedRef = useRef<{ key: string; names: Set<string> }>({
    key: identityKey,
    names: new Set(Object.keys(method.parameters ?? {})),
  });
  if (pinnedRef.current.key !== identityKey) {
    pinnedRef.current = {
      key: identityKey,
      names: new Set(Object.keys(method.parameters ?? {})),
    };
  }

  useEffect(() => {
    const abort = new AbortController();
    setDescription(null);
    setError("");
    setAdvancedOpen(false);
    const query = new URLSearchParams({
      library_id: library,
      algorithm_id: method.algorithm_id,
      view: "configuration",
    });
    if (method.variant) query.set("variant", method.variant);
    void api("/catalog/algorithms?" + query, "GET", undefined, abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) setDescription(data);
      })
      .catch((err) => {
        if (!abort.signal.aborted) setError(String(err));
      });
    return () => abort.abort();
  }, [library, method.algorithm_id, method.variant, retry]);

  if (error)
    return (
      <p className="experiment-warning" role="status">
        参数目录暂不可读。
        <button
          type="button"
          className="text-link"
          onClick={() => setRetry((value) => value + 1)}
        >
          重试
        </button>
        <small>{error}</small>
      </p>
    );
  if (!description)
    return (
      <div className="experiment-parameter-loading" role="status">
        读取原生参数…
      </div>
    );
  const catalogMessage = catalogDetailMessage(description);
  if (catalogMessage)
    return (
      <p className="experiment-warning" role="status">
        {catalogMessage}
      </p>
    );

  const requiredSet = new Set<string>(
    description?.config_schema?.required ?? [],
  );
  if (method.algorithm_id === "fwi_wust") {
    requiredSet.add("pml_m");
    requiredSet.add("sound_speed_bounds_mps");
  }

  const fields = Object.entries(
    description?.config_schema?.properties ?? {},
  ).filter(
    ([name, raw]) =>
      (raw as Json).exposure !== "internal" && name !== "variant",
  );

  const coreFields: [string, unknown][] = [];
  const advancedFields: [string, unknown][] = [];
  for (const entry of fields) {
    const [name, raw] = entry;
    const source = raw as Json;
    const isRequired = requiredSet.has(name);
    const isPinnedModified = pinnedRef.current.names.has(name);
    const isLowFreqAdvanced =
      source.exposure === "advanced" ||
      source.x_advanced === true ||
      ADVANCED_PARAMETER_KEYS.has(name);
    if (!isRequired && !isPinnedModified && isLowFreqAdvanced) {
      advancedFields.push(entry);
    } else {
      coreFields.push(entry);
    }
  }

  const renderCard = ([name, raw]: [string, unknown]) => (
    <ParameterCard
      key={`methods.${index}.parameters.${name}`}
      name={name}
      raw={raw as Json}
      method={method}
      description={description}
      index={index}
      onChange={onChange}
    />
  );

  return (
    <div className="experiment-parameters">
      {coreFields.length > 0 && (
        <div className="experiment-param-grid">
          {coreFields.map(renderCard)}
        </div>
      )}
      {advancedFields.length > 0 && (
        <Disclosure
          open={advancedOpen}
          onOpenChange={setAdvancedOpen}
          className="experiment-advanced-disclosure"
          panelClassName="experiment-advanced-panel"
          trigger={({ open, buttonProps }) => (
            <button {...buttonProps} className="experiment-advanced-trigger">
              <ChevronRight
                size={14}
                className={`ui-disclosure-chevron${open ? " is-open" : ""}`}
                aria-hidden="true"
              />
              <span>高级参数 ({advancedFields.length})</span>
            </button>
          )}
        >
          <div className="experiment-param-grid">
            {advancedFields.map(renderCard)}
          </div>
        </Disclosure>
      )}
      {["mri", "deconvolution"].includes(library) &&
        description.controls?.native && (
          <p className="experiment-iteration-note">
            原生停止条件：
            {description.controls.native.stopping_criterion ?? "未声明"}
            {description.controls.native.iteration_parameter &&
              ` · 预算范围：${description.controls.native.iteration_scope ?? "原生迭代"}`}
          </p>
        )}
      {!!description.iteration_unit && (
        <p className="experiment-iteration-note">
          迭代单位：
          {(
            {
              full_sweep: "完整扫描",
              cgls_step: "CGLS 步",
              frequency_schedule_update: "频率序列更新",
            } as Json
          )[description.iteration_unit] ?? description.iteration_unit}
        </p>
      )}
    </div>
  );
}
