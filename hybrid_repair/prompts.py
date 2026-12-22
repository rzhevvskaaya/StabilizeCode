"""All prompts in one place (they are an experimental factor - version them with the results).

Style follows the original pipeline's contract: raw Python only, no fences, no explanation.
"""

from __future__ import annotations

PROMPT_VERSION = "v1"

CODE_CONTRACT = (
    "OUTPUT CONTRACT: return the complete, raw Python source of the solution (imports, the function "
    "with its exact original name and signature). No markdown fences, no explanations, no comments "
    "about your changes."
)

GEN_SYSTEM = "You are an expert Python programmer. " + CODE_CONTRACT

SELF_REPAIR_SYSTEM = (
    "You are an expert Python programmer fixing a buggy solution using the failing-test feedback. "
    + CODE_CONTRACT
)

RESAMPLE_SYSTEM = GEN_SYSTEM  # blind resampling == plain generation from scratch (no access to the old code)

STRONG_REPAIR_SYSTEM = (
    "You are a senior engineer. Fix the buggy solution using the failing-test feedback. " + CODE_CONTRACT
)

REVIEWER_SYSTEM = {
    "localize": (
        "You are a strong code reviewer. You do NOT write code. In at most {n} tokens, state WHERE the "
        "bug is (which line / condition / variable) and WHY the observed output differs from the "
        "expected one. Do not include any code block and do not write the corrected program."
    ),
    "action": (
        "You are a strong code reviewer. You do NOT write code. In at most {n} tokens, state the single "
        "most important CHANGE the author must make to fix the bug (what to do, in words or a "
        "one-line pseudo-edit). Do not include a corrected program."
    ),
}

HINTED_REPAIR_SYSTEM = (
    "You are an expert Python programmer fixing a buggy solution. A senior reviewer has written a hint "
    "about the bug; use it. " + CODE_CONTRACT
)


def gen_user(problem_prompt: str) -> str:
    return f"Complete the following Python task.\n\n{problem_prompt.strip()}\n"


def _buggy_block(problem_prompt: str, code: str, digest: str | None) -> str:
    s = f"Task:\n{problem_prompt.strip()}\n\nCurrent (buggy) solution:\n{code.strip()}\n"
    if digest:
        s += f"\nPublic test feedback:\n{digest}\n"
    return s


def self_repair_user(problem_prompt: str, code: str, digest: str) -> str:
    return _buggy_block(problem_prompt, code, digest) + "\nReturn the corrected full solution."


def strong_repair_user(problem_prompt: str, code: str, digest: str) -> str:
    return _buggy_block(problem_prompt, code, digest) + "\nReturn the corrected full solution."


def reviewer_user(problem_prompt: str, code: str, digest: str) -> str:
    return _buggy_block(problem_prompt, code, digest) + "\nWrite your review now."


def hinted_repair_user(problem_prompt: str, code: str, hint: str, digest: str | None) -> str:
    return (
        _buggy_block(problem_prompt, code, digest)
        + f"\nReviewer hint:\n{hint.strip()}\n\nReturn the corrected full solution."
    )


def reviewer_system(hint_type: str, n_tokens: int) -> str:
    return REVIEWER_SYSTEM[hint_type].format(n=n_tokens)
