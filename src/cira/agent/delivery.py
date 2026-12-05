"""Local delivery notices, separate from authoritative provider responses."""

TERMINAL_NOTICES = {
    'waiting_approval': '等待权限审批；已完成的执行记录已保留。',
    'needs_input': '需要补充信息或确认研究草案后继续。',
    'waiting_for_configuration': '工作流草稿已保存，请在工作流面板检查并确认。',
    'waiting_for_command': '命令正在执行，完成后将接回当前会话。',
    'waiting_for_ssh': '远程命令正在执行，完成后将接回当前会话。',
    'waiting_for_experiment': '实验已提交，完成后将接回当前会话。',
    'context_limit': '当前上下文已达上限；执行记录已保留，请缩小请求范围后继续。',
    'cancelled': '本轮已停止；已完成的执行记录已保留。',
    'interrupted': '本轮已中断；请检查已保存的执行记录后继续。',
    'steered': '已收到新要求，正在同一任务内继续。',
    'preempted': '已立即转向，正在同一任务内继续。',
    'model_error': '结果说明生成失败；已完成的执行记录已保留。',
}

FINAL_RESPONSE_INSTRUCTION = (
    'Your last response contained no user-visible answer. Return a concise final answer now, '
    'using the existing conversation and verified tool receipts. State the actual outcome, '
    'available results or artifacts, and any remaining blocker. Do not call tools, repeat '
    'actions, or claim success not established by the receipts.'
)
