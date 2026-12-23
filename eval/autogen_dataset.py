"""Auto-author a bigger question set, for the one experiment that needs one (EVAL-04, §17).

§17 measured the abstention ceiling on 45 dev questions and concluded that a dev set of >= 300
questions is the prerequisite for deciding between rival gate signals. Human authoring is the
right way to get there and is not available here, so this script generates questions with the
same hosted model and is explicit about what that means:

* every question is written **from a chunk**, and that chunk's document is the gold document, so
  the question is answerable by construction - it cannot test knowledge the corpus lacks;
* the prompt forbids reusing the section's wording, because a question that is a copy of the
  heading is answerable by keyword match and would flatter every threshold it is used to fit;
* the split is assigned **by document**, so no document in dev is also in test;
* the dataset records `author: autogen` and `verified: false`. It is a measurement aid, not a
  replacement for the human-authored v0.3 set, and nothing in the published quality targets is
  measured on it.

Usage:
    python -m eval.autogen_dataset --target 320
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

OUT = Path("eval/datasets/retrieval_v0.4_autogen.jsonl")

PROMPT = """You are writing evaluation questions for a support assistant that answers FastAPI
questions from official documentation.

For each numbered EXCERPT below, write {per_chunk} different questions a developer might ask that
this excerpt answers.

Rules:
- Write them as a developer would type them, in the first person where natural.
- Do NOT reuse the excerpt's heading, section name or distinctive phrasing - paraphrase, because a
  question that copies the wording measures keyword matching, not understanding.
- Each question must be answerable from that excerpt alone.
- Vary the shape: some "how do I", some "why", some about errors and edge cases, some "what
  happens if".

Reply with JSON only:
{{"questions": [{{"excerpt": 1, "items": ["...", "..."]}}, ...]}}

EXCERPTS:
{excerpts}
"""


def _excerpts(limit: int) -> list[dict[str, str]]:
    connection = sqlite3.connect("data/index/support.db")
    rows = connection.execute(
        """select chunk_id, doc_id, heading, section_path, text from chunks
           where is_current = 1 and length(text) >= 400
           order by doc_id, ordinal"""
    ).fetchall()
    connection.close()
    # one chunk per document first, so the set spans the corpus instead of clustering in one page
    seen: dict[str, int] = {}
    picked: list[dict[str, str]] = []
    for chunk_id, doc_id, heading, section, text in rows:
        if seen.get(doc_id, 0) >= 3:
            continue
        seen[doc_id] = seen.get(doc_id, 0) + 1
        picked.append(
            {
                "chunk_id": chunk_id,
                "doc_id": doc_id,
                "heading": heading or "",
                "section": section or "",
                "text": text[:1200],
            }
        )
        if len(picked) >= limit:
            break
    return picked


def _call(client, excerpts: list[dict[str, str]], per_chunk: int) -> list[dict[str, object]]:
    blocks = []
    for index, excerpt in enumerate(excerpts, start=1):
        blocks.append(
            f"{index}. SECTION: {excerpt['heading']} ({excerpt['section']})\n"
            f"EXCERPT: {excerpt['text']}"
        )
    prompt = PROMPT.format(per_chunk=per_chunk, excerpts="\n\n".join(blocks))
    from app.llm.base import LLMRequest

    result = client.generate(LLMRequest(question=prompt, context=[]), prompt)
    text = result.text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError(f"no JSON in reply: {text[:160]!r}")
    body = json.loads(text[start : end + 1])
    rows: list[dict[str, object]] = []
    for item in body.get("questions") or []:
        try:
            index = int(item.get("excerpt")) - 1
        except (TypeError, ValueError):
            continue
        if not 0 <= index < len(excerpts):
            continue
        items = [str(q).strip() for q in item.get("items") or [] if str(q).strip()]
        if items:
            rows.append({"excerpt": index, "items": items})
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=320, help="how many questions to generate")
    parser.add_argument("--per-chunk", dest="per_chunk", type=int, default=2)
    parser.add_argument("--per-call", dest="per_call", type=int, default=3)
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.llm.base import get_llm

    settings = get_settings()
    if settings.llm_provider == "mock":
        raise SystemExit("LLM_PROVIDER=mock cannot write questions; set the hosted provider")
    client = get_llm(str(settings.llm_provider), settings)

    needed_chunks = max(1, args.target // args.per_chunk)
    excerpts = _excerpts(needed_chunks)
    print(f"[autogen] {len(excerpts)} chunks -> up to {len(excerpts) * args.per_chunk} questions")

    questions: list[dict[str, object]] = []
    failures = 0
    for start in range(0, len(excerpts), args.per_call):
        batch = excerpts[start : start + args.per_call]
        try:
            produced = _call(client, batch, args.per_chunk)
        except Exception as exc:
            failures += 1
            print(f"[autogen] batch at {start} failed: {type(exc).__name__}: {exc}")
            continue
        for row in produced:
            excerpt = batch[int(row["excerpt"])]
            for text in row["items"]:  # type: ignore[union-attr]
                questions.append(
                    {
                        "question": text,
                        "gold_doc_ids": [excerpt["doc_id"]],
                        "section": excerpt["section"],
                    }
                )
        print(f"[autogen] {len(questions)} questions so far ({failures} failed batches)")

    if len(questions) < 50:
        raise SystemExit(f"only {len(questions)} questions generated - refusing to write the set")

    # split by document so a document cannot appear on both sides
    def split_of(doc_id: str) -> str:
        digest = hashlib.sha256(f"{args.seed}:{doc_id}".encode()).hexdigest()
        return "test" if int(digest[:2], 16) % 4 == 0 else "dev"

    lines = []
    for index, row in enumerate(
        sorted(questions, key=lambda r: (r["gold_doc_ids"], r["question"]))
    ):
        doc_id = row["gold_doc_ids"][0]
        lines.append(
            json.dumps(
                {
                    "id": f"a{index + 1:04d}",
                    "question": row["question"],
                    "category": "answerable_single_doc",
                    "expected_behavior": "answer",
                    "gold_doc_ids": [doc_id],
                    "split": split_of(doc_id),
                    "dataset_version": "v0.4-autogen",
                    "author": "autogen (model-written from corpus, not human-written)",
                    "verified": False,
                    "notes": f"generated from section {row['section']!r}; "
                    "see eval/autogen_dataset.py and docs/EVALUATION.md §17",
                },
                ensure_ascii=False,
            )
        )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    dev = sum(1 for line in lines if json.loads(line)["split"] == "dev")
    print(f"[autogen] wrote {len(lines)} questions to {OUT} (dev {dev}, test {len(lines) - dev})")
    print(f"[autogen] {failures} batches failed and were reported, not filled in")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
