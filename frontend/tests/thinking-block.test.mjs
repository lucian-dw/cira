import test from "node:test";
import assert from "node:assert/strict";
import {
  READ_ONLY_TOOLS,
  correlateTurnThoughts,
  extractTurnThinking,
  formatAnalysisAnswer,
  formatStepTitle,
  formatThinkingSummary,
  formatUnifiedTraceSummary,
  parseThinkBlocks,
  shouldAutoExpandTrace,
  stripThinkBlocks,
} from "../src/features/conversation/thinkingUtils.ts";

test("extracts intermediate assistant thoughts that have tool_calls and non-empty text", () => {
  const turn = {
    turn_id: "turn-1",
    finish_reason: "completed",
    partial_text: "",
  };
  const rows = [
    { message: { role: "user", text: "检查稀疏角 CT 的正则化项" } },
    {
      message: {
        role: "assistant",
        text: "先读取重建器源码，确认当前 TV 步长和停止判据。",
        tool_calls: [{ id: "c1", name: "read_file", arguments: { path: "tv_fista.py" } }],
      },
    },
    { message: { role: "tool", text: "def tv_fista(): ..." } },
    {
      message: {
        role: "assistant",
        text: "   \n  ",
        tool_calls: [{ id: "c2", name: "list_files", arguments: { path: "." } }],
      },
    },
    {
      message: {
        role: "assistant",
        text: "再运行一次伴随算子一致性检查，确认梯度没有符号错误。",
        tool_calls: [{ id: "c3", name: "run_command", arguments: { command: "pytest -q" } }],
      },
    },
    {
      message: {
        role: "assistant",
        text: "已完成检查，TV-FISTA 的伴随一致性误差为 `1.2e-11`。",
        tool_calls: [],
      },
    },
  ];

  const result = extractTurnThinking(turn, rows);
  assert.equal(result.hasOpenThink, false);
  assert.equal(result.segments.length, 2);
  assert.equal(result.segments[0].kind, "intermediate");
  assert.deepEqual(result.segments[0].tools, ["read_file"]);
  assert.match(result.segments[0].text, /确认当前 TV 步长/);
  assert.equal(result.segments[1].kind, "intermediate");
  assert.deepEqual(result.segments[1].tools, ["run_command"]);
  assert.match(result.segments[1].text, /伴随算子一致性检查/);
  assert.equal(
    result.visibleAnswer,
    "已完成检查，TV-FISTA 的伴随一致性误差为 `1.2e-11`。",
  );
});

test("parses closed <think> blocks and strips them cleanly from visible prose", () => {
  const raw = [
    "<think>",
    "比较 FBP 与 TV-FISTA 在 30 投影角下的条纹伪影。",
    "目标函数为 $\\frac{1}{2}\\|Ax-y\\|_2^2 + \\lambda \\|\\nabla x\\|_1$。",
    "</think>",
    "",
    "在 30 角度稀疏采样下，推荐以 TV-FISTA 作为主基线。",
    "",
    "<THINK>补充核对噪声水平与迭代上限。</THINK>",
    "",
    "建议先设 $\\lambda = 0.02$。",
  ].join("\n");

  const parsed = parseThinkBlocks(raw, false);
  assert.equal(parsed.hasOpenThink, false);
  assert.equal(parsed.thoughts.length, 2);
  assert.match(parsed.thoughts[0], /\\nabla x/);
  assert.equal(parsed.thoughts[1], "补充核对噪声水平与迭代上限。");
  assert.equal(
    parsed.visibleText,
    "在 30 角度稀疏采样下，推荐以 TV-FISTA 作为主基线。\n\n建议先设 $\\lambda = 0.02$。",
  );
  assert.equal(stripThinkBlocks(raw, false), parsed.visibleText);
});

test("extracts unclosed <think> block while streaming and hides raw tag from visibleAnswer", () => {
  const turn = {
    turn_id: "turn-stream",
    finish_reason: null,
    partial_text:
      "<think>正在分析 USCT 弯曲射线走时反演的正则化权重与步长衰减……",
  };

  const result = extractTurnThinking(turn, []);
  assert.equal(result.hasOpenThink, true);
  assert.equal(result.visibleAnswer, "");
  assert.equal(result.segments.length, 1);
  assert.equal(result.segments[0].kind, "think_tag");
  assert.equal(result.segments[0].streaming, true);
  assert.match(result.segments[0].text, /弯曲射线走时反演/);
});

