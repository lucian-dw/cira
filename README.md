<div align="center">
  <a href="https://lucian-dw.github.io/cira/">
    <img src="docs/assets/cira-logo-light.svg" alt="CIRA — Computational Imaging Research Agent" width="210" />
  </a>

  <h1>Computational Imaging Research Agent</h1>

  <p>
    An interactive scientific agent workbench for computational imaging and inverse problems across
    <strong>CT</strong>, <strong>USCT</strong>, <strong>MRI</strong>, <strong>Deconvolution</strong>,
    <strong>FTTT</strong>, and <strong>EIT</strong>.
  </p>

  <p>
    <a href="https://lucian-dw.github.io/cira/"><strong>Live Showcase &amp; Download</strong></a>
    &nbsp;&middot;&nbsp;
    <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
    &nbsp;&middot;&nbsp;
    <a href="https://github.com/lucian-dw/cira/releases">Releases</a>
    &nbsp;&middot;&nbsp;
    <a href="LICENSE">AGPL-3.0</a>
  </p>
</div>

<p align="center">
  <a href="https://lucian-dw.github.io/cira/">
    <img src="docs/assets/cira-workbench-home-light.png" alt="CIRA Desktop Workbench" width="100%" />
  </a>
  <br />
  <sub>
    CIRA Desktop Workbench (supports Light &amp; Dark themes). Visit the <a href="https://lucian-dw.github.io/cira/">interactive showcase</a> for guided walkthroughs.
    <br />
    <em>Note: The desktop UI ships in Simplified Chinese while preserving standard English scientific terminology; model responses follow your prompt language.</em>
  </sub>
</p>

---

## Why CIRA

Generic coding agents write one-off scripts where physical units drift, stopping criteria are conflated with iteration budgets, and ground truth leaks into tuning. **CIRA** embeds scientific rigor directly into the agent harness:

- **Physics-First Solvers & Isolated Evaluation** — Connects 4 domain algorithm libraries (71 unique methods, 114 indexed variants) across 6 imaging modalities. Forward operators, coordinate conventions, and physical units are checked upfront, while ground-truth evaluation (`RMSE` / `PSNR` / `SSIM`) stays strictly isolated from solver execution.
- **Structured Experiment Workbench & Dataset Board** — Inspect mounted `MAT` / `NPY` / `HDF5` datasets (geometry, grid spacing, array schemas) and browse curated public benchmarks (`LoDoPaB-CT`, `NBPSlice2D`, `OpenBreastUS`, `fastMRI`, `KIT4`, `KTC 2023`). Draft and confirm experiment cards directly in conversation, monitor live `Log` / `Linear` convergence trajectories and reconstructed fields side by side, and export or replay entire studies.
- **Zero-Key Literature & Code Retrieval with Paper-Style Citations** — Native search and structured reading across `arXiv` (including equations, algorithms, and on-demand full-text reading), `Crossref`, and `GitHub` repositories with no external search API keys required. Answers carry inline superscript citations paired with compact hover-to-preview source badges that link directly to papers and implementations.
- **Mid-Run Steering & Condition-Linked Memory** — Redirect long-running research turns mid-flight via queued guidance or immediate redirection without losing research context. Verified experimental takeaways are stored as structured memory cards tied to their physical conditions and original runs, recalled only when premises match.
- **Approval Controls & Local / Remote SSH Compute** — Run locally on your desktop or attach over SSH to laboratory GPU servers. Control every file edit, command, and scientific run with `Ask-me`, `Auto-review`, or `Full access` approval modes.

## Workbench in Action

<p align="center">
  <img src="docs/assets/cira-workbench-ct.png" alt="CIRA Workbench running a 60-view sparse-angle LoDoPaB-CT benchmark comparing FBP, CGLS, and TV-FISTA with isolated RMSE/PSNR/SSIM metrics, reconstructed thoracic slice, and optimization dynamics" width="100%" />
  <br />
  <sub>
    Real 60-view sparse-angle <strong>LoDoPaB-CT</strong> thoracic reconstruction comparing <strong>FBP</strong> (16.54 dB), <strong>CGLS</strong> (30.40 dB), and <strong>TV-FISTA</strong> (30.24 dB, SSIM 0.6873): variational formulation and structured experiment card in the center; isolated metric table, 6-panel CT reconstruction diagnostics, and convergence trajectory in the right rail.
  </sub>
