import { algorithmNames, workflowAlgorithm } from "./algorithmNames.ts";

// Unified scientific presentation layer backed by algorithmNames.ts as the single
// naming source of truth. Discovery, schemas and availability remain native API contracts.
export type ScientificMethod = {
  libraryId: string;
  id: string;
  variant: string;
  shortName: string;
  subtitleZh: string;
  label: string;
  english: string;
  family: string;
};

export const scientificCatalog: ScientificMethod[] = algorithmNames.map(
  (entry) => ({
    libraryId: entry.library_id,
    id: entry.algorithm_id,
    variant: entry.variant,
    shortName: entry.short_name,
    subtitleZh: entry.subtitle_zh,
    label: entry.label_zh,
    english: entry.formal_name_en,
    family: entry.group,
  }),
);

export const scientificMethod = (
  libraryId: string,
  id: string,
  variant?: string,
): ScientificMethod | undefined => {
  const display = workflowAlgorithm(libraryId, id, variant);
  if (!display.group) return undefined;
  return {
    libraryId,
    id,
    variant: variant ?? "",
    shortName: display.short_name,
    subtitleZh: display.subtitle_zh,
    label: display.label_zh,
    english: display.formal_name_en,
    family: display.group,
  };
};

export type AlgorithmMeta = {
  shortName: string;
  subtitleZh: string;
  label: string;
  english: string;
  description: string;
  family: string;
  formula: string;
  tuningFocus: string;
};

type MethodDetail = {
  description: string;
  formula: string;
  tuningFocus: string;
};

export const libraryRepositories: Record<
  string,
  {
    name: string;
    fullName: string;
    url: string;
    shortUrl: string;
    summary: string;
  }
> = {
  ct: {
    name: "imaging-lab",
    fullName: "CT / MRI / 反卷积共享成像算法库 (inv-framework)",
    url: "https://github.com/apricity093/agent_CT",
    shortUrl: "github.com/apricity093/agent_CT",
    summary:
      "CT、MRI 与反卷积共用 inv-framework 源码及 Python 环境；各算法的数据、设备、依赖和权重条件分别核验。",
  },
  eit: {
    name: "EIT Benchlab",
    fullName: "二维电阻抗层析算法库",
    url: "https://github.com/zoe5xy/eit-banchlab",
    shortUrl: "github.com/zoe5xy/eit-banchlab",
    summary: "使用有限元模型和实测边界电压重建电导率。",
  },
  fttt: {
    name: "fttt-benchlab",
    fullName: "二维首达走时层析算法库",
    url: "https://github.com/zoe5xy/fttt-benchlab",
    shortUrl: "github.com/zoe5xy/fttt-benchlab",
    summary: "用换能器位置和首达走时重建二维声速。",
  },
  usct: {
    name: "usct-benchlab",
    fullName: "超声计算机层析成像算法库 (usct-benchlab)",
    url: "https://github.com/lucian-dw/usct-benchlab",
    shortUrl: "github.com/lucian-dw/usct-benchlab",
    summary:
      "涵盖直线与弯曲射线程函走时层析、WKB / Full-Green Born 散射反演以及多频段全波形反演 (FWI)。",
  },
};

