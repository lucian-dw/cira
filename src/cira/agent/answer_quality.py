"""Local, non-destructive response diagnostics. No extra model calls.

Code, mathematical source, quotations and URL destinations are protected. Findings
are annotations for evaluation; scientific assertions and provider messages retain
exactly the source text supplied by the model.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
import hashlib
import re

REVISION = "answer-quality-v2"


@dataclass(frozen=True)
class Finding:
    rule: str
    start: int
    end: int
    line: int
    excerpt: str
    suggestion: str
    severity: str = "style"


def _prose_mask(text: str) -> str:
    masked = list(text)
    def hide(a, b):
        for i in range(a, b):
            if masked[i] not in "\r\n":
                masked[i] = " "
    fence = None
    offset = 0
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            hide(offset, offset + len(line))
            if re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}\s*$", line):
                fence = None
        elif marker:
            fence = (marker[1][0], len(marker[1])); hide(offset, offset + len(line))
        elif re.match(r"^(?: {4}|\t| {0,3}>)", line):
            hide(offset, offset + len(line))
        offset += len(line)
    value = "".join(masked)
    # Conservative protected spans; failure to classify a style issue leaves it unchanged.
    for pattern in [r"(`+)([\s\S]*?)\1", r"\$\$[\s\S]*?\$\$", r"(?<!\\)\$[^\n$]+?(?<!\\)\$",
                    r"\\\([\s\S]*?\\\)", r"\\\[[\s\S]*?\\\]", r"\]\([^\n)]*\)",
                    r"https?://\S+", r"“[^”]*”", r'"[^"\n]*"']:
        for match in re.finditer(pattern, value): hide(match.start(), match.end())
        value = "".join(masked)
    return value


def assess_answer(text: str, *, intent: str = "auto") -> dict:
    prose = _prose_mask(text)
    findings = []
    patterns = [
        (r"(?:不是|并非)[^。！？\n]{0,100}?(?:而是|而在于)", "direct_comparison", "直接陈述两者的职责、关系或准确条件。"),
        (r"而非|不能说", "reverse_framing", "直接给出准确的解释、观察或适用范围。"),
    ]
    for pattern, rule, suggestion in patterns:
        for match in re.finditer(pattern, prose):
            findings.append(Finding(rule, match.start(), match.end(), text.count("\n", 0, match.start()) + 1,
                                    text[match.start():match.end()][:180], suggestion))
    headings = list(re.finditer(r"^ {0,3}#{1,6}\s+", prose, re.M))
    if len(text) < 2400 and len(headings) > 5:
        match = headings[5]
        findings.append(Finding("fragmented_structure", match.start(), match.end(), text.count("\n", 0, match.start()) + 1,
                                "", "合并短小章节，让相关解释自然衔接。"))
    return {"revision": REVISION, "intent": intent, "source_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "characters": len(text), "heading_count": len(headings), "findings": [asdict(item) for item in findings],
            "mutated": False, "model_requests": 0}


def answer_artifact(text: str, *, session_id: str, turn_id: str, intent: str = "auto") -> dict:
    digest = hashlib.sha256(text.encode()).hexdigest()
    return {"schema_version": "answer-artifact/v2", "id": f"answer-{turn_id}-{digest[:16]}",
            "session_id": session_id, "turn_id": turn_id, "revision": 1,
            "source_sha256": digest, "markdown": text, "status": "committed",
            "presentation_revision": "answer-v2", "quality": assess_answer(text, intent=intent)}