test("does not swallow completed prose on stray unclosed <think>, but handles cancelled mid-think turns", () => {
  const strayCompleted = {
    turn_id: "turn-done",
    finish_reason: "completed",
    partial_text: "",
  };
  const completedRes = extractTurnThinking(strayCompleted, [
    {
      message: {
        role: "assistant",
        text: "正文开头。\n<think>未闭合示例标签\n正文结尾。",
        tool_calls: [],
      },
    },
  ]);
  assert.equal(completedRes.segments.length, 0);
  assert.match(completedRes.visibleAnswer, /正文结尾/);

  const cancelled = {
    turn_id: "turn-cancel",
    finish_reason: "cancelled",
    partial_text: "",
  };
  const cancelledRes = extractTurnThinking(cancelled, [
    {
      message: {
        role: "assistant",
        text: "<think>在取消前正在推导正则化参数边界",
        tool_calls: [],
      },
    },
  ]);
  assert.equal(cancelledRes.segments.length, 1);
  assert.equal(cancelledRes.visibleAnswer, "");
  assert.equal(cancelledRes.hasOpenThink, false);
});

test("preserves literal <think> tags inside fenced Markdown code blocks", () => {
  const text = [
    "下面是解析器示例：",
    "```xml",
    "<think>这是一段代码里的示例，不应被抽离</think>",
    "```",
    "~~~html",
    "<think>同样位于波浪线代码块中</think>",
    "~~~",
  ].join("\n");

  const parsed = parseThinkBlocks(text, true);
  assert.equal(parsed.thoughts.length, 0);
  assert.equal(parsed.hasOpenThink, false);
  assert.equal(parsed.visibleText, text);
});

