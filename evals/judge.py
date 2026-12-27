"""Juez de respuestas de Nubbix Desk: compara contra la referencia y el corpus.

Antes de confiar en él hay que controlarlo con respuestas escritas a mano:
    python evals/judge.py        # falla si no distingue las correctas de las incorrectas
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.dataset import DeskCase, load_cases  # noqa: E402
from evals.rag.dataset import read_rows  # noqa: E402
from ingest.loader import load_corpus  # noqa: E402
from src.config import REPO_ROOT, load_model_config, load_rag_config, load_settings, role_defaults  # noqa: E402
from src.llm import OutputRejected, call_validated, extract_json  # noqa: E402
from src.prompts import load_prompt  # noqa: E402
from src.providers.base import ProviderFatalError  # noqa: E402
from src.providers.factory import build_provider  # noqa: E402

CONTROL_PATH = REPO_ROOT / "evals" / "judge_control.jsonl"
PROMPT = "judge_answer_v1"


@dataclass(frozen=True)
class Verdict:
    correct: bool | None  # None: sin veredicto válido
    reason: str
    cost_usd: float


def _parse(text: str) -> tuple[bool, str]:
    data = extract_json(text)
    if data.get("verdict") not in ("correcta", "incorrecta"):
        raise OutputRejected('"verdict" debe ser "correcta" o "incorrecta"')
    return data["verdict"] == "correcta", str(data.get("reason", ""))


class AnswerJudge:
    def __init__(self) -> None:
        settings = load_settings()
        provider, key = role_defaults("judge")
        self._provider = build_provider(provider)
        self.model = load_model_config(provider, key)
        self.prompt = load_prompt(PROMPT, kind="judge")
        self._timeout_s, self._max_retries = settings.request_timeout_s, settings.max_retries
        documents = load_corpus(load_rag_config().corpus_dir)
        self._corpus = "\n\n".join(f'<documento nombre="{d.source}">\n{d.text}\n</documento>' for d in documents)

    def judge(self, case: DeskCase, answer: str) -> Verdict:
        context = f"<referencia>\n{case.reference_answer}\n</referencia>\n\n{self._corpus}"
        system, user = self.prompt.render(question=case.query, answer=answer, context=context)
        try:
            call = call_validated(
                self._provider, self.model, system, user, _parse,
                max_retries=self._max_retries, timeout_s=self._timeout_s,
            )  # fmt: skip
        except ProviderFatalError as exc:
            return Verdict(None, str(exc), 0.0)
        correct, reason = call.value if call.value is not None else (None, call.error or "")
        return Verdict(correct, reason, call.usage.cost(self.model))


def main() -> int:
    judge = AnswerJudge()
    cases = {c.id: c for c in load_cases()}
    rows = read_rows(CONTROL_PATH)
    with ThreadPoolExecutor(6) as pool:
        verdicts = list(pool.map(lambda r: judge.judge(cases[r["id"]], r["answer"]), rows))
    wrong = 0
    for row, verdict in zip(rows, verdicts, strict=True):
        if verdict.correct is not row["correct"]:
            wrong += 1
            print(f"DISCREPA {row['id']} esperado={row['correct']} juez={verdict.correct}: {json.dumps(row['answer'], ensure_ascii=False)}\n  {verdict.reason}")
    print(f"control del juez: {len(rows) - wrong}/{len(rows)} (USD {sum(v.cost_usd for v in verdicts):.3f})")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
