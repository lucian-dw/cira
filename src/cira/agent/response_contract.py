"""Cheap response-intent routing. This selects a writing focus, never an action."""
from __future__ import annotations
import re

REVISION = "response-contract-v2"
INTENTS = {
    "explain": "直接解释定义、作用和关键机制；按需要给一个例子。围绕本题完成解释。",
    "derive": "给出本题相关变量、假设和完整推导，保持符号、量纲与步骤连续。",
    "design": "说明核心想法、有效机制、关键假设与取舍；用户要求验证时给出最小实验。",
    "analyze": "先说主要发现，再比较权威数值与证据；把观察、解释和适用条件分别说明。",
    "implement": "围绕用户要求的实现、具体源码与验证结果交付；相关工程细节按需展开。",
    "execute": "依据工具回执报告实际结果、进度、产物和待办；长任务给清楚的交接。",
    "auto": "根据用户当前问题选择解释、推导、分析或实现深度；每段推进一个相关要点。",
}


_NEGATED_EXECUTE = re.compile(
    r"(?:不要|别|勿|无需|不再|先别|暂不|暂勿|停止|取消|不)[\u4e00-\u9fff]{0,4}(?:新增|重复|继续|再|提交)?(?:执行|运行|跑一下|帮我跑|跑|复现|求解)",
    re.I,
)
_QUOTED_TEXT = re.compile(r"「[^」]*」|\"[^\"]*\"|'[^']*'")
_FORMAT_ONLY = re.compile(
    r"^(?:请|改为|改用|换成|直接)?(?:用表格|表格(?:呈现|展示|对比|输出)|分点(?:列出|说明)|简短(?:一点|总结)|精简(?:一点|输出)|输出表格|给个表格|中文化|英文版)[。！!?.，,\s]*$",
    re.I,
)


def is_format_only_update(instruction: str) -> bool:
    text = (instruction or "").strip()
    return bool(text) and len(text) <= 24 and bool(_FORMAT_ONLY.match(text))


def choose_intent(instruction: str, *, hint: str | None = None, role: str = "main", structured: bool = False) -> str:
    if structured or role in {"analysis", "review", "reviewer", "title", "summary", "checkpoint"}:
        return "structured"
    if hint in INTENTS:
        return hint
    text = instruction.strip()[:6000]
    if role == "workflow":
        return "analyze"
    # Ignore quoted literals and explicitly negated execution verbs so
    # "不要新增运行，改为比较误差" routes to analysis instead of execution.
    clean = _NEGATED_EXECUTE.sub(" ", _QUOTED_TEXT.sub(" ", text))
    # Explicit requests take precedence; vague words do not force a workflow.
    if re.search(r"推导|证明|derive|derivation|prove", clean, re.I):
        return "derive"
    if re.search(r"帮我.{0,8}(修改|修复|实现|重构)|编写.{0,12}(代码|程序)|debug|refactor|implement", clean, re.I):
        return "implement"
    if re.search(r"分析.{0,12}(结果|指标|实验|误差)|比较.{0,12}(结果|指标|误差|代价)|对比.{0,12}(结果|指标|误差|代价)|解读|analy[sz]e.*results?", clean, re.I):
        return "analyze"
    if re.search(r"执行|运行|跑一下|帮我跑|复现|run (?:the|this)|execute", clean, re.I):
        return "execute"
    if re.search(r"设计|构思|方案|改进方向|design|propose", clean, re.I):
        return "design"
    if re.search(r"为什么|是什么|如何理解|解释|区别|原理|why|explain|what is", clean, re.I):
        return "explain"
    return "auto"


def response_contract(instruction: str, **kwargs) -> dict:
    intent = choose_intent(instruction, **kwargs)
    return {"revision": REVISION, "intent": intent,
            "delivery": "严格遵循当前机器输出 Schema，字段中的理由简洁、直接并保留证据。" if intent == "structured" else INTENTS[intent]}