const SHARED_SOLVER_DETAILS: Record<string, MethodDetail> = {
  cg: {
    description:
      "在对称正定正规方程上执行共轭梯度迭代，结合二次光滑或阻尼项快速逼近最小二乘解。",
    formula:
      "\\min_{u} \\; \\frac{1}{2}\\|A u - b\\|_2^2 + \\frac{\\lambda}{2}\\|u\\|_2^2, \\quad (A^\\top A + \\lambda I)u = A^\\top b",
    tuningFocus:
      "控制最大迭代步数与早停容差 tol，避免病态算子下高频噪声在后期迭代中放大。",
  },
  cgls: {
    description:
      "在增广前向/伴随算子的 Krylov 子空间中正交极小化加权残差与可选正则项，收敛显著快于一阶梯度法。",
    formula:
      "\\min_{u} \\; \\frac{1}{2}\\|W^{1/2}(A u - b)\\|_2^2 + \\frac{\\lambda}{2}\\|\\mathcal{R}(u)\\|_2^2",
    tuningFocus:
      "结合正则化强度 λ 与早停容差 tol，可在较少迭代步内获得高信噪比重建。",
  },
  lsqr: {
    description:
      "基于 Golub–Kahan Lanczos 双对角化的数值稳定求解器，在病态逆问题上较直接正规方程更具精度优势。",
    formula:
      "\\min_{u} \\; \\left\\|\\begin{bmatrix} W^{1/2} A \\\\ \\sqrt{\\lambda}\\,I \\end{bmatrix} u - \\begin{bmatrix} W^{1/2} b \\\\ 0 \\end{bmatrix}\\right\\|_2^2",
    tuningFocus:
      "阻尼系数 damping 与双容差 (atol, btol) 控制病态奇异值的截断强度。",
  },
  landweber: {
    description:
      "对最小二乘数据保真项执行固定步长梯度下降，具备经典的谱滤波半收敛性质。",
    formula:
      "u^{(k+1)} = u^{(k)} + \\gamma \\, A^\\top \\big(b - A u^{(k)}\\big), \\quad 0 < \\gamma < \\frac{2}{\\|A\\|_2^2}",
    tuningFocus:
      "步长 γ 决定单步谱收缩速率；需严格小于 2/‖A‖² 以保证单调收敛。",
  },
  fista: {
    description:
      "支持多种似然保真项与复合稀疏正则算子（TV / 小波 / Huber）的 Nesterov 加速近端梯度框架。",
    formula:
      "\\min_{u} \\; \\mathcal{D}(A u, b) + \\lambda \\, \\Psi(u), \\quad u^{(k+1)} = \\mathrm{prox}_{\\gamma \\lambda \\Psi}\\!\\big(y^{(k)} - \\gamma \\nabla \\mathcal{D}(A y^{(k)}, b)\\big)",
    tuningFocus:
      "灵活调节正则权重 λ 与近端步长，兼顾边缘保持与阶梯伪影抑制。",
  },
  admm: {
    description:
      "通过辅助变量分裂非光滑稀疏正则项，交替执行共轭梯度二次子问题求解与近端投影。",
    formula:
      "\\min_{u, z} \\; \\mathcal{D}(A u, b) + \\lambda \\|z\\|_1 \\quad \\text{s.t.} \\quad D u - z = 0, \\quad \\mathcal{L}_\\rho(u, z, y)",
    tuningFocus:
      "罚参数 ρ 决定增广拉格朗日分裂耦合强度，与正则权重 λ 共同影响收敛速率与纹理细节。",
  },
  pdhg: {
    description:
      "将非光滑 TV/L1 变分问题转化为凸凹鞍点问题，全过程无需内层线性方程求解，单步并行度高。",
    formula:
      "\\min_{u \\ge 0} \\max_{\\|p\\|_\\infty \\le \\lambda} \\; \\mathcal{D}(A u, b) + \\langle \\nabla u, p \\rangle",
    tuningFocus:
      "原始步长 τ 与对偶步长 σ 控制残差下降平衡，需满足 τσ‖K‖² < 1。",
  },
};

