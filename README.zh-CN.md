<div align="center">
  <a href="https://lucian-dw.github.io/cira/">
    <img src="docs/assets/cira-logo-light.svg" alt="CIRA — Computational Imaging Research Agent" width="210" />
  </a>

  <h1>Computational Imaging Research Agent</h1>

  <p>
    面向计算成像与反问题科研的交互式 Agent 工作台，统一覆盖
    <strong>CT</strong>、<strong>USCT</strong>、<strong>MRI</strong>、<strong>反卷积</strong>、<strong>FTTT</strong> 与 <strong>EIT</strong>。
  </p>

  <p>
    <a href="https://lucian-dw.github.io/cira/"><strong>在线发布页与下载</strong></a>
    &nbsp;&middot;&nbsp;
    <a href="README.md">English</a> | <strong>简体中文</strong>
    &nbsp;&middot;&nbsp;
    <a href="https://github.com/lucian-dw/cira/releases">发布版本</a>
    &nbsp;&middot;&nbsp;
    <a href="LICENSE">AGPL-3.0</a>
  </p>
</div>

<p align="center">
  <a href="https://lucian-dw.github.io/cira/">
    <img src="docs/assets/cira-workbench-home-light.png" alt="CIRA 桌面工作台主界面（支持浅色与深色模式）" width="100%" />
  </a>
  <br />
  <sub>
    CIRA 桌面工作台主界面（支持浅色与深色模式）。更多交互式工作流演示请访问 <a href="https://lucian-dw.github.io/cira/">CIRA 在线发布页</a>。
  </sub>
</p>

---

## 为什么选择 CIRA

通用编程 Agent 在科研场景下往往写成一次性脚本，容易出现物理单位漂移、迭代上限与收敛判据混淆、真值泄露进调参等问题。**CIRA** 将反问题科研规范直接内建到 Agent Harness 中：

- **物理约定优先与真值隔离评价** — 统一接入 4 套领域算法库（71 种独立方法、114 个变体），覆盖 6 大成像模态。求解前显式核验几何、网格、正演模型与物理单位，求解执行与真值评价（`RMSE` / `PSNR` / `SSIM`）严格隔离。
- **结构化实验工作流与数据看板** — 内置项目数据看板，可直接解析挂载的 `MAT` / `NPY` / `HDF5` 采集几何与数组结构，并提供覆盖 6 方向的经典公开数据集参考（`LoDoPaB-CT`、`NBPSlice2D`、`OpenBreastUS`、`fastMRI`、`KIT4`、`KTC 2023`）。在对话内起草并确认实验卡，右侧实时追踪 `Log` / `Linear` 收敛曲线与重建图像，支持完整研究包导出与重放。
- **零配置联网文献与源码核验** — 原生集成 `arXiv`（支持按需精读原文、公式与算法）、`Crossref` 与 `GitHub` 源码检索，无需配置任何外部搜索 API Key。回答内附论文风格上标引用，底部以紧凑来源图标索引，悬停即可预览标题与出处、点击直达原文与代码仓库。
- **运行中实时纠偏与条件关联记忆** — 长程任务执行期间可随时「排队纠偏」或「立即转向」，平滑修正实验方向而不打断已有上下文；经核验的实验结论附带物理前提自动沉淀为科研记忆，在后续同类任务中按条件精准召回，并可追溯至原始实验记录。
- **分级审批与本地 / SSH 远端算力** — 桌面端既可本机直接运行，也可通过 SSH 无缝连接实验室 GPU 服务器工作台；提供 `Ask-me`、`Auto-review`、`Full access` 三档审批策略，在探索效率与数据安全间保持清晰边界。

## 实验工作台实景

<p align="center">
  <img src="docs/assets/cira-workbench-ct.png" alt="CIRA 工作台运行 LoDoPaB-CT 60 视角稀疏角重建对照（FBP、CGLS 与 TV-FISTA），展示实验卡片、指标对照表、6 联重建诊断图与收敛轨迹" width="100%" />
  <br />
  <sub>
    在真实 <strong>LoDoPaB-CT</strong> 胸部切片（60 视角稀疏采样）上对比 <strong>FBP</strong>（16.54 dB）、<strong>CGLS</strong>（30.40 dB）与 <strong>TV-FISTA</strong>（30.24 dB，SSIM 0.6873）：中间呈现变分目标公式与已完成实验卡片，右侧同步展示真值隔离的 <code>RMSE / PSNR / SSIM</code> 对照表、6 联重建诊断图与收敛轨迹。
  </sub>
