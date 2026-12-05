/** Terminal delivery includes runtime notices, not only provider final messages. */
const notices: Record<string, string> = {
  completed: "本轮已结束，但未生成结果说明。执行记录已保留，可继续请求总结。",
  waiting_approval: "等待权限审批；已完成的执行记录已保留。",
  needs_input: "需要补充信息或确认研究草案后继续。",
  waiting_for_configuration: "工作流草稿已保存，请在工作流面板检查并确认。",
  waiting_for_command: "命令正在执行，完成后将接回当前会话。",
  waiting_for_ssh: "远程命令正在执行，完成后将接回当前会话。",
  waiting_for_experiment: "实验已提交，完成后将接回当前会话。",
  context_limit: "当前上下文已达上限；执行记录已保留，请缩小请求范围后继续。",
  cancelled: "本轮已停止；已完成的执行记录已保留。",
  interrupted: "本轮已中断；请检查已保存的执行记录后继续。",
  model_error: "结果说明生成失败；已完成的执行记录已保留。",
};

export function turnText(turn: {finish_reason?: string | null; partial_text?: string | null}, answer?: string) {
  if (!turn.finish_reason) return turn.partial_text ?? "";
  const finalAnswer = answer?.trim() ? answer : undefined;
  if (turn.finish_reason === "steered" || turn.finish_reason === "preempted") {
    return finalAnswer ?? "";
  }
  const terminalText = turn.partial_text?.trim() ? turn.partial_text : undefined;
  return (turn.finish_reason === "completed"
    ? finalAnswer ?? terminalText
    : terminalText ?? finalAnswer) ?? notices[turn.finish_reason] ?? "本轮已暂停；执行记录已保留。";
}