</p>

## Supported Modalities & Algorithm Ecosystem

| Modality | Representative Tasks & Methods | Algorithm Library |
| :--- | :--- | :--- |
| **CT** | Sparse-view, limited-angle & industrial CT: `FBP`, `SART`, `SIRT`, `CGLS`, `TV-FISTA`, `ADMM`, `PDHG`, `DIP`, `INR`, `DPS` (33 methods) | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **USCT** | Travel-time & wavefield sound-speed inversion: `Straight-Ray`, `Eikonal-GN`, `Full-Green Born` (4 variants), Helmholtz `FWI` | [lucian-dw/usct-benchlab](https://github.com/lucian-dw/usct-benchlab) · [WaveformInversionUST](https://github.com/lucian-dw/WaveformInversionUST) |
| **MRI** | Undersampled k-space reconstruction: `Zero-Filled`, `CG-SENSE`, `ISTA` / `FISTA`, `ADMM-TV`, `P-LORAKS` (14 methods) | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **Deconvolution** | Deblurring under explicit boundary models: `Wiener`, `Tikhonov`, `Richardson-Lucy`, `TV`, `PnP-ADMM` (14 methods) | [apricity093/imaging-lab](https://github.com/apricity093/imaging-lab) |
| **FTTT** | 2D first-arrival travel-time sound-speed tomography with neural & diffusion priors: `DIP`, `INR`, `DPS` | [zoe5xy/fttt-benchlab](https://github.com/zoe5xy/fttt-benchlab) |
| **EIT** | Absolute & difference conductivity reconstruction (`L-BFGS-B + TV`) under `CEM` & continuum boundary models | [zoe5xy/eit-banchlab](https://github.com/zoe5xy/eit-banchlab) |

## Quick Start

### Desktop Installers (Recommended)

Download prebuilt installers for **macOS**, **Windows**, and **Linux** from the [CIRA Release Page](https://lucian-dw.github.io/cira/#download) or [GitHub Releases](https://github.com/lucian-dw/cira/releases).

### Launch from Source

```sh
git clone https://github.com/lucian-dw/cira.git
cd cira
```

Run the launcher for your operating system (it prepares an isolated Python environment and opens the desktop workbench automatically):

| Platform | Command |
| :--- | :--- |
| **macOS** | Double-click `Mac.command` or run `sh Mac.command` |
| **Windows** | Double-click `Windows.cmd` |
| **Linux** | Run `sh Linux.sh` |

> If you downloaded a source-only archive without prebuilt UI assets, run `cd frontend && npm ci && npm run build` first (requires Node.js 20+). For zero-setup use, download a prebuilt installer from [GitHub Releases](https://github.com/lucian-dw/cira/releases).

On first launch, a 4-step setup guides you through choosing a research collaboration mode, selecting local or remote SSH compute, installing or attaching algorithm libraries, and connecting your LLM provider (OpenAI, Anthropic, Google Gemini, DeepSeek, or any compatible endpoint).

## Documentation

- [Desktop User Guide](docs/DESKTOP_USER_GUIDE.md) — Workspace controls, sessions, approvals, and result inspection
- [Scientific Workflows](docs/SCIENTIFIC_WORKFLOWS.md) — Experiment cards, dataset import, regional evaluation, and study replay
- [Native Desktop & Installers](docs/NATIVE_DESKTOP.md) — Platform prerequisites, updates, and desktop packaging
- [Architecture & Development](docs/ARCHITECTURE.md) — System overview and contributor guide ([Maintenance Guide](docs/DEVELOPMENT.md))

## Citation

If CIRA contributes to your research or publications, please cite it using [CITATION.cff](CITATION.cff) or the BibTeX entry below:

```bibtex
@software{cira2026,
  author  = {Wu, Dalong and Xia, Wenzhou and Gao, Dongxu and Zhao, Xiyuan and Xu, Jingbo and Ye, Bangguo and Cao, Xiang and Ding, Qiaoqiao and Liang, Jingwei and Zhang, Xiaoqun},
  title   = {CIRA: Computational Imaging Research Agent},
  version = {1.0.0},
  year    = {2026},
  url     = {https://github.com/lucian-dw/cira}
}
```

## License

CIRA is open-source software licensed under the [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE).

For proprietary or closed-source commercial licensing inquiries, please contact the authors (see [NOTICE](NOTICE)).