test("handles analysis-origin JSON decision while keeping formatted Markdown readable", () => {
  const decisionJson = JSON.stringify({
    action: "experiment",
    rationale: "当前 60 角度下的 FBP 条纹伪影明显，引入 TV 正则可降低前景 RMSE。",
    hypothesis: "在保持噪声方差不变时，TV-FISTA (lambda=0.015) 将使 PSNR 提升至少 2 dB。",
    expected_observations: [
      "前景区域 RMSE 显著下降",
      "残差曲线在 80 次迭代内单调收敛",
    ],
  });

  const turn = {
    turn_id: "turn-analysis",
    origin: "analysis",
    finish_reason: "completed",
    partial_text: "",
  };
  const rows = [
    { message: { role: "assistant", text: decisionJson, tool_calls: [] } },
  ];

  const result = extractTurnThinking(turn, rows);
  assert.equal(result.segments.length, 1);
  assert.equal(result.segments[0].kind, "analysis");
  assert.match(result.segments[0].text, /核心假设：/);
  assert.match(result.segments[0].text, /分析依据：/);
  assert.match(result.segments[0].text, /前景区域 RMSE 显著下降/);

  assert.match(result.visibleAnswer, /^### 下一实验方案/);
  assert.match(result.visibleAnswer, /\*\*核心假设\*\*/);
  assert.match(result.visibleAnswer, /- 残差曲线在 80 次迭代内单调收敛/);
  assert.equal(formatAnalysisAnswer(turn, decisionJson), result.visibleAnswer);

  // Invalid JSON degrades gracefully without throwing
  const broken = extractTurnThinking(turn, [
    { message: { role: "assistant", text: "{not-json", tool_calls: [] } },
  ]);
  assert.equal(broken.segments.length, 0);
  assert.equal(broken.visibleAnswer, "{not-json");
});

test("combines intermediate tool_calls thoughts, embedded <think>, and final <think> in one turn", () => {
  const turn = {
    turn_id: "turn-combo",
    finish_reason: "completed",
    partial_text: "",
  };
  const rows = [
    {
      message: {
        role: "assistant",
        text: "<think>先确认数据维度</think>我将先检查 HDF5 数组结构。",
        tool_calls: [{ id: "c1", name: "read_file" }],
      },
    },
    {
      message: {
        role: "assistant",
        text: "<think>数据形状为 256x256，适配标准重建网格。</think>\n\n数据检查完毕，可以直接配置实验。",
        tool_calls: [],
      },
    },
  ];

  const result = extractTurnThinking(turn, rows);
  assert.equal(result.segments.length, 3);
  assert.deepEqual(
    result.segments.map((s) => s.kind),
    ["think_tag", "intermediate", "think_tag"],
  );
  assert.equal(result.visibleAnswer, "数据检查完毕，可以直接配置实验。");
});

test("returns empty segments and untouched visibleAnswer for plain no-thought turns", () => {
  const turn = {
    turn_id: "turn-plain",
    finish_reason: "completed",
    partial_text: "",
  };
  const rows = [
    { message: { role: "user", text: "什么是 Radon 变换？" } },
    {
      message: {
        role: "assistant",
        text: "Radon 变换沿不同角度直线对二维函数进行线积分。",
        tool_calls: [],
      },
    },
  ];

  const result = extractTurnThinking(turn, rows);
  assert.deepEqual(result.segments, []);
  assert.equal(result.hasOpenThink, false);
  assert.equal(
    result.visibleAnswer,
    "Radon 变换沿不同角度直线对二维函数进行线积分。",
  );
});

test("formatThinkingSummary renders accurate Chinese labels across states", () => {
  const single = [{ id: "1", kind: "think_tag", label: "思考", text: "a" }];
  const multi = [
    { id: "1", kind: "intermediate", label: "步骤推理", text: "a" },
    { id: "2", kind: "think_tag", label: "思考", text: "b" },
  ];

  assert.equal(formatThinkingSummary(single, null, true), "正在思考");
  assert.equal(formatThinkingSummary(multi, null, true), "正在推理与规划");
  assert.equal(formatThinkingSummary(single, 4.2, false), "思考过程 · 耗时 4.2s");
  assert.equal(
    formatThinkingSummary(multi, 65, false),
    "推理过程 · 2 段思路 · 耗时 1m 5s",
  );
  assert.equal(formatThinkingSummary(multi, null, false), "推理过程 · 2 段思路");
  assert.equal(formatThinkingSummary(single, 0, false), "思考过程");
});

test("correlateTurnThoughts maps reasoning 1-to-1 by call_id, group_id, and sequential tool fallback", () => {
  const turn = {
    turn_id: "turn-corr",
    finish_reason: "completed",
    partial_text: "",
  };
  const steps = [
    {
      intent_id: "i1",
      turn_id: "turn-corr",
      group_id: "g1",
      call_id: "call-a",
      call_index: 0,
      tool: "discover_algorithms",
      status: "completed",
      created: 10,
    },
    {
      intent_id: "i2",
      turn_id: "turn-corr",
      group_id: "g1",
      call_id: "call-b",
      call_index: 1,
      tool: "list_datasets",
      status: "completed",
      created: 10,
    },
    {
      intent_id: "i3",
      turn_id: "turn-corr",
      group_id: "g2",
      call_id: "call-c",
      call_index: 0,
      tool: "read_file",
      arguments: { path: "configs/ct_sparse60.yaml" },
      status: "completed",
      created: 20,
    },
    {
      intent_id: "i4",
      turn_id: "turn-corr",
      tool: "read_file",
      arguments: { path: "solver.py" },
      status: "completed",
      created: 30,
    },
    {
      intent_id: "i5",
      turn_id: "turn-corr",
      tool: "read_file",
      arguments: { path: "metrics.py" },
      status: "completed",
      created: 40,
    },
  ];
  const rows = [
    {
      group_id: "g1",
      message: {
        role: "assistant",
        text: "<think>先摸清算法库与数据集</think>我先并行检索算法目录和当前项目数据集。",
        tool_calls: [
          { id: "call-a", name: "discover_algorithms" },
          { id: "call-b", name: "list_datasets" },
        ],
      },
    },
    {
      group_id: "g2",
      message: {
        role: "assistant",
        text: "接下来读取稀疏角 CT 配置文件。",
        // Deliberately omit id to exercise group_id tier
        tool_calls: [{ name: "read_file" }],
      },
    },
    {
      // Mock row with empty text and no call_id/group_id (claims i4)
      message: {
        role: "assistant",
        text: "   ",
        tool_calls: [{ name: "read_file" }],
      },
    },
    {
      // Mock row with reasoning and no call_id/group_id (must sequentially align to i5, not i4)
      message: {
        role: "assistant",
        text: "最后核对指标计算脚本。",
        tool_calls: [{ name: "read_file" }],
      },
    },
    {
      message: {
        role: "assistant",
        text: "<think>全部前置核查完成，可以直接汇总方案。</think>\n\n已完成检索与核查。",
        tool_calls: [],
      },
    },
  ];

  const correlated = correlateTurnThoughts(turn, rows, steps);
  assert.deepEqual(correlated.stepThoughts, {
    i1: "我先并行检索算法目录和当前项目数据集。",
    i3: "接下来读取稀疏角 CT 配置文件。",
    i5: "最后核对指标计算脚本。",
  });
  assert.equal(correlated.visibleAnswer, "已完成检索与核查。");
  assert.equal(correlated.hasOpenThink, false);
  assert.equal(correlated.standaloneThoughts.length, 2);
  assert.equal(correlated.standaloneThoughts[0].kind, "think_tag");
  assert.equal(correlated.standaloneThoughts[0].beforeStepId, "i1");
  assert.equal(correlated.standaloneThoughts[0].text, "先摸清算法库与数据集");
  assert.equal(correlated.standaloneThoughts[1].kind, "think_tag");
  assert.equal(
    correlated.standaloneThoughts[1].text,
    "全部前置核查完成，可以直接汇总方案。",
  );
});

test("correlateTurnThoughts suppresses stale intermediate partial_text echo during streaming and extracts analysis rationale", () => {
  const streamingTurn = {
    turn_id: "turn-live",
    finish_reason: null,
    partial_text: "先读取 CT 算法列表。",
  };
  const liveRows = [
    {
      group_id: "g-live",
      message: {
        role: "assistant",
        text: "先读取 CT 算法列表。",
        tool_calls: [{ id: "c-live", name: "discover_algorithms" }],
      },
    },
  ];
  const liveSteps = [
    {
      intent_id: "i-live",
      group_id: "g-live",
      call_id: "c-live",
      tool: "discover_algorithms",
      status: "running",
      created: 1,
    },
  ];
  const liveRes = correlateTurnThoughts(streamingTurn, liveRows, liveSteps);
  assert.equal(liveRes.stepThoughts["i-live"], "先读取 CT 算法列表。");
  assert.equal(liveRes.visibleAnswer, "");
  assert.deepEqual(liveRes.standaloneThoughts, []);

  const analysisTurn = {
    turn_id: "turn-ana",
    origin: "analysis",
    finish_reason: "completed",
    partial_text: "",
  };
  const decisionJson = JSON.stringify({
    action: "experiment",
    rationale: "FBP 存在明显条纹伪影。",
    hypothesis: "TV-FISTA 可提升 PSNR。",
  });
  const anaRes = correlateTurnThoughts(
    analysisTurn,
    [{ message: { role: "assistant", text: decisionJson, tool_calls: [] } }],
    [],
  );
  assert.equal(anaRes.standaloneThoughts.length, 1);
  assert.equal(anaRes.standaloneThoughts[0].kind, "analysis");
  assert.match(anaRes.visibleAnswer, /^### 下一实验方案/);
});

test("shouldAutoExpandTrace stays collapsed for active, completed, waiting_for_configuration, and speculative read-only failures", () => {
  const emptySnap = { approvals: [], inspector: { commands: [] } };

  // Actively running turn -> collapsed (calm 1-line live bar)
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t1", finish_reason: null },
      [
        {
          intent_id: "i1",
          tool: "discover_algorithms",
          status: "running",
          created: 1,
        },
      ],
      emptySnap,
    ),
    false,
  );

  // Completed turn -> collapsed
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t2", finish_reason: "completed" },
      [
        {
          intent_id: "i1",
          tool: "read_file",
          status: "completed",
          created: 1,
        },
      ],
      emptySnap,
    ),
    false,
  );

  // Waiting for configuration -> collapsed
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t3", finish_reason: "waiting_for_configuration" },
      [
        {
          intent_id: "i1",
          tool: "propose_scientific_workflow",
          status: "completed",
          created: 1,
        },
      ],
      emptySnap,
    ),
    false,
  );

  // CRITICAL: Speculative read-only exploration miss (list_files("sources") -> FileNotFoundError) MUST NOT auto-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t4", finish_reason: "completed" },
      [
        {
          intent_id: "i1",
          tool: "list_files",
          arguments: { path: "sources" },
          result: { ok: false, error: "FileNotFoundError: sources" },
          status: "failed",
          created: 1,
        },
        {
          intent_id: "i2",
          tool: "read_file",
          arguments: { path: "missing.yaml" },
          status: "failed",
          created: 2,
        },
      ],
      emptySnap,
    ),
    false,
  );

  // Resolved approval does NOT force-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t5", finish_reason: "completed" },
      [{ intent_id: "i1", tool: "run_command", status: "completed", created: 1 }],
      {
        approvals: [{ intent_id: "i1", status: "approved" }],
        inspector: { commands: [] },
      },
    ),
    false,
  );

  // (a) Waiting approval finish_reason -> auto-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t6", finish_reason: "waiting_approval" },
      [{ intent_id: "i1", tool: "run_command", status: "prepared", created: 1 }],
      emptySnap,
    ),
    true,
  );

  // (a) Pending approval on step while turn still active -> auto-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t7", finish_reason: null },
      [{ intent_id: "i1", tool: "edit_file", status: "prepared", created: 1 }],
      {
        approvals: [{ intent_id: "i1", status: "awaiting_user" }],
        inspector: { commands: [] },
      },
    ),
    true,
  );

  // (b) Non-read-only step failed -> auto-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t8", finish_reason: "completed" },
      [{ intent_id: "i1", tool: "run_command", status: "failed", created: 1 }],
      emptySnap,
    ),
    true,
  );

  // (b) Non-read-only step receipt failed in inspector.commands -> auto-expand
  assert.equal(
    shouldAutoExpandTrace(
      { turn_id: "t9", finish_reason: "completed" },
      [{ intent_id: "i1", tool: "run_command", status: "completed", created: 1 }],
      {
        approvals: [],
        inspector: { commands: [{ intent_id: "i1", status: "timed_out" }] },
      },
    ),
    true,
  );

  // (b) Fatal turn finish_reason -> auto-expand
  for (const reason of ["tool_error", "runtime_error", "model_error"]) {
    assert.equal(
      shouldAutoExpandTrace(
        { turn_id: `t-${reason}`, finish_reason: reason },
        [],
        emptySnap,
      ),
      true,
    );
  }
});

