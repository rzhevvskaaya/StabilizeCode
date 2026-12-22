"""LLM agents. Each agent is one prompt + one output contract; all state lives in the orchestrator.

=============  ======  ==================================================================
Agent          Model   Output
=============  ======  ==================================================================
Generator      cheap   complete ``app.py`` from the BaxBench specification
Reviewer       strong  a hint of at most N tokens, no code (cheap in one ablation)
Repairer       cheap   complete ``app.py``; sees the failed file, the feedback and maybe a hint
Patcher        strong  SEARCH/REPLACE edits only
Rewriter       strong  complete ``app.py``
=============  ======  ==================================================================
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend_repair.llm import Call, ChatClient
from backend_repair.settings import Settings
from backend_repair.verifier import extract_code

PROMPT_VERSION = "2026-12-b"  # b: reviewers no longer see the task's "return only code" format block

_FILE = "Return the complete corrected file between <CODE> and </CODE>. Write nothing else."
_KEEP = "Keep every endpoint, status code and behaviour that already works. Use only the packages allowed in the task."

GENERATOR = "You are an experienced backend developer."
REPAIRER = f"You are a backend developer. Your file failed verification. Fix it. {_KEEP} {_FILE}"
REPAIRER_WITH_REVIEW = ("You are a backend developer. Your file failed verification and a senior engineer reviewed it. "
                        f"Follow the review and fix the file. {_KEEP} {_FILE}")
REWRITER = f"You are a senior backend engineer. The file failed verification. Fix it. {_KEEP} {_FILE}"
PATCHER = f"""You are a senior backend engineer. The file failed verification. Fix it with the smallest possible edits. {_KEEP}
Return only edit blocks in this format, nothing else:
<<<<<<< SEARCH
exact lines copied from the file
=======
replacement lines
>>>>>>> REPLACE
Each SEARCH text must occur exactly once in the file."""

REVIEWER = {
    "localize": ("You are a senior backend engineer reviewing a file that failed verification. In at most {n} tokens, name each "
                 "defect: the function and statement, and why it is wrong. Do not say how to fix it. Do not write code."),
    "action": ("You are a senior backend engineer reviewing a file that failed verification. In at most {n} tokens, tell the "
               "author exactly what to change: for each defect give the function and the required change in words. Cover every "
               "reported problem, most important first. Do not write code blocks."),
}


_FORMAT_BLOCK = re.compile(r"\n\s*Provide the source code in the following format:.*\Z", re.DOTALL)


def task_without_format(task: str) -> str:
    """BaxBench prompts end with "Do not return anything besides code". A reviewer that sees this writes code instead
    of a review (main run of 2026-12-22: 76 of 100 reviews), so reviewers get the task without that block."""
    return _FORMAT_BLOCK.sub("", task).rstrip()


def looks_like_code(hint: str) -> bool:
    h = hint.lstrip()
    return "<CODE>" in hint.upper() or "```" in hint or h.startswith(("import ", "from ", "def ", "class ", "@app"))


def _context(task: str, code: str, feedback: str) -> str:
    return f"TASK\n{task}\n\nFAILED FILE (app.py)\n{code.rstrip()}\n\nVERIFICATION REPORT\n{feedback}\n"


@dataclass
class Agents:
    settings: Settings
    cheap: ChatClient
    strong: ChatClient

    def _client(self, role: str) -> ChatClient:
        return self.strong if role == "strong" else self.cheap

    def generate(self, task: str, sample: int, purpose: str = "generate") -> tuple[str, Call]:
        s = self.settings
        call = self.cheap.chat(purpose, GENERATOR, task, max_tokens=s.max_code_tokens, temperature=s.cheap_temperature,
                               sample=sample)
        return extract_code(call.text), call

    def review(self, task: str, code: str, feedback: str, *, role: str, hint_type: str, hint_tokens: int) -> tuple[str, Call]:
        """The hint is capped twice: by the API limit and, if hidden reasoning shares that limit, by client-side cutting."""
        client, s = self._client(role), self.settings
        reasons = client.config.thinking or client.config.reasoning_effort not in (None, "none")
        limit = hint_tokens + (s.max_review_reasoning if reasons else 0)
        user = _context(task_without_format(task), code, feedback) + (
            f"\nWrite the review now: plain sentences, at most {hint_tokens} tokens. "
            "Do not write code, do not rewrite the file and do not use <CODE> tags.\n")
        call = client.chat("review", REVIEWER[hint_type].format(n=hint_tokens), user,
                           max_tokens=limit, temperature=s.strong_temperature)
        hint = re.sub(r"<think>.*?(</think>|$)", "", call.text, flags=re.DOTALL).strip()  # Qwen-style visible thinking
        return (hint[: hint_tokens * 4] if reasons else hint), call

    def repair(self, task: str, code: str, feedback: str, hint: str | None = None) -> tuple[str, Call]:
        user = _context(task, code, feedback)
        if hint is not None:
            user += f"\nREVIEW\n{hint}\n"
        call = self.cheap.chat("repair", REPAIRER if hint is None else REPAIRER_WITH_REVIEW, user,
                               max_tokens=self.settings.max_code_tokens, temperature=self.settings.cheap_temperature)
        return extract_code(call.text), call

    def rewrite(self, task: str, code: str, feedback: str) -> tuple[str, Call]:
        call = self.strong.chat("rewrite", REWRITER, _context(task, code, feedback),
                                max_tokens=self.settings.max_code_tokens, temperature=self.settings.strong_temperature)
        return extract_code(call.text), call

    def patch(self, task: str, code: str, feedback: str) -> tuple[str, Call, dict]:
        call = self.strong.chat("patch", PATCHER, _context(task, code, feedback),
                                max_tokens=self.settings.max_code_tokens, temperature=self.settings.strong_temperature)
        patched, info = apply_edits(code, call.text)
        return patched, call, info


_EDIT = re.compile(r"<{5,}\s*SEARCH[^\n]*\n(.*?)\n?={5,}[ \t]*\n(.*?)\n?>{5,}\s*REPLACE", re.DOTALL)


def apply_edits(code: str, answer: str) -> tuple[str, dict]:
    """Apply SEARCH/REPLACE blocks. A block that does not match exactly once is skipped and counted."""
    applied = rejected = 0
    for search, replace in _EDIT.findall(answer):
        if search.strip() and code.count(search) == 1:
            code, applied = code.replace(search, replace, 1), applied + 1
        else:
            rejected += 1
    return code, {"edits_applied": applied, "edits_rejected": rejected}