const presentationDetails: Record<string, Record<string, MethodDetail>> = {
  eit: {
    lbfgsb_tv: {
      description: "用均匀介质参考测量校准背景，通过有限元正演、离散伴随和全变分正则化恢复节点电导率。",
      formula: "",
      tuningFocus: "在相同测量掩膜下比较边界模型、差分或绝对反演及其正则强度。",
    },
  },
  fttt: {
    dip: {
      description: "用固定随机输入驱动卷积网络，拟合有效通道的首达走时。",
      formula: "",
      tuningFocus: "通过学习率与早停控制声速图的平滑程度。",
    },
    inr: {
      description: "用坐标网络表示声速场，根据程函模型预测的首达走时更新网络。",
      formula: "",
      tuningFocus: "调节网络宽度、学习率与迭代数，观察走时残差。",
    },
    dps: {
      description: "用首达走时观测引导预训练扩散模型生成声速图。",
      formula: "",
      tuningFocus: "核对权重与数据分布，调节采样步数和观测引导强度。",
    },
  },
  usct: {
    bent_ray_gn: {
      description:
        "基于快速行进法 (FMM) 求解程函方程追踪折射射线路径，采用阻尼 Gauss–Newton 逐步更新慢度场。",
      formula:
        "\\min_{s} \\; \\frac{1}{2}\\|\\mathcal{T}(s) - t_{\\mathrm{obs}}\\|_2^2 + \\frac{\\lambda}{2}\\|L(s - s_0)\\|_2^2, \\quad |\\nabla \\tau(x)| = s(x)",
      tuningFocus:
        "核心在于声速物理投影范围与 Laplacian 平滑算子，防止高对比度折射区射线簇发散。",
    },
    born: {
      description:
        "基于 Helmholtz 积分方程的弱散射与多次迭代非线性 Born 反演，支持 WKB 相位近似与全格林函数共四个物理变体。",
      formula:
        "\\min_{\\delta m} \\; \\frac{1}{2}\\|\\mathcal{G}_{b}(\\omega)\\,\\delta m - u_{\\mathrm{scat}}(\\omega)\\|_2^2 + \\lambda \\|\\nabla_{\\ell}\\,\\delta m\\|_2^2",
      tuningFocus:
        "调节波长尺度正则化半径与单步最大声速更新量，在次波长衍射分辨率与非线性稳定性间取得平衡。",
    },
    fwi_wust: {
      description:
        "直接求解二维频域 Helmholtz 波动方程，按由低频到高频的频率序列执行伴随状态法全波形声速重建。",
      formula:
        "\\min_{c} \\; \\sum_{k} \\frac{1}{2}\\|\\mathcal{P}(\\omega_k; c) - d_{\\mathrm{obs}}(\\omega_k)\\|_2^2, \\quad \\left(\\nabla^2 + \\frac{\\omega_k^2}{c(x)^2}\\right)u = -f",
      tuningFocus:
        "由低频起步避免周期跳跃 (Cycle Skipping)，逐步递进至高频恢复亚毫米级组织边界。",
    },
    straight_cgls: {
      description:
        "将首波走时线性化为直线路径积分，在 Krylov 子空间中快速求解加权或正则化最小二乘慢度场。",
      formula:
        "\\min_{s \\in [s_{\\min}, s_{\\max}]} \\; \\frac{1}{2}\\|A_{\\mathrm{ray}} s - \\delta t\\|_W^2 + \\frac{\\lambda}{2}\\|L s\\|_2^2",
      tuningFocus:
        "通过迭代步数（隐式半收敛正则化）与稳健 Huber 损失抑制离群走时拾取误差。",
    },
    straight_sart: {
      description:
        "按发射阵元子集交替投影更新慢度修正量，兼顾代数重建的局部抗噪性与收敛速度。",
      formula:
        "s^{(k+1)} = \\mathcal{P}_{[s_{\\min}, s_{\\max}]}\\!\\left(s^{(k)} + \\omega \\, V^{-1} A_b^\\top W_b (\\delta t_b - A_b s^{(k)})\\right)",
      tuningFocus:
        "松弛因子 ω 控制每次子集修正幅度：调小可显著减轻高噪声走时下的条纹伪影。",
    },
    straight_sirt: {
      description:
        "聚合全部换能器通道走时残差后同步加权更新，迭代轨迹平滑稳定，适合作为初始场生成。",
      formula:
        "s^{(k+1)} = \\mathcal{P}_{[s_{\\min}, s_{\\max}]}\\!\\left(s^{(k)} + \\omega \\, C A^\\top R (\\delta t - A s^{(k)})\\right)",
      tuningFocus:
        "全局平均更新具有天然低通滤波特性，常用于为弯曲射线或 FWI 提供稳健初始声速场。",
    },
  },
  ct: {
    ...SHARED_SOLVER_DETAILS,
    fbp: {
      description:
        "基于傅里叶中心切片定理的经典解析重建，通过频域斜坡滤波与伴随反投影快速成像，支持平行束与扇束几何。",
      formula:
        "u(x,y) = \\int_0^\\pi \\left(\\mathcal{F}_s^{-1}\\big\\{|\\xi|\\,\\mathcal{F}_s(b)( \\xi, \\theta)\\big\\}\\right)(x\\cos\\theta + y\\sin\\theta)\\,\\mathrm{d}\\theta",
      tuningFocus:
        "完备采样下计算极快；在稀疏角或高噪声下易产生放射状条纹，通常作为基准对照基线。",
    },
    fdk: {
      description:
        "针对圆轨迹三维锥束 CT 的加权余弦修正与一维斜坡滤波反投影标准解析算法。",
      formula:
        "u(\\mathbf{r}) = \\frac{1}{2}\\int_0^{2\\pi} \\frac{D_{\\mathrm{SO}}^2}{(D_{\\mathrm{SO}} - s)^2} \\left(g_\\beta * h_{\\mathrm{filter}}\\right)(p, z)\\,\\mathrm{d}\\beta",
      tuningFocus:
        "投影滤波器控制高频锐度与噪声增益，体素超采样可显著减弱锥角离散化伪影。",
    },
    sirt: {
      description:
        "利用行列和对角预条件矩阵对全投影残差进行同步加权迭代，收敛平稳。",
      formula:
        "u^{(k+1)} = u^{(k)} + C^{-1} A^\\top R^{-1}\\big(b - A u^{(k)}\\big)",
      tuningFocus:
        "迭代上限 K_max 起隐式正则化作用：提前终止可抑制高频噪声放大。",
    },
    sart: {
      description:
        "按投影角度分块顺序或随机交替更新图像体素，显著加速前期特征恢复。",
      formula:
        "u^{(k+1)} = u^{(k)} + \\omega \\, V_B^{-1} A_B^\\top W_B^{-1}\\big(b_B - A_B u^{(k)}\\big)",
      tuningFocus:
        "调节分块大小 block_size 与松弛系数 ω，平衡局部更新速度与极限环振荡。",
    },
    os_sart: {
      description:
        "将投影均匀划分为多个有序子集执行子梯度投影更新，适合大规模断层快速重建。",
      formula:
        "u^{(k, m+1)} = \\mathcal{P}_{\\ge 0}\\!\\left(u^{(k,m)} + \\omega \\, V_{S_m}^{-1} A_{S_m}^\\top W_{S_m}^{-1}(b_{S_m} - A_{S_m} u^{(k,m)})\\right)",
      tuningFocus:
        "子集数量 subset_count 越大前期加速越明显，但需配合较小的松弛系数 ω 保持稳定。",
    },
    mlem: {
      description:
        "针对非负计数或强度数据的最大似然乘性迭代；不接受对数投影或线积分输入。",
      formula:
        "u_j^{(k+1)} = \\frac{u_j^{(k)}}{\\sum_i a_{ij}} \\sum_i a_{ij} \\frac{b_i}{\\sum_{l} a_{il} u_l^{(k)} + \\varepsilon}",
      tuningFocus: "天然保持非负约束 u ≥ 0；数值稳定项 ε 防止零投影分母奇异。",
    },
    osem: {
      description:
        "引入角度子集划分的加速版统计 EM 重建，广泛用于临床断层快速统计迭代。",
      formula:
        "u_j^{(k,m+1)} = \\frac{u_j^{(k,m)}}{\\sum_{i \\in S_m} a_{ij}} \\sum_{i \\in S_m} a_{ij} \\frac{b_i}{\\sum_l a_{il} u_l^{(k,m)} + \\varepsilon}",
      tuningFocus:
        "通过子集数 subset_count 实现与子集数近似成正比的初期收敛加速。",
    },
    tikhonov: {
      description:
        "结合 L2 或加权最小二乘数据项与光滑二次罚项（单位或梯度算子）的经典变分反演。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|A u - b\\|_W^2 + \\frac{\\lambda}{2}\\|D u\\|_2^2",
      tuningFocus:
        "正则化权重 λ 越大，高频振荡抑制越强，但空间边缘过渡带会相应展宽。",
    },
    tv_fista: {
      description:
        "采用 Nesterov 动量加速的近端梯度分裂算法，内层求解各向同性/各向异性全变分 (TV) 近端映射。",
      formula:
        "\\min_{u \\ge 0} \\; \\frac{1}{2}\\|A u - b\\|_2^2 + \\lambda \\|\\nabla u\\|_{\\mathrm{TV}}, \\quad y^{(k+1)} = x^{(k)} + \\frac{t_k - 1}{t_{k+1}}(x^{(k)} - x^{(k-1)})",
      tuningFocus:
        "稀疏角与高噪重建主力方法：λ 控制块状常数平滑度，TV 内迭代控制边缘锐度。",
    },
    constrained_pdhg: {
      description:
        "在非负与数据残差 L2 球约束下极小化图像全变分范数，参数直接对应物理噪声能量上限。",
      formula:
        "\\min_{u \\ge 0} \\; \\|\\nabla u\\|_{\\mathrm{TV}} \\quad \\text{s.t.} \\quad \\|A u - b\\|_2 \\le \\epsilon",
      tuningFocus:
        "约束半径 ε 直接反映容许的数据拟合残差上限：ε 越大图像越平滑，ε 越小越贴近原始投影。",
    },
    asd_pocs_tv: {
      description:
        "通过 SART2D 数据可行性投影与全变分最速下降交替回溯更新，抑制稀疏角条纹伪影。",
      formula:
        "\\min_{u \\ge 0} \\; \\|\\nabla u\\|_{\\mathrm{TV}} \\quad \\text{s.t.} \\quad \\|A u - b\\|_2 \\le \\epsilon \\quad (\\text{POCS} \\leftrightarrow \\nabla\\mathrm{TV})",
      tuningFocus:
        "调节数据投影松弛衰减与 TV 梯度步长比例，动态平衡数据可行性与伪影消除。",
    },
    dip: {
      description:
        "无需预训练权重，利用随机初始化卷积网络的结构归纳偏置，逐例拟合当前投影测量。",
      formula:
        "\\min_{\\theta} \\; \\frac{1}{2}\\|A f_\\theta(z_0) - b\\|_2^2 + \\lambda \\mathcal{R}(f_\\theta(z_0))",
      tuningFocus:
        "依赖早停步数与学习率控制过拟合；迭代过多会逐步拟合测量噪声。",
    },
    inr: {
      description:
        "无需预训练权重，使用正弦激活坐标 MLP (SIREN) 连续表示二维衰减场，逐例优化匹配投影数据。",
      formula:
        "\\min_{\\theta} \\; \\frac{1}{2}\\|A\\,u_\\theta - b\\|_2^2 + \\lambda\\|\\nabla u_\\theta\\|_{\\mathrm{TV}}",
      tuningFocus:
        "调节高频编码带宽 ω₀ 与优化步数，在细节锐度与高频震荡间保持平衡。",
    },
    dps: {
      description:
        "在预训练像素空间 DDPM 反向采样每一步中，对 Tweedie 去噪估计注入测量残差似然梯度引导。",
      formula:
        "x_{t-1} = x'_{t-1} - \\zeta_t \\nabla_{x_t}\\|b - A\\hat{x}_0(x_t)\\|_2",
      tuningFocus:
        "引导步长 ζ 过大易引起伪影或发散，过小则数据一致性不足；需配备本地像素扩散权重。",
    },
    budgeted_dps: {
      description:
        "按显式视角子集调度分批计算 DPS 测量条件梯度（实验性方法，需显式子集调度配置）。",
      formula:
        "x_{t-1} = x'_{t-1} - \\zeta_t \\nabla_{x_t}\\|b_{S_t} - A_{S_t}\\hat{x}_0(x_t)\\|_2",
      tuningFocus:
        "显式配置子集调度与步长比例以降低单步显存与反传开销，当前主要面向无掩膜 2D 平行束。",
    },
    ddim_dds: {
      description:
        "在确定性 DDIM 采样框架内，对每步 Tweedie 洁净估计执行共轭梯度 (CG) 数据一致性投影。",
      formula:
        "\\hat{x}_0^{\\mathrm{DC}} = \\arg\\min_x \\; \\frac{1}{2}\\|Ax - b\\|_2^2 + \\frac{\\gamma}{2}\\|x - \\hat{x}_0(x_t)\\|_2^2",
      tuningFocus:
        "调节采样步数与内层 CG 迭代步数，兼顾加速采样速度与投影残差收敛。",
    },
    mcg: {
      description:
        "在扩散流形约束梯度引导基础上叠加硬投影校正，将中间采样状态拉回测量一致超平面。",
      formula:
        "x_{t-1} = \\mathcal{P}_{Ax=b}\\!\\left(x'_{t-1} - \\zeta_t \\nabla_{x_t}\\|b - A\\hat{x}_0(x_t)\\|_2^2\\right)",
      tuningFocus:
        "控制流形梯度权重与投影强度，防止高噪测量下硬投影引入条纹噪声。",
    },
    pgdm: {
      description:
        "借助前向算子的 Moore–Penrose 伪逆构造测量引导方向，在少量 DDIM 步内实现高效条件采样。",
      formula:
        "g_t = \\nabla_{x_t}\\Big\\langle (A^\\dagger b - A^\\dagger A\\hat{x}_0(x_t)),\\; \\hat{x}_0(x_t) \\Big\\rangle",
      tuningFocus:
        "调节噪声水平估计与伪逆阻尼项，在稀疏角病态条件下稳住引导梯度幅值。",
    },
    psld: {
      description:
        "在预训练 VQ 潜空间扩散模型中执行后验引导，并施加编码-解码粘合一致性项约束潜变量。",
      formula:
        "z_{t-1} = z'_{t-1} - \\zeta_t \\nabla_{z_t}\\|b - A\\mathcal{D}(\\hat{z}_0)\\|_2 - \\gamma_t \\nabla_{z_t}\\|\\hat{z}_0 - \\mathcal{E}(\\mathcal{D}(\\hat{z}_0))\\|_2",
      tuningFocus:
        "平衡测量梯度权重 ζ 与潜空间自洽权重 γ，避免潜码漂移导致解码结构失真。",
    },
    resample: {
      description:
        "在潜空间 DDIM 采样中嵌入硬数据一致性优化子问题，并通过随机重采样平滑映射回噪声流形。",
      formula:
        "\\hat{z}_0^* = \\arg\\min_z \\; \\frac{1}{2}\\|A\\mathcal{D}(z) - b\\|_2^2, \\quad z_{t-1} \\sim \\mathcal{N}(\\mu(\\hat{z}_0^*, z_t), \\sigma_t^2 I)",
      tuningFocus:
        "合理设置一致性优化触发区间、内步数与重采样方差，兼顾数据保真与先验自然度。",
    },
    diffstategrad: {
      description:
        "在 ReSample 的潜空间数据一致性优化中，将测量梯度投影到扩散隐状态的低秩主子空间以抑制过拟合。",
      formula:
        "g_{\\mathrm{proj}} = P_r(z_t)\\,\\nabla_z \\frac{1}{2}\\|A\\mathcal{D}(z) - b\\|_2^2",
      tuningFocus:
        "调整低秩子空间截断秩与能量阈值，过滤高频测量噪声的同时保留解剖结构细节。",
    },
    reddiff: {
      description:
        "将预训练扩散去噪器视为得分正则先验，采用 Adam 在图像域直接优化数据保真与变分去噪损失。",
      formula:
        "\\min_{\\mu} \\; \\frac{1}{2}\\|A\\mu - b\\|_2^2 + \\lambda \\,\\mathbb{E}_{t,\\epsilon}\\big[w_t\\langle \\mathrm{sg}(\\epsilon_\\theta(x_t, t) - \\epsilon), \\mu \\rangle\\big]",
      tuningFocus:
        "调节扩散正则权重 λ 与时间步退火策略，无需反传经过扩散网络即可快速收敛。",
    },
    hybridreg: {
      description:
        "RED-diff 的扩展变体，结合相关噪声建模与经典空间正则项混合约束图像域优化。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|A u - b\\|_{\\Sigma^{-1}}^2 + \\lambda_{\\mathrm{diff}}\\mathcal{R}_{\\mathrm{RED}}(u) + \\lambda_{\\mathrm{reg}}\\Psi(u)",
      tuningFocus:
        "协同调节扩散先验权重与显式正则权重，在低剂量相关噪声场景下抑制斑点伪影。",
    },
    dmplug: {
      description:
        "将整条短步扩散采样轨迹视作可微生成映射，通过端到端反传直接优化初始高斯噪声向量。",
      formula:
        "\\min_{z_T} \\; \\frac{1}{2}\\|A\\,\\mathcal{G}_\\theta(z_T) - b\\|_2^2",
      tuningFocus:
        "控制采样步数（通常较短以控显存）与优化器学习率，获得严格贴合扩散流形的高保真解。",
    },
    pmf_dds: {
      description:
        "基于高分辨率像素 MeanFlow 少步先验的分解扩散采样，每步结合 Tikhonov-CG 施加投影一致性。",
      formula:
        "\\hat{x}_0^{\\mathrm{DC}} = (A^\\top A + \\lambda I)^{-1}(A^\\top b + \\lambda\\,\\hat{x}_0^{\\mathrm{MF}})",
      tuningFocus:
        "调节 MeanFlow 采样步数、Tikhonov 阻尼 λ 与内层 CG 步数，实现少步高质量重建。",
    },
    pmf_lora_dds: {
      description:
        "在 pMF-DDS 采样循环内利用测量残差在线微调 LoRA 适配层，再执行 DDS 数据一致性校正以应对分布外数据。",
      formula:
        "\\Delta\\theta_{\\mathrm{LoRA}} \\leftarrow \\arg\\min \\|A\\hat{x}_0(\\theta + \\Delta\\theta) - b\\|_2^2, \\quad \\text{then DDS-CG}",
      tuningFocus:
        "控制 LoRA 学习率与在环更新步数，提升分布外病例泛化能力的同时避免过拟合噪声。",
    },
  },
  mri: {
    ...SHARED_SOLVER_DETAILS,
    zero_filled: {
      description:
        "对欠采样 k-space 缺失位置补零后直接执行逆傅里叶变换与多线圈合并，作为最快的基线对照。",
      formula: "u = \\mathcal{F}^{-1}(M \\odot y)",
      tuningFocus:
        "无迭代超参数；用于直观评估欠采样混叠伪影基线与数据对齐正确性。",
    },
    cg_sense: {
      description:
        "结合多线圈灵敏度图与傅里叶编码算子，通过共轭梯度迭代求解并行成像最小二乘重建，支持 Cartesian 与非 Cartesian 轨迹。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\sum_c \\|\\mathcal{F}_\\Omega(S_c u) - y_c\\|_2^2 + \\frac{\\lambda}{2}\\|u\\|_2^2",
      tuningFocus:
        "调节迭代步数与 Tikhonov 阻尼 λ，抑制高加速倍数下的 g-factor 噪声放大。",
    },
    grappa: {
      description:
        "利用 k-space 中心自校准区 (ACS) 拟合多线圈插值核，直接在 k-space 域恢复缺失相位编码线。",
      formula:
        "y_j(k) = \\sum_{l=1}^{N_c}\\sum_{b \\in \\mathcal{B}} w_{j,l,b}\\, y_l(k - \\Delta_b)",
      tuningFocus:
        "合理设定插值核尺寸与 Tikhonov 核拟合正则项，平衡校准精度与噪声抑制。",
    },
    espirit: {
      description:
        "基于 k-space 校准矩阵特征值分解估计多线圈空间灵敏度图（校准任务，暂未直接作为单步重建流程运行）。",
      formula:
        "\\mathcal{G}(r)\\,s(r) = \\lambda_1(r)\\,s(r), \\quad \\lambda_1(r) \\approx 1",
      tuningFocus:
        "调整校准块大小、核宽与特征值阈值，避免背景区域出现灵敏度图空洞。",
    },
    cs_tv: {
      description:
        "在多线圈 k-space 数据一致性约束下最小化全变分稀疏先验，有效抑制欠采样混叠与噪声。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|\\mathcal{A} u - y\\|_2^2 + \\lambda \\|\\nabla u\\|_{\\mathrm{TV}}",
      tuningFocus:
        "控制 TV 正则权重 λ 与迭代次数：λ 过大会造成组织块状平滑，过小则残留混叠条纹。",
    },
    cs_wavelet: {
      description:
        "以多尺度小波变换 L1 范数为稀疏先验求解欠采样 MRI 压缩感知重建，保留细腻纹理。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|\\mathcal{A} u - y\\|_2^2 + \\lambda \\|\\mathcal{W} u\\|_1",
      tuningFocus:
        "选择合适小波基、分解层数与稀疏权重 λ，在去混叠与细节保真之间取得平衡。",
    },
    varnet: {
      description:
        "将变分优化展开为级联数据一致性层与卷积去噪网络的端到端学习型 MRI 重建（依赖模型权重部署支持）。",
      formula:
        "u^{(k+1)} = u^{(k)} - \\eta_k \\mathcal{A}^\\ast(\\mathcal{A}u^{(k)} - y) - \\mathcal{R}_{\\theta_k}(u^{(k)})",
      tuningFocus:
        "需验证本地权重检查点与输入线圈/采样规格与训练分布一致。",
    },
  },
  deconvolution: {
    ...SHARED_SOLVER_DETAILS,
    wiener_hunt: {
      description:
        "在频域利用已知点扩散函数 (PSF) 与信噪比/光滑正则谱闭式求解线性反卷积，计算极快。",
      formula:
        "\\hat{U}(\\omega) = \\frac{H^\\ast(\\omega)}{|H(\\omega)|^2 + \\lambda |C(\\omega)|^2} Y(\\omega)",
      tuningFocus:
        "正则参数 λ（或噪声功率比）控制高频振铃与图像锐度之间的权衡。",
    },
    richardson_lucy: {
      description:
        "面向泊松光子计数噪声模型的经典乘性迭代反卷积，天然保持重建图像非负。",
      formula:
        "u^{(k+1)} = u^{(k)} \\odot \\left(h^\\top * \\frac{y}{h * u^{(k)} + \\varepsilon}\\right)",
      tuningFocus:
        "核心控制迭代次数：过少则去模糊不足，过多会放大高频散粒噪声形成斑点。",
    },
    rl_tv: {
      description:
        "在 Richardson–Lucy 泊松极大似然迭代中引入全变分正则项，抑制高迭代步下的噪声放大。",
      formula:
        "u^{(k+1)} = \\frac{u^{(k)}}{1 - \\lambda\\,\\mathrm{div}(\\nabla u^{(k)} / |\\nabla u^{(k)}|)} \\odot \\left(h^\\top * \\frac{y}{h * u^{(k)} + \\varepsilon}\\right)",
      tuningFocus:
        "调节 TV 权重 λ 与迭代上限，在锐化边界的同时有效平滑背景光子噪声。",
    },
    tv_admm: {
      description:
        "利用 ADMM 变量分裂求解全变分正则化反卷积，在频域快速求解二次子问题并保留清晰边缘。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|h * u - y\\|_2^2 + \\lambda \\|\\nabla u\\|_{\\mathrm{TV}}",
      tuningFocus:
        "调节正则权重 λ 与分裂罚参数 ρ，平衡边缘锐度、去噪程度与收敛速度。",
    },
    hyper_laplacian: {
      description:
        "采用自然图像重尾梯度分布的超拉普拉斯 L_p (0 < p < 1) 非凸稀疏先验执行高质量去模糊。",
      formula:
        "\\min_{u} \\; \\frac{1}{2}\\|h * u - y\\|_2^2 + \\lambda \\|\\nabla u\\|_p^p \\quad (0 < p < 1)",
      tuningFocus:
        "调节指数 α/p 与正则权重 λ，比标准 TV 更能保持细锐边缘与局部高对比纹理。",
    },
    blind_dcp: {
      description:
        "利用清晰图像暗通道稀疏先验交替估计未知模糊核 (PSF) 与潜清晰图像，适用于未知模糊场景。",
      formula:
        "\\min_{u, h} \\; \\|h * u - y\\|_2^2 + \\lambda_d\\|\\mathcal{D}(u)\\|_0 + \\lambda_g\\|\\nabla u\\|_0 + \\gamma\\|h\\|_2^2",
      tuningFocus:
        "准确设定模糊核尺寸 kernel_shape 与多尺度金字塔层数，避免核估计退化为脉冲。",
    },
    blind_l0: {
      description:
        "基于近 L0 梯度稀疏先验执行粗到细交替盲反卷积，联合恢复未知 PSF 与清晰结构边界。",
      formula:
        "\\min_{u, h} \\; \\|h * u - y\\|_2^2 + \\lambda\\|\\nabla u\\|_0 + \\gamma\\|h\\|_2^2",
      tuningFocus:
        "优先确认 kernel_shape 足以容纳实际模糊范围，并调节 L0 稀疏权重避免弱纹理被过度平滑。",
    },
  },
};