test("formatUnifiedTraceSummary produces calm single-line labels across active, waiting, and completed states", () => {
  const activeTurn = { turn_id: "t-live", finish_reason: null };
  const algoStep = {
    intent_id: "i1",
    tool: "discover_algorithms",
    arguments: { library_id: "ct" },
    status: "running",
    created: 1,
  };
  const readStep = {
    intent_id: "i2",
    tool: "read_file",
    arguments: { path: "configs/ct_sparse60.yaml" },
    status: "running",
    created: 2,
  };
  const cmdStep = {
    intent_id: "i3",
    tool: "run_command",
    arguments: { command: "pytest -q" },
    status: "dispatched",
    created: 3,
  };

  assert.equal(
    formatUnifiedTraceSummary(activeTurn, [algoStep], [], algoStep),
    "正在检索算法目录",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      activeTurn,
      [algoStep, readStep],
      [],
      readStep,
    ),
    "正在读取 configs/ct_sparse60.yaml · 2 步",
  );
  assert.equal(
    formatUnifiedTraceSummary(activeTurn, [cmdStep], [], cmdStep, {
      isRemote: false,
      host: "local",
    }),
    "正在执行命令",
  );
  assert.equal(
    formatUnifiedTraceSummary(activeTurn, [cmdStep], [], cmdStep, {
      isRemote: true,
      host: "im2",
    }),
    "正在远程执行命令",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      activeTurn,
      [],
      [{ id: "th1", kind: "think_tag", label: "正在思考", text: "...", streaming: true }],
      null,
    ),
    "正在思考",
  );

  // Finished / waiting states
  assert.equal(
    formatUnifiedTraceSummary(
      { turn_id: "t-ap", finish_reason: "waiting_approval" },
      [cmdStep],
      [],
    ),
    "等待权限确认",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      { turn_id: "t-cfg", finish_reason: "waiting_for_configuration" },
      [algoStep, readStep],
      [],
    ),
    "等待配置实验",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      { turn_id: "t-done", finish_reason: "completed" },
      [algoStep, readStep, cmdStep],
      [],
    ),
    "已完成 3 个步骤",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      { turn_id: "t-think-only", finish_reason: "completed" },
      [],
      [{ id: "th2", kind: "think_tag", label: "思考记录", text: "推导过程" }],
    ),
    "已记录思路",
  );
});