</p>

## 支持的成像方向与算法生态

| 成像方向 | 核心任务与代表方法 | 对应开源算法库 |
| :--- | :--- | :--- |
| **CT** | 稀疏角、有限角与工业 CT：`FBP`、`SART`、`SIRT`、`CGLS`、`TV-FISTA`、`ADMM`、`PDHG`、`DIP`、`INR`、`DPS`（33 种方法） | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **USCT** | 走时与波动声速层析：`Straight-Ray`、`Eikonal-GN`、`Full-Green Born`（4 变体）、Helmholtz `FWI` | [lucian-dw/usct-benchlab](https://github.com/lucian-dw/usct-benchlab) · [WaveformInversionUST](https://github.com/lucian-dw/WaveformInversionUST) |
| **MRI** | 欠采样 k 空间重建：`Zero-Filled`、`CG-SENSE`、`ISTA` / `FISTA`、`ADMM-TV`、`P-LORAKS`（14 种方法） | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **反卷积** | 显式边界条件图像复原：`Wiener`、`Tikhonov`、`Richardson-Lucy`、`TV`、`PnP-ADMM`（14 种方法） | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **FTTT** | 首波走时二维声速重建（神经与扩散先验）：`DIP`、`INR`、`DPS` | [zoe5xy/fttt-benchlab](https://github.com/zoe5xy/fttt-benchlab) |
| **EIT** | 绝对与差分电导率反演（`L-BFGS-B + TV`），支持完整电极模型（`CEM`）与连续边界模型 | [zoe5xy/eit-banchlab](https://github.com/zoe5xy/eit-banchlab) |

## 快速开始

### 桌面安装包（推荐）

前往 [CIRA 在线发布页](https://lucian-dw.github.io/cira/#download) 或 [GitHub Releases](https://github.com/lucian-dw/cira/releases) 直接下载 **macOS**、**Windows**、**Linux** 桌面安装程序。

### 从源码一键启动

```sh
git clone https://github.com/lucian-dw/cira.git
cd cira
```

克隆后运行对应系统的启动脚本（首次启动自动准备独立 Python 环境并打开桌面工作台）：

| 系统 | 启动方式 |
| :--- | :--- |
| **macOS** | 双击 `Mac.command`，或运行 `sh Mac.command` |
| **Windows** | 双击 `Windows.cmd` |
| **Linux** | 运行 `sh Linux.sh` |

> 提示：若使用不含预构建界面的纯源码压缩包，请先在 `frontend/` 目录执行 `npm ci && npm run build`（需 Node.js 20+）；希望开箱即用建议直接从 [GitHub Releases](https://github.com/lucian-dw/cira/releases) 下载桌面安装包。

首次打开时，4 步引导将依次协助选择科研协作模式、配置本地或实验室 SSH 环境、一键安装或关联成像算法库，并连接常用大模型 API（OpenAI、Anthropic、Google Gemini、DeepSeek 或兼容接口）。

## 延伸文档

- [桌面使用指南](docs/DESKTOP_USER_GUIDE.md) — 会话协作、审批控制与结果检视
- [科学工作流说明](docs/SCIENTIFIC_WORKFLOWS.md) — 实验配置卡、数据导入、分区评价与结果重放
- [桌面安装与打包](docs/NATIVE_DESKTOP.md) — 平台依赖、版本升级与安装包构建
- [系统架构与开发维护](docs/ARCHITECTURE.md) — 系统概览与开发维护指南（[维护说明](docs/DEVELOPMENT.md)）

## 学术引用

如果在科研或论文中使用了 CIRA，请参考根目录的 [CITATION.cff](CITATION.cff) 或下方 BibTeX 引用本项目：

```bibtex
@software{cira2026,
  author  = {Wu, Dalong and Xia, Wenzhou and Gao, Dongxu and Zhao, Xiyuan and Xu, Jingbo and Ye, Bangguo and Cao, Xiang and Ding, Qiaoqiao and Liang, Jingwei and Zhang, Xiaoqun},
  title   = {CIRA: Computational Imaging Research Agent},
  version = {1.0.0},
  year    = {2026},
  url     = {https://github.com/lucian-dw/cira}
}
```

## 开源协议与商业授权

本项目基于 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 开源发布。

**如需闭源商业授权请联系作者**（联系方式见 [NOTICE](NOTICE)）。
