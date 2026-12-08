#!/usr/bin/env python3
"""Check a decision-practice set: which questions seniors agree on, and whether scores spread.

Input: a CSV with columns question_id, person, role, answer.
  role is "senior" or "learner". answer is the option chosen (for a ranking, the full order,
  for example "B>A>C").

Output: one line per question (ready / not ready), learner scores, and a spread verdict.
Exit codes: 0 all ready and scores spread (or too few learners yet), 1 something flagged,
2 input error. Standard library only.
"""
import argparse
import csv
import statistics
import sys
from collections import Counter, defaultdict

REQUIRED = {"question_id", "person", "role", "answer"}


def load(path):
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or not REQUIRED <= {f.strip() for f in reader.fieldnames}:
                raise ValueError(f"needs columns: {', '.join(sorted(REQUIRED))}")
            rows = []
            for n, row in enumerate(reader, start=2):
                row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
                if row["role"] not in ("senior", "learner"):
                    raise ValueError(f"line {n}: role must be senior or learner, got {row['role']!r}")
                if not row["question_id"] or not row["person"] or not row["answer"]:
                    raise ValueError(f"line {n}: question_id, person and answer must be filled")
                rows.append(row)
            return rows
    except (OSError, ValueError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        sys.exit(2)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("csv")
    ap.add_argument("--agree", type=float, default=2 / 3,
                    help="share of seniors that must pick the same answer (default 0.67)")
    ap.add_argument("--min-ready", type=int, default=6,
                    help="ready questions needed before running with learners (default 6)")
    args = ap.parse_args()

    rows = load(args.csv)
    senior = defaultdict(Counter)
    learner = defaultdict(dict)
    for r in rows:
        if r["role"] == "senior":
            senior[r["question_id"]][r["answer"]] += 1
        else:
            learner[r["person"]][r["question_id"]] = r["answer"]

    flagged = False
    ready = {}
    print("Questions")
    for qid in sorted(set(senior) | {q for a in learner.values() for q in a}):
        votes = senior.get(qid, Counter())
        n = sum(votes.values())
        if n < 2:
            print(f"  {qid}: not ready (only {n} senior answer{'s' if n != 1 else ''})")
            flagged = True
            continue
        top, top_n = votes.most_common(1)[0]
        share = top_n / n
        if share + 1e-9 < args.agree:
            print(f"  {qid}: not ready (seniors split; top answer {share:.0%} of {n})")
            flagged = True
            continue
        ready[qid] = {ans: c / n for ans, c in votes.items()}
        print(f"  {qid}: ready (key {top!r}, {share:.0%} of {n} seniors)")

    print(f"\n{len(ready)} ready of {len(ready) + sum(1 for q in senior if q not in ready)} with senior answers")
    if len(ready) < args.min_ready:
        print(f"FLAG: fewer than {args.min_ready} ready questions; rework scenarios before running with the team")
        flagged = True

    if learner:
        print("\nLearners (share of senior agreement earned on ready questions)")
        scores = {}
        for person in sorted(learner):
            answered = [q for q in learner[person] if q in ready]
            if not answered:
                print(f"  {person}: no ready questions answered")
                continue
            scores[person] = sum(ready[q].get(learner[person][q], 0.0) for q in answered) / len(answered)
            print(f"  {person}: {scores[person]:.2f} over {len(answered)} questions")
        if len(scores) < 3:
            print("\nSpread: too few learners to judge (need 3)")
        else:
            distinct = {round(s * 20) / 20 for s in scores.values()}
            spread = statistics.pstdev(scores.values())
            if len(distinct) <= 2:
                print(f"\nFLAG: scores bunch into {len(distinct)} value(s) (spread {spread:.2f}); "
                      "the questions do not tell people apart")
                flagged = True
            else:
                print(f"\nSpread: ok ({len(distinct)} distinct levels, spread {spread:.2f})")

    sys.exit(1 if flagged else 0)


if __name__ == "__main__":
    main()