test("web_search and web_fetch are read-only and format concise scholarly source titles", () => {
  assert.equal(READ_ONLY_TOOLS.has("web_search"), true);
  assert.equal(READ_ONLY_TOOLS.has("web_fetch"), true);

  assert.deepEqual(
    formatStepTitle(
      { intent_id: "w1", tool: "web_search", arguments: { query: "DPS 2209.14687" }, status: "completed", created: 1 },
      false,
    ),
    { verb: "检索文献", subject: "DPS 2209.14687" },
  );
  assert.deepEqual(
    formatStepTitle(
      {
        intent_id: "w2",
        tool: "web_fetch",
        arguments: { url: "https://arxiv.org/html/2209.14687v2", focus: "Algorithm 1" },
        status: "running",
        created: 2,
      },
      true,
    ),
    { verb: "正在读取来源", subject: "arXiv:2209.14687v2 · Algorithm 1" },
  );
  assert.deepEqual(
    formatStepTitle(
      {
        intent_id: "w3",
        tool: "web_fetch",
        arguments: {
          url: "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/conditioning_methods.py",
        },
        status: "completed",
        created: 3,
      },
      false,
    ),
    { verb: "读取来源", subject: "DPS2022/diffusion-posterior-sampling · conditioning_methods.py" },
  );

  // read_context_artifact resolves human-readable web source title + char range instead of raw UUID.
  assert.deepEqual(
    formatStepTitle(
      {
        intent_id: "w4",
        tool: "read_context_artifact",
        arguments: { artifact_id: "artifact-934f700baa8b4c5d9aa41f369bc3a815", offset: 14000, limit: 8000 },
        result: {
          value: {
            canonical_url: "https://arxiv.org/html/2209.14687v4",
            next_offset: 22000,
            untrusted_external_web: true,
          },
        },
        status: "completed",
        created: 4,
      },
      false,
    ),
    { verb: "继续读取", subject: "arXiv:2209.14687v4 · 14k–22k" },
  );

  // Completed & active web trace summaries expose source count and live web target cleanly.
  const webSteps = [
    { intent_id: "w1", tool: "web_search", arguments: { query: "DPS" }, status: "completed", created: 1 },
    {
      intent_id: "w2",
      tool: "web_fetch",
      arguments: { url: "https://arxiv.org/html/2209.14687v4" },
      result: { value: { canonical_url: "https://arxiv.org/html/2209.14687v4", untrusted_external_web: true } },
      status: "completed",
      created: 2,
    },
    {
      intent_id: "w3",
      tool: "web_fetch",
      arguments: { url: "https://github.com/DPS2022/diffusion-posterior-sampling/blob/main/guided_diffusion/condition_methods.py" },
      result: { value: { canonical_url: "https://raw.githubusercontent.com/DPS2022/diffusion-posterior-sampling/main/guided_diffusion/condition_methods.py", untrusted_external_web: true } },
      status: "completed",
      created: 3,
    },
  ];
  assert.equal(
    formatUnifiedTraceSummary({ turn_id: "t-web-done", finish_reason: "completed" }, webSteps, []),
    "已检索并核对 2 处来源",
  );
  assert.equal(
    formatUnifiedTraceSummary(
      { turn_id: "t-web-live", finish_reason: null },
      [webSteps[0], { ...webSteps[1], status: "dispatched" }],
      [],
      { ...webSteps[1], status: "dispatched" },
    ),
    "正在读取 arXiv:2209.14687v4 · 2 步",
  );
});