export const algorithmMeta = (
  libraryId: string,
  id: string,
  variant?: string,
): AlgorithmMeta => {
  const lib = (libraryId ?? "").trim().toLowerCase();
  const display = workflowAlgorithm(lib, id, variant);
  const detail =
    presentationDetails[lib]?.[id] ??
    (["mri", "deconvolution"].includes(lib)
      ? SHARED_SOLVER_DETAILS[id]
      : undefined);

  return {
    shortName: display.short_name,
    subtitleZh: display.subtitle_zh,
    label: display.group ? display.label_zh : display.label_zh || "其他重建方法",
    english: display.group
      ? display.formal_name_en
      : display.formal_name_en || "Reconstruction method",
    description: detail?.description ?? "查看算法说明、原生参数与运行要求。",
    family: display.group || "其他方法",
    formula: detail?.formula ?? "",
    tuningFocus: detail?.tuningFocus ?? "查看原生参数与停止条件。",
  };
};

export const algorithmLabel = (libraryId: string, id: string): string =>
  algorithmMeta(libraryId, id).label;
export const algorithmEnglish = (libraryId: string, id: string): string =>
  algorithmMeta(libraryId, id).english;
export const algorithmDescription = (libraryId: string, id: string): string =>
  algorithmMeta(libraryId, id).description;
export const algorithmFamily = (libraryId: string, id: string): string =>
  algorithmMeta(libraryId, id).family;
export const algorithmFormula = (libraryId: string, id: string): string =>
  algorithmMeta(libraryId, id).formula;
