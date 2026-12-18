"""Script offline de benchmark do CI Cost Guardian (v0.2)."""

from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ci_cost_guardian.engine import analyze_path


def _normalize_workflow_id(file_path: str, bench_root: Path) -> str:
    rel = Path(file_path).resolve().relative_to(bench_root.resolve()).as_posix()
    if rel.startswith("workflows/"):
        return rel[len("workflows/") :]
    return rel


def main() -> int:
    bench_root = Path(__file__).resolve().parent
    lock_path = bench_root / "corpus.lock.json"
    labels_path = bench_root / "labels" / "corpus_labels.json"

    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    labels_data = json.loads(labels_path.read_text(encoding="utf-8"))["labels"]

    targets: list[Path] = sorted((bench_root / "workflows").iterdir())
    anti_patterns_dir = bench_root / "anti_patterns"
    if anti_patterns_dir.is_dir():
        targets.append(anti_patterns_dir)

    repositories = {
        entry["repo"].replace("/", "__"): entry["repo"] for entry in lock_data["repositories"]
    }
    start = time.perf_counter()
    workflows_scanned = 0
    parse_errors = 0
    detected: dict[tuple[str, str, str], dict[str, str]] = {}

    for target in targets:
        if not target.is_dir():
            continue
        report = analyze_path(target, repository=repositories.get(target.name))
        workflows_scanned += report.workflows_scanned
        parse_errors += len(report.errors)
        for finding in report.findings:
            wf_id = _normalize_workflow_id(finding.file_path, bench_root)
            key = (wf_id, finding.rule_id, finding.location)
            if key in detected:
                raise ValueError(f"Duplicate finding key: {key}")
            detected[key] = {
                "severity": finding.severity,
                "confidence": finding.confidence,
                "change_risk": finding.change_risk,
            }

    elapsed_ms = (time.perf_counter() - start) * 1000.0

    counts_by_rule: dict[str, Counter[str]] = defaultdict(Counter)
    fp_by_pattern: Counter[str] = Counter()
    matched_keys: set[tuple[str, str, str]] = set()

    for item in labels_data:
        key = (item["workflow_id"], item["rule_id"], item["location"])
        gt = item["ground_truth"]
        rule_id = item["rule_id"]
        is_hit = key in detected
        if is_hit:
            matched_keys.add(key)

        if gt == "TP":
            if is_hit:
                counts_by_rule[rule_id]["TP"] += 1
            else:
                counts_by_rule[rule_id]["FN"] += 1
        elif gt in {"FP", "TN"}:
            if is_hit:
                counts_by_rule[rule_id]["FP"] += 1
                fp_by_pattern[item["pattern"]] += 1
            else:
                counts_by_rule[rule_id]["TN"] += 1
        elif gt == "UNCERTAIN":
            counts_by_rule[rule_id]["UNCERTAIN"] += 1
            if not is_hit:
                counts_by_rule[rule_id]["NOT_EMITTED"] += 1

    unlabeled_by_rule = Counter(k[1] for k in detected if k not in matched_keys)

    print("CI Cost Guardian — Offline Benchmark Report")
    print(f"Pinned repos in corpus.lock.json: {len(lock_data['repositories'])}")
    print(f"Workflows scanned (corpus + anti-patterns): {workflows_scanned}")
    print(f"Parse errors: {parse_errors}")
    print(f"Findings: {len(detected)} | Labeled cases: {len(labels_data)}")
    print(f"Latency: {elapsed_ms:.1f} ms")
    print()
    print("Metrics by rule (labeled subset only):")
    for rule_id in sorted(counts_by_rule):
        c = counts_by_rule[rule_id]
        tp, fp, fn, tn, unc = c["TP"], c["FP"], c["FN"], c["TN"], c["UNCERTAIN"]
        denom = tp + fp
        prec = f"{(tp / denom) * 100:.1f}%" if denom > 0 else "N/A"
        print(f"  {rule_id}: TP={tp} FP={fp} FN={fn} TN={tn} UNCERTAIN={unc} | Precision={prec}")

    suppressed = sum(c["NOT_EMITTED"] for c in counts_by_rule.values())
    print(f"Uncertain cases without an emitted finding: {suppressed}")

    if fp_by_pattern:
        print("\nFalse Positives by pattern:")
        for pat, count in fp_by_pattern.most_common():
            print(f"  {pat}: {count}")

    print("\nUnlabeled findings (not auto-counted as TP):")
    print(f"  Total: {sum(unlabeled_by_rule.values())}")
    for rule_id, count in sorted(unlabeled_by_rule.items()):
        print(f"  {rule_id}: {count}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
