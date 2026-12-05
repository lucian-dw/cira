/* CIRA — Computational Imaging Research Agent
 * Streamlined bilingual data, RELEASE_CONFIG, 2 authentic scientific workbench cases
 * (LoDoPaB-CT 60-View Sparse CT & DPS Literature/Code Search), hierarchical Agent Loop
 * inspector notes, and 4 concise algorithm library specifications.
 *
 * Chinese mode deliberately uses natural academic CN/EN mixed phrasing
 * (keeping universal terms like USCT, CT, MRI, FTTT, EIT, Log/Linear,
 * Context, Control, Experiment Memory, and solver abbreviations intact).
 *
 * Exposes window.CIRA_DATA.
 */
(function (global) {
  'use strict';

  /* =========================================================================
   * 1. RELEASE_CONFIG — Single source of truth for installers & BibTeX
   * ========================================================================= */
  var RELEASE_CONFIG = {
    version: '1.0.0',
    releaseDate: '2026-12-05',
    siteUrl: 'https://lucian-dw.github.io/cira/',
    repoUrl: 'https://github.com/lucian-dw/cira',
    releasesUrl: 'https://github.com/lucian-dw/cira/releases',
    tagUrl: 'https://github.com/lucian-dw/cira/releases/tag/v1.0.0',
    platformOrder: ['macos', 'windows', 'linux'],
    platforms: {
      macos: {
        id: 'macos',
        label: { en: 'macOS', zh: 'macOS' },
        shortLabel: { en: 'macOS', zh: 'macOS' },
        filename: 'CIRA-1.0.0-macOS-arm64.dmg',
        url: 'https://github.com/lucian-dw/cira/releases/download/v1.0.0/CIRA-1.0.0-macOS-arm64.dmg',
        portableFilename: 'CIRA-1.0.0-macOS-arm64.zip',
        portableUrl: 'https://github.com/lucian-dw/cira/releases/download/v1.0.0/CIRA-1.0.0-macOS-arm64.zip',
        portableLabel: { en: 'Portable .zip', zh: '便携 .zip' },
        arch: 'Apple Silicon (arm64)',
        metaLine: 'v1.0.0 · arm64',
        heroMeta: 'v1.0.0 · Apple Silicon',
        heroCta: { en: 'Download for macOS', zh: '下载 macOS 版' },
        launcher: 'sh Mac.command',
        downloadBtn: { en: 'Download .dmg', zh: '下载 .dmg' },
        sourceLines: [
          'git clone https://github.com/lucian-dw/cira.git',
          'cd cira',
          'sh Mac.command'
        ],
        sourceCommand: 'git clone https://github.com/lucian-dw/cira.git\ncd cira\nsh Mac.command'
      },
      windows: {
        id: 'windows',
        label: { en: 'Windows', zh: 'Windows' },
        shortLabel: { en: 'Windows', zh: 'Windows' },
        filename: 'CIRA-1.0.0-Windows-x86_64-Setup.exe',
        url: 'https://github.com/lucian-dw/cira/releases/download/v1.0.0/CIRA-1.0.0-Windows-x86_64-Setup.exe',
        portableFilename: 'CIRA-1.0.0-Windows-x86_64.zip',
        portableUrl: 'https://github.com/lucian-dw/cira/releases/download/v1.0.0/CIRA-1.0.0-Windows-x86_64.zip',
        portableLabel: { en: 'Portable .zip', zh: '便携 .zip' },
        arch: 'x86_64',
        metaLine: 'v1.0.0 · x86_64',
        heroMeta: 'v1.0.0 · Windows x86_64',
        heroCta: { en: 'Download for Windows', zh: '下载 Windows 版' },
        launcher: 'Windows.cmd',
        downloadBtn: { en: 'Download .exe', zh: '下载 .exe' },
        sourceLines: [
          'git clone https://github.com/lucian-dw/cira.git',
          'cd cira',
          'Windows.cmd'
        ],
        sourceCommand: 'git clone https://github.com/lucian-dw/cira.git\ncd cira\nWindows.cmd'
      },
      linux: {
        id: 'linux',
        label: { en: 'Linux', zh: 'Linux' },
        shortLabel: { en: 'Linux', zh: 'Linux' },
        filename: 'CIRA-1.0.0-Linux-x86_64.tar.gz',
        url: 'https://github.com/lucian-dw/cira/releases/download/v1.0.0/CIRA-1.0.0-Linux-x86_64.tar.gz',
        arch: 'x86_64',
        metaLine: 'v1.0.0 · x86_64',
        heroMeta: 'v1.0.0 · Linux x86_64',
        heroCta: { en: 'Download for Linux', zh: '下载 Linux 版' },
        launcher: 'sh Linux.sh',
        downloadBtn: { en: 'Download .tar.gz', zh: '下载 .tar.gz' },
        sourceLines: [
          'git clone https://github.com/lucian-dw/cira.git',
          'cd cira',
          'sh Linux.sh'
        ],
        sourceCommand: 'git clone https://github.com/lucian-dw/cira.git\ncd cira\nsh Linux.sh'
      }
    },
    footerLinks: [
      { label: { en: 'Release v1.0.0', zh: 'v1.0.0 发布页' }, url: 'https://github.com/lucian-dw/cira/releases/tag/v1.0.0' },
      { label: { en: 'All Releases', zh: '全部版本' }, url: 'https://github.com/lucian-dw/cira/releases' },
      { label: { en: 'Issues', zh: '问题反馈' }, url: 'https://github.com/lucian-dw/cira/issues' }
    ],
    repositories: [
      {
        id: 'cira',
        name: 'lucian-dw/cira',
        url: 'https://github.com/lucian-dw/cira',
        role: { en: 'CIRA workbench', zh: 'CIRA 主工作台' }
      },
      {
        id: 'imaging-lab',
        name: 'apricity093/imaging-lab',
        url: 'https://github.com/apricity093/imaging-lab',
        role: { en: 'CT, MRI, Deconvolution', zh: 'CT / MRI / Deconvolution' }
      },
      {
        id: 'usct-benchlab',
        name: 'lucian-dw/usct-benchlab',
        url: 'https://github.com/lucian-dw/usct-benchlab',
        role: { en: 'Ultrasound CT', zh: 'USCT 超声 CT' }
      },
      {
        id: 'wust',
        name: 'lucian-dw/WaveformInversionUST',
        url: 'https://github.com/lucian-dw/WaveformInversionUST',
        role: { en: 'Helmholtz FWI', zh: 'Helmholtz FWI 频域反演' }
      },
      {
        id: 'fttt-benchlab',
        name: 'zoe5xy/fttt-benchlab',
        url: 'https://github.com/zoe5xy/fttt-benchlab',
        role: { en: 'FTTT', zh: 'FTTT 首波走时' }
      },
      {
        id: 'eit-banchlab',
        name: 'zoe5xy/eit-banchlab',
        url: 'https://github.com/zoe5xy/eit-banchlab',
        role: { en: 'EIT', zh: 'EIT 电阻抗层析' }
      }
    ],
    bibtex: [
      '@software{cira2026,',
      '  author  = {Dalong Wu and Wenzhou Xia and Dongxu Gao and Xiyuan Zhao and Jingbo Xu and Bangguo Ye and Xiang Cao and Qiaoqiao Ding and Jingwei Liang and Xiaoqun Zhang},',
      '  title   = {CIRA: Computational Imaging Research Agent},',
      '  version = {1.0.0},',
      '  license = {AGPL-3.0},',
      '  year    = {2026},',
      '  url     = {https://github.com/lucian-dw/cira}',
      '}'
    ].join('\n')
  };

  /* =========================================================================
   * 2. Concise Bilingual UI Copy (EN default + Natural Mixed CN/EN)
   * ========================================================================= */
  var i18n = {
    en: {
      skipLink: 'Skip to main content',
      nav: {
        demo: 'Demo',
        loop: 'Agent Loop',
        libraries: 'Libraries',
        guarantees: 'Why CIRA',
        download: 'Download'
      },
      hero: {
        title: 'Computational Imaging Research Agent',
        subtitle: 'A research agent workbench for computational imaging.',
        primaryCta: 'Download CIRA',
        secondaryCta: 'Agent walkthrough',
        scrollCue: 'Scroll to explore workbench'
      },
      wb: {
        openProject: 'Open project',
        searchPlaceholder: 'Search…',
        archiveAria: 'Archived sessions',
        collapseSidebarAria: 'Collapse sidebar',
        navArchive: 'Research Archive',
        navLibraries: 'Algorithm Libraries',
        navRuntime: 'Runtime',
        navSetup: 'Setup Guide',
        navApi: 'API Connections',
        navApiReady: 'Connected',
        topDatasetBoard: 'Dataset Board',
        topPersona: 'Researcher',
        topProgress: 'Progress',
        previewTag: 'Scripted replay',
        thinkingLabel: 'Resolving catalog & physics conventions…',
        composerPlaceholder: 'Ask a research question or launch a benchmark…',
        composerAttachAria: 'Attach data or image',
        composerNewExp: 'New Experiment',
        composerSendAria: 'Send prompt',
        composerStopAria: 'Stop replay',
        composerContextTooltip: 'Context window',
        composerPolicies: ['Ask-me', 'Auto-review', 'Full access'],
        composerModels: ['Claude Sonnet 4.6 · High', 'GPT-5.4 · Medium', 'Gemini 3.1 Pro · High'],
        railTabExp: 'Experiments',
        railTabCode: 'Code & Commands',
        railCloseAria: 'Close inspector rail',
        gtIsolated: 'Ground-truth isolated',
        stages: ['Prepare', 'Solve', 'Evaluate', 'Panels'],
        metricsTitle: 'Core metrics',
        colMethod: 'Method',
        colPsnr: 'PSNR',
        colSsim: 'SSIM',
        colRmse: 'RMSE',
        colStatus: 'Stop reason',
        trajectoryTitle: 'Convergence trajectory',
        scaleLog: 'Log',
        scaleLinear: 'Linear',
        fieldTitle: 'Reconstructed field',
        compareFbp: 'FBP',
        compareTvfista: 'TV-FISTA',
        copyReply: 'Copy',
        copiedReply: 'Copied',
        openOriginal: 'Open source',
        sourcesVerifiedTitle: 'Public sources verified',
        sourcesReceiptLabel: 'Zero-Key Web Harness · Read-only audit',
        sourcesReceiptCount: '3 public sources verified',
        mobileTabAssets: 'Projects',
        mobileTabStream: 'Conversation',
        mobileTabDiagnostics: 'Inspector'
      },
      ctrl: {
        act1: '1 Catalog',
        act2: '2 Live solve',
        act3: '3 Verdict & memory',
        play: 'Play',
        pause: 'Pause',
        replay: 'Replay',
        replayIntro: 'Replay intro'
      },
      cases: {
        ct: 'Sparse CT',
        search: 'DPS Search'
      },
      loop: {
        title: 'An agent loop built for real experiments',
        subtitle: 'The model handles reasoning; isolated domain engines handle solving, evaluation, and memory.',
        pause: 'Pause',
        resume: 'Resume',
        replay: 'Replay flow',
        legendFlow: 'Execution & loop flow',
        legendRecall: 'State & memory recall',
        inspectorAuto: 'Playing flow',
        inspectorPinned: 'Selected module',
        inspectorOverview: 'Full panorama',
        overviewKind: 'Overview',
        overviewTitle: 'One turn of the loop',
        overviewDetail: 'Select a module or domain to read its role. Replay to trace the turn again.'
      },
      libraries: {
        title: 'Four algorithm libraries across six domains',
        subtitle: '71 reconstruction methods (114 variants), each with an explicit forward operator and physical units.',
        rowBenchmarks: 'Benchmarks',
        rowSource: 'Repository',
        viewGithub: 'Open on GitHub',
        principleHeading: 'Shared mathematical principle',
        spotlightLabel: 'Selected method',
        backToList: 'Algorithms',
        openRepoAria: 'Open repository on GitHub'
      },
      why: {
        title: 'Why CIRA for inverse problems',
        subtitle: 'Four capabilities built directly into the agent runtime.',
        colFeature: 'Capability',
        colGeneric: 'Generic agent',
        colCira: 'CIRA',
        rows: [
          {
            icon: 'conventions',
            title: 'Explicit physics',
            genericPoints: [
              'Axis order and units drift between scripts',
              'FFT scaling and grid rules stay implicit'
            ],
            ciraPoints: [
              'Checks geometry, units, and boundary upfront',
              'Locks centered unitary FFT and m/s, S/m units'
            ]
          },
          {
            icon: 'isolation',
            title: 'Ground-truth isolation',
            genericPoints: [
              'Shared workspace risks implicit truth leakage',
              'Applies synthetic metrics to real tank data'
            ],
            ciraPoints: [
              'Solvers see public observations only',
              'Real-data runs omit fabricated PSNR/SSIM'
            ]
          },
          {
            icon: 'trajectory',
            title: 'Live convergence audit',
            genericPoints: [
              'Text logs blur iteration caps with convergence',
              'Mixes residuals across incompatible domains'
            ],
            ciraPoints: [
              'Streams log/linear residuals and stop reasons',
              'Splits observation axes beside the live field'
            ]
          },
          {
            icon: 'memory',
            title: 'Scoped Experiment Memory',
            genericPoints: [
              'Flat summaries leak across mismatched physics',
              'Notes detach from source runs and artifacts'
            ],
            ciraPoints: [
              'Binds modality, physics model, and domain',
              'Recalls only on match with source-run links'
            ]
          }
        ]
      },
      download: {
        title: 'Download CIRA',
        subtitle: 'Version 1.0.0 desktop installers for macOS, Windows, and Linux, or launch directly from source.',
        releaseMeta: 'v1.0.0 · 2026-12-05',
        allReleases: 'Release v1.0.0 & all assets ↗',
        sourceTitle: 'From source',
        copyCmd: 'Copy',
        copied: 'Copied',
        setupTitle: 'First-run setup',
        setupHint: 'Hover a step to preview the real setup interface; click to interact.',
        steps: [
          { num: '1', id: 'persona', short: 'Profile', title: 'Research profile', desc: 'Choose Explorer, Researcher, or Evaluator workflow style.' },
          { num: '2', id: 'env', short: 'Environment', title: 'Workspace & SSH', desc: 'Probe local CPU/GPU hardware or connect a lab SSH server.' },
          { num: '3', id: 'libs', short: 'Libraries', title: 'Imaging libraries', desc: 'Install or bind the four domain algorithm repositories.' },
          { num: '4', id: 'api', short: 'API', title: 'Model API', desc: 'Connect your model provider key to plan and run experiments.' }
        ],
        setupUi: {
          prev: 'Back',
          next: 'Continue',
          finish: 'Open workbench',
          skip: 'Configure later',
          lockedHint: 'Interactive · click controls inside',
          hoverHint: 'Preview · click step to interact',
          closeAria: 'Close setup preview',
          step0: {
            heading: 'Choose your research profile',
            sub: 'Pick a collaboration style before configuring your workspace; switch anytime.',
            personas: [
              {
                id: 'guided',
                name: 'Scientific Explorer',
                desc: 'Start from physical models and standard cases, walking through each reconstruction step.',
                outcome: 'Guided steps · Concepts'
              },
              {
                id: 'researcher',
                name: 'Inverse Researcher',
                desc: 'Reproduce papers, debug operators and adjoint checks, and iterate inversion methods.',
                outcome: 'Full params · Iteration'
              },
              {
                id: 'evaluator',
                name: 'Applied Evaluator',
                desc: 'Compare image quality and compute behavior under shared datasets and metrics.',
                outcome: 'Fair compare · Audits'
              }
            ]
          },
          step1: {
            heading: 'Workspace connection',
            sub: 'Run on this host, or connect to a lab compute server over SSH.',
            workspaceBadge: 'Active workspace · Local host · In use',
            localTab: 'Local machine',
            sshTab: 'Remote SSH',
            probeBtn: 'Re-probe hardware',
            probedBadge: 'Detected',
            metrics: [
              { label: 'Compute cores', value: '16 threads' },
              { label: 'System memory', value: '32 GB' },
              { label: 'Accelerator', value: 'CUDA / MPS / CPU' }
            ],
            workspacePathLabel: 'Data & experiment workspace',
            workspacePath: '~/cira-workspace',
            sshFields: {
              hostLabel: 'Server host',
              hostVal: 'lab-compute.local',
              portLabel: 'SSH port',
              portVal: '22',
              pathLabel: 'Remote workspace',
              pathVal: '/data/inverse-projects',
              modeLabel: 'Server mode',
              modeVal: 'Managed remote workbench',
              connectBtn: 'Next · Verify host'
            }
          },
          step2: {
            heading: 'Your imaging libraries',
            sub: 'From classical reconstruction to full-waveform inversion, bind the solvers you need.',
            runtimeNote: 'Each repository runs inside a pinned Python environment — create fresh or attach an existing checkout.',
            readyBadge: 'Verified',
            pendingBadge: 'Attach or install',
            libs: [
              {
                id: 'imaging-lab',
                name: 'imaging-lab',
                domains: 'CT, MRI, Deconvolution · 61 methods',
                statusLabel: 'Verified',
                runtimeLabel: 'Python 3.12 · Shared env',
                ready: true
              },
              {
                id: 'usct-benchlab',
                name: 'usct-benchlab',
                domains: 'USCT + FWI · 6 methods / 9 variants',
                statusLabel: 'Verified',
                runtimeLabel: 'Python 3.12 · + WUST',
                ready: true
              },
              {
                id: 'fttt-benchlab',
                name: 'fttt-benchlab',
                domains: 'FTTT Travel-Time · 3 neural priors',
                statusLabel: 'Verified',
                runtimeLabel: 'Python 3.12 · Eikonal',
                ready: true
              },
              {
                id: 'eit-banchlab',
                name: 'eit-banchlab',
                domains: 'EIT Boundary FEM · P1 FEM / KIT4',
                statusLabel: 'Attach or install',
                runtimeLabel: 'Click to bind Python env',
                ready: false
              }
            ]
          },
          step3: {
            heading: 'Connect your model',
            sub: 'Choose a model provider and connect the API used to plan experiments and analyze runs.',
            hostLabel: 'Credential & request host',
            hostValue: 'Local host (encrypted credential store)',
            providers: ['Anthropic', 'OpenAI', 'Gemini', 'OpenAI-Compatible'],
            keyLabel: 'API Key',
            keyPlaceholder: 'sk-••••••••••••••••••••••••',
            modelLabel: 'Default main model',
            modelValue: 'claude-sonnet-4-6',
            providerModels: {
              Anthropic: 'claude-sonnet-4-6',
              OpenAI: 'gpt-5.4',
              Gemini: 'gemini-3.1-pro',
              'OpenAI-Compatible': 'custom-model-id'
            },
            note: 'You can also connect a model later and browse projects and algorithm catalogs first.'
          }
        }
      },
      footer: {
        citeTitle: 'Cite CIRA',
        copyBibtex: 'Copy BibTeX',
        copied: 'Copied',
        reposTitle: 'Repositories',
        brandLine: 'CIRA · Computational Imaging Research Agent'
      }
    },
    zh: {
      skipLink: '跳转到正文',
      nav: {
        demo: 'Demo',
        loop: 'Agent Loop',
        libraries: '算法库',
        guarantees: '核心特色',
        download: '下载'
      },
      hero: {
        title: '计算成像科研智能体',
        subtitle: '面向计算成像反问题的科研 Agent 工作台',
        primaryCta: '下载 CIRA',
        secondaryCta: 'Agent 运行示意',
        scrollCue: '向下滚动浏览工作台'
      },
      wb: {
        openProject: '打开项目',
        searchPlaceholder: '搜索…',
        archiveAria: '归档会话',
        collapseSidebarAria: '收起侧边栏',
        navArchive: '研究档案',
        navLibraries: '算法库',
        navRuntime: '运行环境',
        navSetup: '引导设置',
        navApi: 'API 连接',
        navApiReady: '已就绪',
        topDatasetBoard: '数据看板',
        topPersona: '反问题研究者',
        topProgress: '实验进度',
        previewTag: '演示回放',
        thinkingLabel: '正在检索算法目录与物理口径…',
        composerPlaceholder: '输入研究问题或发起反演对照实验…',
        composerAttachAria: '添加数据或图像附件',
        composerNewExp: '新建实验',
        composerSendAria: '发送研究问题',
        composerStopAria: '停止演示回放',
        composerContextTooltip: '上下文占用',
        composerPolicies: ['Ask-me', 'Auto-review', 'Full access'],
        composerModels: ['Claude Sonnet 4.6 · High', 'GPT-5.4 · Medium', 'Gemini 3.1 Pro · High'],
        railTabExp: '实验',
        railTabCode: '代码与命令',
        railCloseAria: '关闭右侧栏',
        gtIsolated: '真值隔离',
        stages: ['准备输入', '数值求解', '隔离评估', '诊断面板'],
        metricsTitle: '核心指标对照',
        colMethod: '方法',
        colPsnr: 'PSNR',
        colSsim: 'SSIM',
        colRmse: 'RMSE',
        colStatus: '停止状态',
        trajectoryTitle: '实时收敛轨迹',
        scaleLog: 'Log',
        scaleLinear: 'Linear',
        fieldTitle: '重建衰减场',
        compareFbp: 'FBP',
        compareTvfista: 'TV-FISTA',
        copyReply: '复制',
        copiedReply: '已复制',
        openOriginal: '打开原文',
        sourcesVerifiedTitle: '已核验公开来源切片',
        sourcesReceiptLabel: '零配置科研联网 · 只读核验回执',
        sourcesReceiptCount: '已核验 3 处公开来源',
        mobileTabAssets: '项目与资产',
        mobileTabStream: '对话流',
        mobileTabDiagnostics: '实验与来源'
      },
      ctrl: {
        act1: '1 算法目录',
        act2: '2 实时求解',
        act3: '3 结论与归档',
        play: '播放',
        pause: '暂停',
        replay: '重播',
        replayIntro: '重播开场'
      },
      cases: {
        ct: 'Sparse CT',
        search: 'DPS 检索'
      },
      loop: {
        title: '为科研实验打造的 Agent 闭环',
        subtitle: '让大模型专注推理与决策，把求解、隔离评测与记忆沉淀交给领域引擎。',
        pause: '暂停',
        resume: '继续',
        replay: '重播流程',
        legendFlow: 'Execution & loop flow',
        legendRecall: 'State & memory recall',
        inspectorAuto: '流程推进中',
        inspectorPinned: '当前检视模块',
        inspectorOverview: '全景视图',
        overviewKind: 'Overview',
        overviewTitle: 'CIRA 单轮闭环全景',
        overviewDetail: '点击模块或成像域查看其作用；点「重播流程」再走一轮。'
      },
      libraries: {
        title: '四套算法库，覆盖六大计算成像域',
        subtitle: '71 种重建算法（114 个变体），每种都有显式的正演算子与物理量纲。',
        rowBenchmarks: '基准与算例',
        rowSource: '代码仓库',
        viewGithub: '访问 GitHub',
        principleHeading: '共同数学原理',
        spotlightLabel: '当前算法要点',
        backToList: '返回算法列表',
        openRepoAria: '在 GitHub 打开代码仓库'
      },
      why: {
        title: '专为成像反问题打造的科研工作台',
        subtitle: '四个为反问题科研原生打造的运行能力，每一条都能在上方演示中直接看到。',
        colFeature: '核心能力',
        colGeneric: '通用 Agent',
        colCira: 'CIRA',
        rows: [
          {
            icon: 'conventions',
            title: '显式物理口径',
            genericPoints: [
              '脚本间容易混用轴序、量纲与边界',
              'FFT 缩放与网格约定常被隐式省略'
            ],
            ciraPoints: [
              '求解前强制核验几何、量纲与边界模型',
              '统一中心化酉 FFT 与物理单位口径'
            ]
          },
          {
            icon: 'isolation',
            title: '真值隔离评测',
            genericPoints: [
              '求解与评估共用目录，易隐式过拟合',
              '实测无真值时仍套用合成指标脚本'
            ],
            ciraPoints: [
              '求解器仅读取公开观测，全程隔离真值',
              '实测算例自动禁止输出合成 PSNR/SSIM'
            ]
          },
          {
            icon: 'trajectory',
            title: '实时收敛诊断',
            genericPoints: [
              '纯文本日志难以区分停滞与真收敛',
              '不同物理观测域的残差混在同一曲线'
            ],
            ciraPoints: [
              'Log / Linear 实时残差流与明确停止原因',
              '按原生观测域自动分轴并同步重建场'
            ]
          },
          {
            icon: 'memory',
            title: '条件化实验记忆',
            genericPoints: [
              '扁平总结容易跨正演模型错误套用经验',
              '调参结论脱离源运行，难以复盘追溯'
            ],
            ciraPoints: [
              '经验卡绑定模态、物理模型与观测域',
              '仅在前提匹配时召回，每条附源运行指针'
            ]
          }
        ]
      },
      download: {
        title: '下载 CIRA',
        subtitle: '1.0.0 版本提供三端桌面安装包，或直接在同排复制命令从源码启动。',
        releaseMeta: 'v1.0.0 · 2026-12-05',
        allReleases: 'v1.0.0 发布详情与全部安装包 ↗',
        sourceTitle: '从源码启动',
        copyCmd: '复制',
        copied: '已复制',
        setupTitle: '首次启动引导',
        setupHint: '悬停即可预览真实引导界面，点击锁定并体验内部交互',
        steps: [
          { num: '1', id: 'persona', short: '角色', title: '研究画像', desc: '在探索者、研究者与评估者协作模式间切换。' },
          { num: '2', id: 'env', short: '环境', title: '运行环境', desc: '探测本机硬件规格，或连接实验室 SSH 算力服务器。' },
          { num: '3', id: 'libs', short: '算法库', title: '成像算法库', desc: '一键安装或绑定四套领域重建算法库与 Python 环境。' },
          { num: '4', id: 'api', short: 'API', title: '模型 API', desc: '连接模型服务商与 API Key，开启首次实验卡片。' }
        ],
        setupUi: {
          prev: '上一步',
          next: '继续',
          finish: '进入工作台',
          skip: '稍后配置',
          lockedHint: '已锁定 · 可点击内部控件体验',
          hoverHint: '预览模式 · 点击步骤卡片锁定交互',
          closeAria: '关闭引导预览',
          step0: {
            heading: '选择你的研究画像',
            sub: '选择协作方式，继续配置环境；之后可随时切换。',
            personas: [
              {
                id: 'guided',
                name: '科学计算探索者',
                desc: '从物理模型与标准算例开始，理解每一步重建。',
                outcome: '逐步引导 · 解释原理'
              },
              {
                id: 'researcher',
                name: '反问题研究者',
                desc: '复现论文、调试算子与伴随检验，迭代反演方法。',
                outcome: '完整参数 · 实验迭代'
              },
              {
                id: 'evaluator',
                name: '应用评估者',
                desc: '在统一数据与指标下，对比成像质量与计算表现。',
                outcome: '公平对比 · 结果解读'
              }
            ]
          },
          step1: {
            heading: '工作空间连接',
            sub: '在当前宿主运行，或连接实验室的 SSH 服务器。',
            workspaceBadge: '当前工作台 · 本机 · 正在使用',
            localTab: '本地电脑',
            sshTab: '服务器 SSH',
            probeBtn: '重新探测硬件',
            probedBadge: '已探测',
            metrics: [
              { label: '计算核心', value: '16 线程' },
              { label: '系统内存', value: '32 GB' },
              { label: '加速设备', value: 'CUDA / MPS / CPU' }
            ],
            workspacePathLabel: '数据与实验工作区',
            workspacePath: '~/cira-workspace',
            sshFields: {
              hostLabel: '服务器地址',
              hostVal: 'lab-compute.local',
              portLabel: 'SSH 端口',
              portVal: '22',
              pathLabel: '远端项目目录',
              pathVal: '/data/inverse-projects',
              modeLabel: '服务器用途',
              modeVal: '完整远程工作台 · 推荐',
              connectBtn: '下一步 · 核验服务器'
            }
          },
          step2: {
            heading: '你的成像算法库',
            sub: '从经典重建到全波形反演，为研究选择合适的方法。',
            runtimeNote: '每套算法库绑定独立隔离的 Python 运行环境，可一键创建或关联已有源码目录。',
            readyBadge: '环境已验证',
            pendingBadge: '关联或新建环境',
            libs: [
              {
                id: 'imaging-lab',
                name: 'imaging-lab',
                domains: 'CT / MRI / 反卷积 · 61 种方法',
                statusLabel: '环境已验证',
                runtimeLabel: 'Python 3.12 · 共享环境',
                ready: true
              },
              {
                id: 'usct-benchlab',
                name: 'usct-benchlab',
                domains: 'USCT / FWI · 6 种方法 / 9 变体',
                statusLabel: '环境已验证',
                runtimeLabel: 'Python 3.12 · 含 WUST',
                ready: true
              },
              {
                id: 'fttt-benchlab',
                name: 'fttt-benchlab',
                domains: 'FTTT 首波走时 · 3 种神经/扩散先验',
                statusLabel: '环境已验证',
                runtimeLabel: 'Python 3.12 · Eikonal',
                ready: true
              },
              {
                id: 'eit-banchlab',
                name: 'eit-banchlab',
                domains: 'EIT 电阻抗层析 · P1 FEM / KIT4',
                statusLabel: '关联或新建环境',
                runtimeLabel: '点击绑定 Python 环境',
                ready: false
              }
            ]
          },
          step3: {
            heading: '连接你的模型',
            sub: '选择模型服务商，连接用于规划实验与分析结果的 API。',
            hostLabel: '密钥保存与请求位置',
            hostValue: '当前宿主（本机加密凭据库）',
            providers: ['Anthropic', 'OpenAI', 'Gemini', 'OpenAI-Compatible'],
            keyLabel: 'API Key',
            keyPlaceholder: 'sk-••••••••••••••••••••••••',
            modelLabel: '默认主模型',
            modelValue: 'claude-sonnet-4-6',
            providerModels: {
              Anthropic: 'claude-sonnet-4-6',
              OpenAI: 'gpt-5.4',
              Gemini: 'gemini-3.1-pro',
              'OpenAI-Compatible': 'custom-model-id'
            },
            note: '也可以稍后连接模型，先浏览项目与成像算法目录。'
          }
        }
      },
      footer: {
        citeTitle: '引用 CIRA',
        copyBibtex: '复制 BibTeX',
        copied: '已复制',
        reposTitle: '相关开源仓库',
        brandLine: 'CIRA · Computational Imaging Research Agent'
      }
    }
  };

  /* =========================================================================
   * 3. Two Authentic Scientific Workbench Cases
   *    - Case 1 (ct): Real LoDoPaB-CT 60-view sparse-angle benchmark (FBP / CGLS / TV-FISTA)
   *    - Case 2 (search): Zero-Key arXiv + GitHub DPS literature/code retrieval & citations
   * ========================================================================= */
  var cases = {
    ct: {
      id: 'ct',
      kind: 'experiment',
      defaultRailTab: 'experiments',
      projectName: 'LoDoPaB_CT_Study',
      modalityTag: 'CT',
      shortSessionName: {
        en: 'LoDoPaB-CT 60-View Sparse CT',
        zh: 'LoDoPaB-CT 60-View Sparse CT'
      },
      sessionTitle: {
        en: 'LoDoPaB-CT 60-View Sparse CT',
        zh: 'LoDoPaB-CT 60-View Sparse CT'
      },
      actLabels: {
        en: ['1 Catalog', '2 Live solve', '3 Verdict & memory'],
        zh: ['1 算法目录', '2 实时求解', '3 结论与归档']
      },
      prompt: {
        en: 'Compare FBP, CGLS, and TV-FISTA on LoDoPaB-CT thoracic slice (test/10, 362×362, 60-view parallel beam + 1% Gaussian noise) with live convergence and PSNR / SSIM / RMSE.',
        zh: '在 LoDoPaB-CT 胸部切片（test/10，362×362，60 视角稀疏采样 + 1% 高斯噪声）上对比 FBP、CGLS 与 TV-FISTA，评估条纹伪影抑制、数值收敛轨迹以及 PSNR / SSIM / RMSE。'
      },
      thinkingText: {
        en: 'Resolving imaging-lab CT catalog & locking parallel_2d geometry…',
        zh: '正在解析 imaging-lab CT 目录并锁定 parallel_2d 几何契约…'
      },
      trace: {
        runningLabel: {
          en: 'Inspecting imaging-lab CT solvers & geometry…',
          zh: '正在核验 imaging-lab CT 求解器与几何契约…'
        },
        doneSummary: {
          en: 'Resolved imaging-lab catalog · 3 CT solvers',
          zh: '已解析 imaging-lab 目录 · 3 种 CT 求解器'
        },
        elapsed: '1.4s',
        library: 'imaging-lab',
        solvers: ['FBP (parallel_2d)', 'CGLS (35 iters)', 'TV-FISTA (40 iters)'],
        contractChips: ['parallel_2d', '60 views', '362×362', '1% Gaussian noise'],
        note: {
          en: 'Verified shared parallel-beam Radon forward/adjoint operators on lodopab_ct_test_010_sparse60; solver workspace isolated from ground-truth reference.',
          zh: '已核验 lodopab_ct_test_010_sparse60 的平行束线积分正演/伴随算子，求解目录与真值评测全程隔离。'
        }
      },
      experimentCard: {
        datasetLine: {
          en: 'CT sinogram · lodopab_ct_test_010_sparse60 · parallel_2d line integral',
          zh: 'CT 投影数据 · lodopab_ct_test_010_sparse60 · parallel_2d 线积分投影'
        },
        statusRunning: { en: 'Running', zh: '运行中' },
        statusDone: { en: 'Completed · 5/5 stages', zh: '已完成 · 5/5 阶段' },
        stageLabels: {
          en: ['Prepare', 'Solve', 'Evaluate', 'Panels'],
          zh: ['准备输入', '数值求解', '隔离评估', '诊断面板']
        },
        rows: [
          {
            id: 'fbp',
            method: 'FBP',
            sub: 'parallel_2d · 0.20s',
            psnr: '16.54',
            ssim: '0.3981',
            rmse: '0.1489',
            stopReason: 'direct_reconstruction_valid',
            stopShort: { en: 'direct_valid', zh: 'direct_valid' },
            bestPsnr: false,
            bestSsim: false,
            bestRmse: false,
            revealAt: 0.14
          },
          {
            id: 'cgls',
            method: 'CGLS',
            sub: 'parallel_2d · 35 iters',
            psnr: '30.40',
            ssim: '0.6787',
            rmse: '0.03019',
            stopReason: 'maximum_iterations_reached',
            stopShort: { en: 'max_iters (35)', zh: 'max_iters (35)' },
            bestPsnr: true,
            bestSsim: false,
            bestRmse: true,
            revealAt: 0.84
          },
          {
            id: 'tvfista',
            method: 'TV-FISTA',
            sub: 'isotropic TV · x ≥ 0 · 40 iters',
            psnr: '30.24',
            ssim: '0.6873',
            rmse: '0.03077',
            stopReason: 'maximum_iterations_reached',
            stopShort: { en: 'max_iters (40)', zh: 'max_iters (40)' },
            bestPsnr: false,
            bestSsim: true,
            bestRmse: false,
            revealAt: 0.99
          }
        ]
      },
      reply: {
        formulaKey: 'ct_tv_fista',
        lead: {
          en: 'Completed isolated 60-view LoDoPaB-CT (test/10, 362×362) comparison: CGLS attains the lowest RMSE (0.03019) and highest PSNR (30.40 dB), while non-negative isotropic TV-FISTA suppresses sparse-angle streaks to reach the top SSIM (0.6873):',
          zh: '已完成 LoDoPaB-CT（test/10，362×362，60 视角）真值隔离三算法对照：CGLS 取得最低 RMSE（0.03019）与最高 PSNR（30.40 dB），非负各向同性 TV-FISTA 有效抑制条纹伪影并取得最高 SSIM（0.6873）：'
        },
        conclusion: {
          en: 'Analytical FBP (16.54 dB, 0.20s) suffers severe 60-view radial streaking; TV-FISTA preserves thoracic vascular and vertebral sharpness while lowering objective value from 3.05e+7 to 789.76. Benchmark record archived to Research Archive.',
          zh: '解析 FBP（16.54 dB，0.20s）存在显著 60 视角放射状条纹；TV-FISTA 在将目标函数由 3.05e+7 降至 789.76 的同时保持肺血管与椎体锐度，结论已写入研究档案。'
        },
        copyText: {
          en: 'LoDoPaB-CT (test/10, 60-view parallel_2d): FBP 16.54 dB / SSIM 0.3981 / RMSE 0.1489 (0.20s); CGLS 30.40 dB / SSIM 0.6787 / RMSE 0.03019 (35 iters, obj 2.23e+6 -> 22.61); TV-FISTA 30.24 dB / SSIM 0.6873 / RMSE 0.03077 (40 iters, obj 3.05e+7 -> 789.76).',
          zh: 'LoDoPaB-CT（test/10，60 视角 parallel_2d）实测：FBP 16.54 dB / SSIM 0.3981 / RMSE 0.1489（0.20s）；CGLS 30.40 dB / SSIM 0.6787 / RMSE 0.03019（35 步，目标 2.23e+6 -> 22.61）；TV-FISTA 30.24 dB / SSIM 0.6873 / RMSE 0.03077（40 步，目标 3.05e+7 -> 789.76）。'
        }
      },
      fieldUnit: { en: 'norm. μ [a.u.]', zh: '归一化 μ' },
      fieldCaption: {
        en: 'LoDoPaB-CT test/10 thoracic slice (362×362) · click FBP / TV-FISTA to compare streak removal.',
        zh: 'LoDoPaB-CT test/10 胸部切片（362×362）· 点击 FBP / TV-FISTA 直接切换去条纹对照。'
      },
      trajectories: {
        defaultDomain: 'line_integral',
        domainOrder: ['line_integral'],
        domains: {
          line_integral: {
            key: 'line_integral',
            tabLabel: { en: 'Normalized objective', zh: '归一化目标函数' },
            axisLabel: { en: 'f(k) / f(0)', zh: 'f(k) / f(0)' },
            xLabel: { en: 'Iteration (1 → 40)', zh: '迭代步数 (1 → 40)' },
            maxSteps: 40,
            logFloor: 1e-5,
            xTicks: [0, 10, 20, 30, 40],
            series: [
              {
                id: 'cgls',
                label: 'CGLS (35 iters)',
                color: '#17694c',
                dash: '',
                endStep: 35,
                objStart: '2.23e+6',
                objEnd: '22.61',
                stopKind: 'converged',
                stopBadge: { en: '2.23e+6 → 22.61', zh: '2.23e+6 → 22.61' },
                values: [
                  1.0, 0.24, 0.068, 0.021, 0.0074, 0.0029, 0.00125, 0.00058,
                  0.00029, 0.000155, 0.000089, 0.000054, 0.000035, 0.0000235,
                  0.0000168, 0.0000130, 0.0000110, 0.0000101
                ]
              },
              {
                id: 'tvfista',
                label: 'TV-FISTA (40 iters)',
                color: '#3c6e71',
                dash: '4 3',
                endStep: 40,
                objStart: '3.05e+7',
                objEnd: '789.76',
                stopKind: 'converged',
                stopBadge: { en: '3.05e+7 → 789.76', zh: '3.05e+7 → 789.76' },
                values: [
                  1.0, 0.31, 0.105, 0.038, 0.0145, 0.0059, 0.0026, 0.00122,
                  0.00062, 0.00034, 0.000195, 0.000118, 0.000076, 0.000052,
                  0.000039, 0.0000315, 0.0000278, 0.0000259
                ]
              }
            ]
          }
        }
      },
      /* Read-only command log shown if user manually clicks "Code & Commands" tab on Case 1 */
      codeCommands: [
        {
          kind: 'command',
          badge: 'imaging-lab',
          title: 'parallel_2d · 60-view operator check',
          meta: 'exit 0 · 0.18s',
          snippet: 'adjoint_err = |<Ax, y> - <x, A*y>| / ||Ax||||y|| = 1.4e-7\nshape = (362, 362) · angles = 60 · noise = 1.0% Gaussian'
        },
        {
          kind: 'command',
          badge: 'isolated-eval',
          title: 'FBP / CGLS / TV-FISTA isolated metrics',
          meta: 'exit 0 · 3/3 valid',
          snippet: 'FBP:      PSNR 16.54 dB | SSIM 0.3981 | RMSE 0.1489 (0.20s)\nCGLS:     PSNR 30.40 dB | SSIM 0.6787 | RMSE 0.03019 (35 iters)\nTV-FISTA: PSNR 30.24 dB | SSIM 0.6873 | RMSE 0.03077 (40 iters)'
        }
      ]
    },

    search: {
      id: 'search',
      kind: 'research',
      defaultRailTab: 'code',
      projectName: 'Diffusion_CT_Review',
      modalityTag: 'Search',
      shortSessionName: {
        en: 'DPS Literature & Code Search',
        zh: 'DPS 文献与源码检索'
      },
      sessionTitle: {
        en: 'DPS Literature & Code Search',
        zh: 'DPS 文献与源码检索'
      },
      actLabels: {
        en: ['1 Web search', '2 Source audit', '3 Cited answer'],
        zh: ['1 联网检索', '2 原文核验', '3 论文级引用']
      },
      prompt: {
        en: 'Search arXiv and GitHub for Diffusion Posterior Sampling (DPS) on sparse-view CT, derive the posterior score approximation, and cite the paper and official implementation.',
        zh: '检索 Diffusion Posterior Sampling (DPS) 用于稀疏角 CT 重建的论文与官方源码，推导似然梯度近似并附上可直达的文献与代码引用。'
      },
      thinkingText: {
        en: 'Querying arXiv & GitHub via Zero-Key Web Harness…',
        zh: '正在通过零配置科研联网检索 arXiv 与 GitHub 公开来源…'
      },
      trace: {
        runningLabel: {
          en: 'Searching arXiv & GitHub and fetching public sources…',
          zh: '正在检索并核对公开论文与代码仓…'
        },
        doneSummary: {
          en: 'Searched and verified 3 public sources',
          zh: '已检索并核对 3 处公开来源'
        },
        elapsed: '5.8s',
        searchCard: {
          tool: 'web_search',
          query: 'Diffusion Posterior Sampling sparse-view CT arXiv GitHub',
          badge: { en: 'arXiv + GitHub · 6 hits', zh: 'arXiv + GitHub · 6 条命中' },
          hits: [
            { tag: 'arXiv', title: 'Chung et al. (ICLR 2023) — Diffusion Posterior Sampling for General Noisy Inverse Problems', id: 'arXiv:2209.14687' },
            { tag: 'GitHub', title: 'DPS2022/diffusion-posterior-sampling — Official PyTorch implementation', id: 'conditioning_methods.py' },
            { tag: 'arXiv', title: 'Leuschner et al. (Sci. Data 2021) — LoDoPaB-CT Benchmark Dataset', id: 'arXiv:1910.01113' }
          ]
        },
        fetchCards: [
          {
            tool: 'web_fetch',
            kind: 'paper',
            sourceType: 'arXiv HTML',
            locator: 'arXiv:2209.14687 · §3.1',
            title: 'Diffusion Posterior Sampling for General Noisy Inverse Problems',
            url: 'https://arxiv.org/abs/2209.14687',
            excerpt: {
              en: 'Section 3.1 applies Tweedie’s formula x̂₀(xₜ) = (xₜ + σₜ² s_θ(xₜ, t)) / √ᾱₜ to approximate intractable p(y | xₜ) ≈ p(y | x̂₀(xₜ)) under Gaussian measurement noise.',
              zh: 'Section 3.1 通过 Tweedie 公式计算后验均值估计 x̂₀(xₜ)，将难解似然 p(y | xₜ) 近似为 p(y | x̂₀(xₜ)) 并沿反向扩散步回传测量梯度。'
            }
          },
          {
            tool: 'web_fetch',
            kind: 'code',
            sourceType: 'GitHub',
            locator: 'guided_diffusion/conditioning_methods.py · L74-L98',
            title: 'DPS2022/diffusion-posterior-sampling',
            url: 'https://github.com/DPS2022/diffusion-posterior-sampling',
            excerpt: {
              en: 'PosteriorSampling.conditioning(): computes difference = measurement - operator.forward(x_0_hat), norm = torch.linalg.norm(difference), and backpropagates norm_grad = autograd.grad(norm, x_prev).',
              zh: 'PosteriorSampling.conditioning() 计算测量残差 norm = ‖y − A(x̂₀)‖₂，通过 autograd.grad 对 xₜ 求导并按步长 ζ 施加似然引导修正。'
            }
          }
        ]
      },
      citations: [
        {
          index: 1,
          key: 'dps-paper',
          kind: 'paper',
          meta: 'arXiv:2209.14687 · ICLR 2023',
          shortAuthor: 'Chung et al. (ICLR 2023)',
          title: 'Diffusion Posterior Sampling for General Noisy Inverse Problems',
          url: 'https://arxiv.org/abs/2209.14687'
        },
        {
          index: 2,
          key: 'dps-code',
          kind: 'code',
          meta: 'GitHub · conditioning_methods.py',
          shortAuthor: 'DPS2022/diffusion-posterior-sampling',
          title: 'Official PyTorch implementation (guided_diffusion/conditioning_methods.py)',
          url: 'https://github.com/DPS2022/diffusion-posterior-sampling'
        },
        {
          index: 3,
          key: 'lodopab-paper',
          kind: 'paper',
          meta: 'arXiv:1910.01113 · Sci. Data 2021',
          shortAuthor: 'Leuschner et al. (Sci. Data 2021)',
          title: 'LoDoPaB-CT, a benchmark dataset for low-dose computed tomography reconstruction',
          url: 'https://arxiv.org/abs/1910.01113'
        }
      ],
      reply: {
        formulaKey: 'dps_score',
        /* Structured segments allow clean inline superscript citation anchors [1],[2],[3] without raw innerHTML injection */
        leadSegments: {
          en: [
            { text: 'In Diffusion Posterior Sampling (DPS), conditioning a pre-trained score model on noisy sparse-view CT measurements requires approximating the intractable time-dependent likelihood score via Tweedie’s posterior mean ' },
            { text: 'x̂₀(xₜ)' , code: true },
            { text: ' ' },
            { cite: 1 },
            { text: ':' }
          ],
          zh: [
            { text: '在 Diffusion Posterior Sampling (DPS) 中，将预训练扩散分数模型用于含噪稀疏角 CT 反演时，核心是借助 Tweedie 后验均值估计 ' },
            { text: 'x̂₀(xₜ)', code: true },
            { text: ' 近似难以解析计算的时变似然分数 ' },
            { cite: 1 },
            { text: '：' }
          ]
        },
        bodySegments: {
          en: [
            { text: 'In the official PyTorch implementation (' },
            { text: 'conditioning_methods.py', code: true },
            { text: '), each reverse step backpropagates the residual norm through the denoiser Jacobian and applies a step-size scaling ζ ' },
            { cite: 2 },
            { text: '. When benchmarking sparse-view CT on ' },
            { text: 'LoDoPaB-CT', strong: true },
            { text: ', matching the exact parallel-beam Radon geometry and dynamic range prevents prior-operator mismatch ' },
            { cite: 3 },
            { text: '.' }
          ],
          zh: [
            { text: '在官方 PyTorch 实现（' },
            { text: 'conditioning_methods.py', code: true },
            { text: '）中，每步反向采样对残差范数通过去噪网络雅可比回传梯度并按步长 ζ 更新 ' },
            { cite: 2 },
            { text: '；在 ' },
            { text: 'LoDoPaB-CT', strong: true },
            { text: ' 稀疏角基准上复现时，须严格对齐平行束 Radon 几何与线性衰减量程，避免先验与正演算子失配 ' },
            { cite: 3 },
            { text: '。' }
          ]
        },
        copyText: {
          en: 'DPS posterior score approximation: ∇_{x_t} log p(y|x_t) ≈ -(1/σ²) ∇_{x_t} ||y - A(x̂_0(x_t))||_2^2. Sources: [1] Chung et al. (ICLR 2023, arXiv:2209.14687); [2] DPS2022/diffusion-posterior-sampling (conditioning_methods.py); [3] Leuschner et al. (Sci. Data 2021, arXiv:1910.01113).',
          zh: 'DPS 似然梯度近似：∇_{x_t} log p(y|x_t) ≈ -(1/σ²) ∇_{x_t} ||y - A(x̂_0(x_t))||_2^2。引用来源：[1] Chung et al. (ICLR 2023, arXiv:2209.14687)；[2] DPS2022/diffusion-posterior-sampling (conditioning_methods.py)；[3] Leuschner et al. (Sci. Data 2021, arXiv:1910.01113)。'
        }
      },
      /* Right rail verified public source slices (Code & Commands tab) */
      sourceSlices: [
        {
          citeIndex: 1,
          kind: 'paper',
          badge: 'arXiv:2209.14687 §3.1',
          host: 'arxiv.org',
          url: 'https://arxiv.org/abs/2209.14687',
          title: {
            en: 'Likelihood score via Tweedie mean x̂₀(xₜ)',
            zh: '基于 Tweedie 均值 x̂₀(xₜ) 的似然分数近似'
          },
          excerpt: {
            en: 'Approximates p(y | xₜ) ≈ p(y | x̂₀(xₜ)) with Jensen gap bounded by measurement operator Lipschitz constant.',
            zh: '以 p(y | x̂₀(xₜ)) 近似 p(y | xₜ)，Jensen 误差界由正演算子 Lipschitz 常数控制。'
          }
        },
        {
          citeIndex: 2,
          kind: 'code',
          badge: 'conditioning_methods.py',
          host: 'L74-L98',
          url: 'https://github.com/DPS2022/diffusion-posterior-sampling',
          title: {
            en: 'PosteriorSampling.conditioning() autograd step',
            zh: 'PosteriorSampling.conditioning() 似然梯度步'
          },
          excerpt: {
            en: 'norm = torch.linalg.norm(y - A(x0_hat)); x_t -= scale * autograd.grad(norm, x_prev)[0]',
            zh: 'norm = torch.linalg.norm(y - A(x0_hat)); x_t -= scale * autograd.grad(norm, x_prev)[0]'
          },
          isCode: true
        },
        {
          citeIndex: 3,
          kind: 'paper',
          badge: 'arXiv:1910.01113 · Radon',
          host: 'arxiv.org',
          url: 'https://arxiv.org/abs/1910.01113',
          title: {
            en: 'LoDoPaB-CT parallel-beam geometry contract',
            zh: 'LoDoPaB-CT 平行束 Radon 几何与量程说明'
          },
          excerpt: {
            en: '362×362 cropped thoracic slices, linear attenuation scaled to [0, 1], 2D parallel-beam line integral operator.',
            zh: '362×362 胸部切片，线性衰减系数归一化至 [0, 1]，二维平行束线积分正演。'
          }
        }
      ],
      trajectories: {
        defaultDomain: 'none',
        domainOrder: [],
        domains: {}
      }
    }
  };

  /* =========================================================================
   * 4. Hierarchical Agent Loop Nodes (Always English on diagram; bilingual inspector)
   *    Modeled directly on the user's System Architecture diagram.
   * ========================================================================= */
  var loopSequence = [
    { node: 'context', wire: 'context-model' },
    { node: 'model', wire: 'model-control' },
    { node: 'control', wire: 'control-security' },
    { node: 'security', wire: 'security-registry' },
    { node: 'registry', wire: 'registry-scientific' },
    { node: 'scientific', wire: 'scientific-results' },
    { node: 'results', wire: 'results-state' },
    { node: 'state', wire: 'state-memory' },
    { node: 'memory', wire: 'memory-context' }
  ];

  var loopNodes = {
    context: {
      title: 'Context',
      kind: { en: 'Orchestration', zh: 'Orchestration' },
      detail: {
        en: 'Assembles project rules, session history, and condition-matched Experiment Memory before each model step.',
        zh: '每轮推理前汇聚项目规则、压缩会话历史与匹配当前物理条件的 Experiment Memory。'
      }
    },
    model: {
      title: 'Model',
      kind: { en: 'Reasoning', zh: 'Reasoning' },
      detail: {
        en: 'Reasons over inverse-problem theory and proposes the next experiment draft, tool action, or grounded reply.',
        zh: '结合反问题理论与当前证据，提出下一步实验方案、工具调用或有依据的分析回复。'
      }
    },
    control: {
      title: 'Control',
      kind: { en: 'Runtime hub', zh: 'Runtime hub' },
      detail: {
        en: 'Dispatches tracked calls, manages wait/resume on long solver runs, and records explicit stop reasons.',
        zh: '统一调度持久任务、管理耗时反演的暂停与续接，并分列记录数值收敛与预算停止原因。'
      }
    },
    respond: {
      title: 'Respond or Stop',
      kind: { en: 'Turn exit', zh: 'Turn exit' },
      detail: {
        en: 'Returns a grounded answer with run citations, metrics, and figure pointers—or stops cleanly without extra calls.',
        zh: '输出附带运行编号、定量指标与图表指针的可溯源结论，或在条件满足时干净结束本轮。'
      }
    },
    security: {
      title: 'Security (Allow / Ask / Deny)',
      kind: { en: 'Policy gate', zh: 'Policy gate' },
      detail: {
        en: 'Checks data visibility, workspace scope, and approval policy before routing any tool or compute call.',
        zh: '在任何工具或算力调度前校验数据可见性、工作区边界与人工确认策略（Allow / Ask / Deny）。'
      }
    },
    registry: {
      title: 'Tool Registry',
      kind: { en: 'Routing layer', zh: 'Routing layer' },
      detail: {
        en: 'Discovers domain contracts on demand, validates parameter schemas, and routes calls to general or scientific executors.',
        zh: '按需发现算法与工具参数契约，校验合法性后路由至通用工具或科学计算工作流。'
      }
    },
    general: {
      title: 'General Tools',
      kind: { en: 'Workspace tools', zh: 'Workspace tools' },
      detail: {
        en: 'Handles project files, shell commands, and remote SSH compute sessions under the same policy boundary.',
        zh: '在同一授权边界下完成项目代码读写、命令执行与远程 SSH 算力节点协作。'
      }
    },
    scientific: {
      title: 'Scientific Execution & Algorithm Library',
      kind: { en: 'Core engine', zh: 'Core engine' },
      detail: {
        en: 'Runs Draft & Confirm -> Prepare -> Reconstruct -> Evaluate over pinned isolated runtimes across 6 imaging domains (71 algorithms).',
        zh: '在锁定隔离环境中推进 Draft & Confirm -> Prepare -> Reconstruct -> Evaluate，直连 6 大成像域 71 种算法。'
      }
    },
    results: {
      title: 'Results & Receipts',
      kind: { en: 'Evidence output', zh: 'Evidence output' },
      detail: {
        en: 'Collects live numerical trajectories, ground-truth-isolated metrics, diagnostic figures, and execution receipts.',
        zh: '汇聚实时数值收敛轨迹、真值隔离评估指标、诊断图像与工具回执，回流至 State 与下一轮 Context。'
      }
    },
    state: {
      title: 'State & Provenance',
      kind: { en: 'Durable store', zh: 'Durable store' },
      detail: {
        en: 'Persists session history, run snapshots, metrics, and full audit trails so long tasks survive restarts.',
        zh: '持久化保存会话记录、运行快照、评估指标与审计链路，支持长程任务断点恢复。'
      }
    },
    memory: {
      title: 'Experiment Memory',
      kind: { en: 'Scoped knowledge', zh: 'Scoped knowledge' },
      detail: {
        en: 'Stores verified evidence cards bound to modality, physics model, observation domain, and source run refs.',
        zh: '沉淀绑定成像域、物理模型、观测域与源运行指针的条件化经验卡，按前提精准召回。'
      }
    },
    'domain-ct': {
      title: 'CT — X-ray projections',
      kind: { en: 'imaging-lab · 33 methods', zh: 'imaging-lab · 33 算法' },
      detail: {
        en: '2D/3D parallel, fan, cone, and truncated industrial CT: FBP/FDK, OS-SART, MLEM, TV-FISTA, PDHG, and 15 neural/diffusion solvers.',
        zh: '覆盖 2D/3D 平行束、扇束、锥束与工业截断 CT，含解析、代数、统计、变分与 15 种深度/扩散方法。'
      }
    },
    'domain-usct': {
      title: 'USCT — Acoustic wavefields',
      kind: { en: 'usct-benchlab · 6 methods / 9 variants', zh: 'usct-benchlab · 6 算法 / 9 变体' },
      detail: {
        en: 'Four acoustic modeling levels from straight-ray CGLS/SIRT/SART and bent-ray Eikonal-GN to Born and multi-frequency Helmholtz FWI.',
        zh: '贯通直线射线、程函弯曲射线 Eikonal-GN、WKB/Full-Green Born 散射与多频 Helmholtz FWI 四级物理模型。'
      }
    },
    'domain-fttt': {
      title: 'FTTT — First-arrival times',
      kind: { en: 'fttt-benchlab · 3 methods', zh: 'fttt-benchlab · 3 算法' },
      detail: {
        en: 'Differentiable 2D Eikonal travel-time solver coupled with DIP (SkipUNet), INR (SIREN), and DPS diffusion priors.',
        zh: '基于可微二维程函走时正演，耦合 DIP、INR (SIREN) 与 DPS 扩散先验探索稀疏阵元声速重建。'
      }
    },
    'domain-eit': {
      title: 'EIT — Boundary voltages',
      kind: { en: 'eit-banchlab · P1 FEM + L-BFGS-B + TV', zh: 'eit-banchlab · P1 FEM 伴随' },
      detail: {
        en: '2D Calderón boundary inversion on unstructured FEM meshes with CEM vs. Continuum models and 10 real KIT4 tank cases.',
        zh: '基于非结构化 P1 有限元与精确离散伴随，支持 CEM / Continuum 与差分 / 绝对反演，内置 10 组 KIT4 实测算例。'
      }
    },
    'domain-mri': {
      title: 'MRI — Multi-coil k-space',
      kind: { en: 'imaging-lab · 14 methods', zh: 'imaging-lab · 14 算法' },
      detail: {
        en: 'Complex multi-coil Cartesian & non-Cartesian reconstruction: CG-SENSE, GRAPPA, ESPIRiT, CS-TV, CS-Wavelet, VarNet, and shared solvers.',
        zh: '面向多线圈复数 k-space 采样，涵盖 CG-SENSE、GRAPPA、ESPIRiT、CS-TV、CS-Wavelet 与共享优化内核。'
      }
    },
    'domain-deconvolution': {
      title: 'Deconvolution — Blur kernel',
      kind: { en: 'imaging-lab · 14 methods', zh: 'imaging-lab · 14 算法' },
      detail: {
        en: 'Known-PSF and blind deconvolution: Wiener-Hunt, Richardson-Lucy, RL-TV, TV-ADMM, Hyper-Laplacian, Blind-DCP, and Blind-L0.',
        zh: '区分已知 PSF 与盲反卷积，包含 Wiener-Hunt、RL/RL-TV、Hyper-Laplacian、Blind-DCP 与 Blind-L0。'
      }
    }
  };

  /* =========================================================================
   * 5. Four Algorithm Libraries (KaTeX LaTeX + Exact Harness Domain Families)
   * ========================================================================= */
  var libraries = {
    'imaging-lab': {
      id: 'imaging-lab',
      name: 'imaging-lab',
      domainsShort: { en: 'CT, MRI, Deconvolution', zh: 'CT / MRI / Deconvolution' },
      countShort: { en: '61 methods', zh: '61 种算法' },
      repoUrl: 'https://github.com/apricity093/imaging-lab',
      repoLabel: 'github.com/apricity093/imaging-lab',
      repoShort: 'apricity093/imaging-lab',
      subtabs: {
        ct: {
          label: { en: 'CT (33)', zh: 'CT (33)' },
          equationHtml: '<span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:0.625em;vertical-align:-0.1944em;"></span><span class="mord mathnormal" style="margin-right:0.0359em;">y</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.8778em;vertical-align:-0.1944em;"></span><span class="mord mathcal">R</span><span class="mord mathnormal">μ</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">+</span><span class="mspace" style="margin-right:0.2222em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.4306em;"></span><span class="mord mathnormal">ε</span></span></span></span>',
          equationNote: {
            en: '2D/3D parallel, fan, cone, and truncated industrial CT.',
            zh: '2D/3D 平行束、扇束、锥束与工业截断 CT 线积分模型。'
          },
          families: [
            {
              key: 'ct.analytical',
              label: { en: 'Analytical', zh: '解析重建' },
              methods: [{ name: 'FBP' }, { name: 'FDK' }]
            },
            {
              key: 'ct.algebraic',
              label: { en: 'Algebraic & Krylov', zh: '代数与最小二乘' },
              methods: [
                { name: 'CG' }, { name: 'CGLS' }, { name: 'LSQR' },
                { name: 'Landweber' }, { name: 'SIRT' }, { name: 'SART' }, { name: 'OS-SART' }
              ]
            },
            {
              key: 'ct.statistical',
              label: { en: 'Statistical', zh: '统计重建' },
              methods: [{ name: 'MLEM' }, { name: 'OSEM' }]
            },
            {
              key: 'ct.regularization',
              label: { en: 'Regularization & Opt.', zh: '正则化与优化' },
              methods: [
                { name: 'Tikhonov' }, { name: 'FISTA' }, { name: 'TV-FISTA' },
                { name: 'ADMM' }, { name: 'PDHG' }
              ]
            },
            {
              key: 'ct.constrained_tv',
              label: { en: 'Constrained TV', zh: '约束全变分' },
              methods: [{ name: 'Constrained PDHG' }, { name: 'ASD-POCS-TV' }]
            },
            {
              key: 'ct.deep_diffusion',
              label: { en: 'Deep & Diffusion', zh: '深度学习与扩散' },
              methods: [
                { name: 'DIP' }, { name: 'INR' }, { name: 'DPS' }, { name: 'Budgeted DPS' },
                { name: 'MCG' }, { name: 'ΠGDM' }, { name: 'DDIM-DDS' }, { name: 'DMPlug' },
                { name: 'RED-Diff' }, { name: 'HybridReg' }, { name: 'PSLD' }, { name: 'ReSample' },
                { name: 'DiffStateGrad' }, { name: 'pMF-DDS' }, { name: 'pMF-LoRA-DDS' }
              ]
            }
          ],
          benchmarks: {
            en: 'Shepp-Logan phantoms, LoDoInd low-dose slices, industrial truncated projections.',
            zh: 'Shepp-Logan 体模、LoDoInd 低剂量切片与工业截断投影算例。'
          }
        },
        mri: {
          label: { en: 'MRI (14)', zh: 'MRI (14)' },
          equationHtml: '<span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:0.625em;vertical-align:-0.1944em;"></span><span class="mord"><span class="mord mathnormal" style="margin-right:0.0359em;">y</span><span class="msupsub"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.1514em;"><span style="top:-2.55em;margin-left:-0.0359em;margin-right:0.05em;"><span class="pstrut" style="height:2.7em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mathnormal mtight">c</span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.15em;"><span></span></span></span></span></span></span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1em;vertical-align:-0.25em;"></span><span class="mord mathnormal" style="margin-right:0.109em;">M</span><span class="mord mathcal" style="margin-right:0.0993em;">F</span><span class="mopen">(</span><span class="mord"><span class="mord mathnormal" style="margin-right:0.0576em;">S</span><span class="msupsub"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.1514em;"><span style="top:-2.55em;margin-left:-0.0576em;margin-right:0.05em;"><span class="pstrut" style="height:2.7em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mathnormal mtight">c</span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.15em;"><span></span></span></span></span></span></span><span class="mord mathnormal">x</span><span class="mclose">)</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">+</span><span class="mspace" style="margin-right:0.2222em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.625em;vertical-align:-0.1944em;"></span><span class="mord"><span class="mord mathnormal">ε</span><span class="msupsub"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.1514em;"><span style="top:-2.55em;margin-left:0em;margin-right:0.05em;"><span class="pstrut" style="height:2.7em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mathnormal mtight">c</span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.15em;"><span></span></span></span></span></span></span><span class="mpunct">,</span><span class="mspace" style="margin-right:1em;"></span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mord mathnormal">c</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.8778em;vertical-align:-0.1944em;"></span><span class="mord">1</span><span class="mpunct">,</span><span class="mspace" style="margin-right:0.1667em;"></span><span class="minner">…</span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mpunct">,</span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mord"><span class="mord mathnormal" style="margin-right:0.109em;">N</span><span class="msupsub"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.1514em;"><span style="top:-2.55em;margin-left:-0.109em;margin-right:0.05em;"><span class="pstrut" style="height:2.7em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mathnormal mtight">c</span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.15em;"><span></span></span></span></span></span></span></span></span></span>',
          equationNote: {
            en: 'Multi-coil complex k-space with centered unitary FFT.',
            zh: '多线圈复数 k-space 采样，统一中心化酉 FFT 约定。'
          },
          families: [
            {
              key: 'mri.parallel',
              label: { en: 'Parallel Imaging', zh: '基线与并行成像' },
              methods: [
                { name: 'Zero-Filled' }, { name: 'CG-SENSE' },
                { name: 'GRAPPA' }, { name: 'ESPIRiT' }
              ]
            },
            {
              key: 'mri.cs',
              label: { en: 'Compressed Sensing', zh: '稀疏正则化' },
              methods: [{ name: 'CS-TV' }, { name: 'CS-Wavelet' }]
            },
            {
              key: 'mri.algebraic',
              label: { en: 'Algebraic & Opt.', zh: '代数与优化' },
              methods: [
                { name: 'CG' }, { name: 'CGLS' }, { name: 'LSQR' },
                { name: 'Landweber' }, { name: 'FISTA' }, { name: 'ADMM' }, { name: 'PDHG' }
              ]
            },
            {
              key: 'mri.learned',
              label: { en: 'Learned', zh: '学习型重建' },
              methods: [{ name: 'VarNet' }]
            }
          ],
          benchmarks: {
            en: 'MR Shepp-Logan tissue phantoms under Cartesian and non-Cartesian trajectories.',
            zh: '笛卡尔与非笛卡尔采样轨迹下的 MR Shepp-Logan 组织体模。'
          }
        },
        deconvolution: {
          label: { en: 'Deconvolution (14)', zh: 'Deconvolution (14)' },
          equationHtml: '<span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:0.625em;vertical-align:-0.1944em;"></span><span class="mord mathnormal" style="margin-right:0.0359em;">y</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.6944em;"></span><span class="mord mathnormal">h</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">∗</span><span class="mspace" style="margin-right:0.2222em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.6667em;vertical-align:-0.0833em;"></span><span class="mord mathnormal">x</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">+</span><span class="mspace" style="margin-right:0.2222em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.4306em;"></span><span class="mord mathnormal">ε</span></span></span></span>',
          equationNote: {
            en: 'Known-PSF and blind spatial convolution (periodic / zero boundary).',
            zh: '已知 PSF 与盲卷积退化模型（区分周期与零延拓边界）。'
          },
          families: [
            {
              key: 'deconv.analytical',
              label: { en: 'Analytical & Poisson', zh: '解析与泊松反卷积' },
              methods: [{ name: 'Wiener-Hunt' }, { name: 'Richardson-Lucy' }, { name: 'RL-TV' }]
            },
            {
              key: 'deconv.variational',
              label: { en: 'Variational', zh: '正则化与非凸先验' },
              methods: [
                { name: 'TV-ADMM' }, { name: 'Hyper-Laplacian' },
                { name: 'ADMM' }, { name: 'PDHG' }, { name: 'FISTA' }
              ]
            },
            {
              key: 'deconv.algebraic',
              label: { en: 'Algebraic', zh: '代数与最小二乘' },
              methods: [{ name: 'CG' }, { name: 'CGLS' }, { name: 'LSQR' }, { name: 'Landweber' }]
            },
            {
              key: 'deconv.blind',
              label: { en: 'Blind', zh: '盲反卷积' },
              methods: [{ name: 'Blind-DCP' }, { name: 'Blind-L0' }]
            }
          ],
          benchmarks: {
            en: '2D/3D optical PSF deblurring and unknown-kernel blind restoration suites.',
            zh: '2D/3D 光学 PSF 去模糊与未知核盲复原基准。'
          }
        }
      }
    },

    'usct-benchlab': {
      id: 'usct-benchlab',
      name: 'usct-benchlab',
      domainsShort: { en: 'Ultrasound CT + FWI', zh: 'USCT 超声 CT + FWI' },
      countShort: { en: '6 methods · 9 variants', zh: '6 种算法 · 9 变体' },
      repoUrl: 'https://github.com/lucian-dw/usct-benchlab',
      repoLabel: 'github.com/lucian-dw/usct-benchlab',
      repoShort: 'lucian-dw/usct-benchlab',
      domainBadge: { en: 'USCT + FWI · 4 physical tiers', zh: 'USCT + FWI · 四级物理模型' },
      companionRepo: {
        url: 'https://github.com/lucian-dw/WaveformInversionUST',
        label: 'WaveformInversionUST',
        shortLabel: 'WaveformInversionUST'
      },
      equationHtml: '<span class="lib-eq-line"><span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:1em;vertical-align:-0.25em;"></span><span class="mord">∣∇</span><span class="mord mathnormal" style="margin-right:0.1132em;">τ</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mclose">)</span><span class="mord">∣</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1.3651em;vertical-align:-0.52em;"></span><span class="mord"><span class="mopen nulldelimiter"></span><span class="mfrac"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.8451em;"><span style="top:-2.655em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mathnormal mtight">c</span><span class="mopen mtight">(</span><span class="mord mathnormal mtight" style="margin-right:0.0278em;">r</span><span class="mclose mtight">)</span></span></span></span><span style="top:-3.23em;"><span class="pstrut" style="height:3em;"></span><span class="frac-line" style="border-bottom-width:0.04em;"></span></span><span style="top:-3.394em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mtight">1</span></span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.52em;"><span></span></span></span></span></span><span class="mclose nulldelimiter"></span></span></span></span></span></span><span class="lib-eq-line"><span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:1.8em;vertical-align:-0.65em;"></span><span class="minner"><span class="mopen delimcenter" style="top:0em;"><span class="delimsizing size2">(</span></span><span class="mord"><span class="mord">∇</span><span class="msupsub"><span class="vlist-t"><span class="vlist-r"><span class="vlist" style="height:0.8141em;"><span style="top:-3.063em;margin-right:0.05em;"><span class="pstrut" style="height:2.7em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight">2</span></span></span></span></span></span></span></span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">+</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mord"><span class="mopen nulldelimiter"></span><span class="mfrac"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:1.0179em;"><span style="top:-2.655em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mathnormal mtight">c</span><span class="mopen mtight">(</span><span class="mord mathnormal mtight" style="margin-right:0.0278em;">r</span><span class="mclose mtight"><span class="mclose mtight">)</span><span class="msupsub"><span class="vlist-t"><span class="vlist-r"><span class="vlist" style="height:0.7463em;"><span style="top:-2.786em;margin-right:0.0714em;"><span class="pstrut" style="height:2.5em;"></span><span class="katex-sizing reset-size3 size1 mtight"><span class="mord mtight">2</span></span></span></span></span></span></span></span></span></span></span><span style="top:-3.23em;"><span class="pstrut" style="height:3em;"></span><span class="frac-line" style="border-bottom-width:0.04em;"></span></span><span style="top:-3.394em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mtight"><span class="mord mathnormal mtight" style="margin-right:0.0359em;">ω</span><span class="msupsub"><span class="vlist-t"><span class="vlist-r"><span class="vlist" style="height:0.8913em;"><span style="top:-2.931em;margin-right:0.0714em;"><span class="pstrut" style="height:2.5em;"></span><span class="katex-sizing reset-size3 size1 mtight"><span class="mord mtight">2</span></span></span></span></span></span></span></span></span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.52em;"><span></span></span></span></span></span><span class="mclose nulldelimiter"></span></span><span class="mclose delimcenter" style="top:0em;"><span class="delimsizing size2">)</span></span></span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mord mathnormal">u</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mpunct">;</span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mord mathnormal" style="margin-right:0.0359em;">ω</span><span class="mclose">)</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1em;vertical-align:-0.25em;"></span><span class="mord">−</span><span class="mord mathnormal" style="margin-right:0.1076em;">f</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mpunct">;</span><span class="mspace" style="margin-right:0.1667em;"></span><span class="mord mathnormal" style="margin-right:0.0359em;">ω</span><span class="mclose">)</span></span></span></span></span>',
      equationNote: {
        en: 'Four acoustic modeling levels from straight-ray optics to 2D Helmholtz FWI.',
        zh: '贯穿直线射线、程函弯曲射线、Born 散射到二维 Helmholtz FWI 四级物理模型。'
      },
      families: [
        {
          key: 'usct.straight_ray',
          label: { en: 'Straight-Ray ToF', zh: '直线射线走时' },
          methods: [
            { name: 'CGLS', note: 'Huber IRLS' },
            { name: 'SIRT' },
            { name: 'SART' }
          ]
        },
        {
          key: 'usct.bent_ray',
          label: { en: 'Bent-Ray Eikonal', zh: '弯曲射线程函' },
          methods: [{ name: 'Eikonal-GN', note: 'Fast Marching' }]
        },
        {
          key: 'usct.born',
          label: { en: 'Born Scattering', zh: 'Born 散射反演' },
          methods: [
            { name: 'WKB Born', note: 'Fixed / Relinearized' },
            { name: 'Full-Green Born', note: 'Fixed / Relinearized' }
          ]
        },
        {
          key: 'usct.fwi',
          label: { en: 'Full-Waveform', zh: '全波形反演' },
          methods: [{ name: 'Helmholtz FWI', note: 'Multi-frequency' }]
        }
      ],
      benchmarks: {
        en: 'k-Wave time-domain simulation (CFL & PPW checks) and OpenBreastUS phantoms.',
        zh: 'k-Wave 时域仿真（前置 CFL/PPW 稳定性校验）与 OpenBreastUS 乳腺体模。'
      }
    },

    'fttt-benchlab': {
      id: 'fttt-benchlab',
      name: 'fttt-benchlab',
      domainsShort: { en: 'First-Arrival Travel-Time', zh: 'FTTT 首波走时层析' },
      countShort: { en: '3 methods', zh: '3 种算法' },
      repoUrl: 'https://github.com/zoe5xy/fttt-benchlab',
      repoLabel: 'github.com/zoe5xy/fttt-benchlab',
      repoShort: 'zoe5xy/fttt-benchlab',
      domainBadge: { en: 'FTTT · 2D Eikonal', zh: 'FTTT · 二维程函走时' },
      equationHtml: '<span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:1em;vertical-align:-0.25em;"></span><span class="mord">∣∇</span><span class="mord mathnormal" style="margin-right:0.1132em;">τ</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mclose">)</span><span class="mord">∣</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1em;vertical-align:-0.25em;"></span><span class="mord mathnormal">s</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mclose">)</span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1.3651em;vertical-align:-0.52em;"></span><span class="mord"><span class="mopen nulldelimiter"></span><span class="mfrac"><span class="vlist-t vlist-t2"><span class="vlist-r"><span class="vlist" style="height:0.8451em;"><span style="top:-2.655em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mathnormal mtight">c</span><span class="mopen mtight">(</span><span class="mord mathnormal mtight" style="margin-right:0.0278em;">r</span><span class="mclose mtight">)</span></span></span></span><span style="top:-3.23em;"><span class="pstrut" style="height:3em;"></span><span class="frac-line" style="border-bottom-width:0.04em;"></span></span><span style="top:-3.394em;"><span class="pstrut" style="height:3em;"></span><span class="katex-sizing reset-size6 size3 mtight"><span class="mord mtight"><span class="mord mtight">1</span></span></span></span></span><span class="vlist-s">​</span></span><span class="vlist-r"><span class="vlist" style="height:0.52em;"><span></span></span></span></span></span><span class="mclose nulldelimiter"></span></span></span></span></span>',
      equationNote: {
        en: 'Differentiable 2D Eikonal travel-time forward model (absolute & differential).',
        zh: '基于二维可微程函方程正演，显式区分绝对与水参考差分走时。'
      },
      families: [
        {
          key: 'fttt.forward',
          label: { en: 'Forward Operator', zh: '可微程函正演' },
          methods: [{ name: '2D Differentiable Eikonal', note: 'Absolute & differential' }]
        },
        {
          key: 'fttt.neural',
          label: { en: 'Neural & Diffusion', zh: '神经与扩散先验' },
          methods: [
            { name: 'DIP', note: 'SkipUNet' },
            { name: 'INR', note: 'SIREN' },
            { name: 'DPS', note: 'VP-diffusion' }
          ]
        }
      ],
      benchmarks: {
        en: '2D synthetic ellipse sound-speed benchmarks under sparse ring-array coverage.',
        zh: '稀疏环阵覆盖下的二维合成椭圆声速体模基准。'
      }
    },

    'eit-banchlab': {
      id: 'eit-banchlab',
      name: 'eit-banchlab',
      domainsShort: { en: 'Electrical Impedance', zh: 'EIT 电阻抗层析' },
      countShort: { en: '1 core · 4 modes', zh: '1 核心 · 4 模式' },
      repoUrl: 'https://github.com/zoe5xy/eit-banchlab',
      repoLabel: 'github.com/zoe5xy/eit-banchlab',
      repoShort: 'zoe5xy/eit-banchlab',
      domainBadge: { en: 'EIT · 2D Calderón', zh: 'EIT · 二维 Calderón 边界' },
      equationHtml: '<span class="katex"><span class="katex-html" aria-hidden="true"><span class="katex-base"><span class="katex-strut" style="height:0.6833em;"></span><span class="mord">∇</span><span class="mspace" style="margin-right:0.2222em;"></span><span class="mbin">⋅</span><span class="mspace" style="margin-right:0.2222em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:1.2em;vertical-align:-0.35em;"></span><span class="mord"><span class="delimsizing size1">(</span></span><span class="mord mathnormal" style="margin-right:0.0359em;">σ</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mclose">)</span><span class="mord">∇</span><span class="mord mathnormal">u</span><span class="mopen">(</span><span class="mord mathnormal" style="margin-right:0.0278em;">r</span><span class="mclose">)</span><span class="mord"><span class="delimsizing size1">)</span></span><span class="mspace" style="margin-right:0.2778em;"></span><span class="mrel">=</span><span class="mspace" style="margin-right:0.2778em;"></span></span><span class="katex-base"><span class="katex-strut" style="height:0.6833em;"></span><span class="mord">0</span><span class="mspace" style="margin-right:1em;"></span><span class="mord text"><span class="mord">in </span></span><span class="mord">Ω</span></span></span></span>',
      equationNote: {
        en: '2D Calderón boundary inversion with Complete Electrode Model (CEM) vs. Continuum.',
        zh: '二维 Calderón 椭圆边界反演，支持完整电极模型 (CEM) 与 Continuum 近似。'
      },
      families: [
        {
          key: 'eit.fem',
          label: { en: 'FEM Adjoint Solver', zh: '有限元伴随求解' },
          methods: [{ name: 'L-BFGS-B + Smooth TV', note: 'P1 FEM, discrete adjoint' }]
        },
        {
          key: 'eit.models',
          label: { en: 'Models & Modes', zh: '边界与反演模式' },
          methods: [
            { name: 'CEM' }, { name: 'Continuum' },
            { name: 'Difference' }, { name: 'Absolute' }
          ]
        }
      ],
      benchmarks: {
        en: '10 real-measurement KIT4 water-tank cases (16 electrodes, 609 nodes, Hauptmann et al.).',
        zh: '内置 10 组 KIT4 实测水槽算例（16 电极、609 节点），严格遵循无像素真值评估。'
      }
    }
  };

  function t(lang, dotPath) {
    var dict = i18n[lang] || i18n.en;
    var parts = String(dotPath).split('.');
    var cur = dict;
    for (var i = 0; i < parts.length; i++) {
      if (cur && Object.prototype.hasOwnProperty.call(cur, parts[i])) {
        cur = cur[parts[i]];
      } else {
        return '';
      }
    }
    return cur;
  }

  global.CIRA_DATA = {
    RELEASE_CONFIG: RELEASE_CONFIG,
    i18n: i18n,
    t: t,
    caseOrder: ['ct', 'search'],
    cases: cases,
    loopSequence: loopSequence,
    loopNodes: loopNodes,
    libraryOrder: ['imaging-lab', 'usct-benchlab', 'fttt-benchlab', 'eit-banchlab'],
    libraries: libraries
  };
})(typeof window !== 'undefined' ? window : globalThis);
