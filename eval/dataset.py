"""Load a versioned evaluation dataset and fingerprint it (EVAL-01, EVAL-12, EVAL-13)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

DATASET_DIR = Path("eval/datasets")


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    category: str
    expected_behavior: str
    gold_doc_ids: tuple[str, ...]
    split: str
    difficulty: str = ""
    dataset_version: str = ""

    @property
    def scoreable(self) -> bool:
        """Only questions with a known relevant document can score retrieval."""
        return bool(self.gold_doc_ids)


@dataclass(frozen=True)
class Dataset:
    version: str
    path: Path
    sha256: str
    questions: tuple[Question, ...]

    def split(self, name: str) -> list[Question]:
        return [q for q in self.questions if q.split == name]

    def counts(self) -> dict[str, int]:
        return {
            "total": len(self.questions),
            "answerable": sum(1 for q in self.questions if q.scoreable),
            "unanswerable": sum(1 for q in self.questions if not q.scoreable),
            "dev": len(self.split("dev")),
            "test": len(self.split("test")),
        }


def load_dataset(name: str = "retrieval_v0.2.jsonl") -> Dataset:
    path = DATASET_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"dataset not found: {path}")
    raw = path.read_bytes()
    questions: list[Question] = []
    for line in raw.decode("utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        questions.append(
            Question(
                id=rec["id"],
                question=rec["question"],
                category=rec.get("category", ""),
                expected_behavior=rec.get("expected_behavior", "answer"),
                gold_doc_ids=tuple(rec.get("gold_doc_ids") or ()),
                split=rec.get("split", "dev"),
                difficulty=rec.get("difficulty", ""),
                dataset_version=rec.get("dataset_version", ""),
            )
        )
    versions = {q.dataset_version for q in questions if q.dataset_version}
    return Dataset(
        version=versions.pop() if len(versions) == 1 else "mixed",
        path=path,
        sha256=hashlib.sha256(raw).hexdigest(),
        questions=tuple(questions),
    )
