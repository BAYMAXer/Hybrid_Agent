"""Audit the actual model settings and score like-for-like local runs. Warm-ups stay separate."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from browser_first_step import DEV, CASES, PARAMS


def audit(label):
    if not label.replace("-", "").isalnum():
        raise ValueError("Invalid test label")
    rows = [json.loads(line) for line in (DEV / label / "results.jsonl").read_text().splitlines()]
    if not rows:
        raise ValueError("No records")
    commits = {r["commit"] for r in rows}
    if len(commits) != 1:
        raise ValueError("Mixed tool versions")
    required = {k: PARAMS[k] for k in ("thinking", "context_window", "max_output_tokens", "timeout")}
    for row in rows:
        folder = Path(row["run_dir"]).resolve()
        if not folder.is_relative_to((DEV / label).resolve()):
            raise ValueError("Run belongs to another experiment")
        run = json.loads((folder / "input.json").read_text(encoding="utf-8"))
        row["model_key"] = (run["provider"], run["model"])
        if (row["model_key"] != rows[0]["model_key"] or run["settings"] != required
                or run["interface_commit"] != row["commit"]):
            raise ValueError(f"Unexpected settings in {folder.name}")
        row["prompt"] = run["task"].partition("\nURL:")[0]
        row["tool_errors"] = 0
        row["real_calls"] = 0
        for line in (folder / "trajectory.jsonl").read_text(encoding="utf-8-sig", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") != "tool_execution_end":
                continue
            row["real_calls"] += 1
            details = (event.get("result") or {}).get("details") or {}
            row["tool_errors"] += bool(event.get("isError") or details.get("status") == "error")
        row["target"] = "input" if row["case"] == "form" else row["case"]
        row["observed"] = next((t for key, t in row["events"] if key == row["target"]), None)
        if row["first"] != (row["observed"] if row["observed"] is not None else required["timeout"]):
            raise ValueError("Recorded first action does not match the fixture clock")
        if row["observed"] is not None and row["case"] == "details":
            # Older records predate the service tab counter. Require execution evidence.
            tabs = row.get("tabs")
            if tabs is None:
                trace = (folder / "trajectory.jsonl").read_text(encoding="utf-8-sig")
                has_tabs = "p2" in trace and ("open_link(" in trace or "open_page(" in trace)
            else:
                has_tabs = tabs >= 2
            if not has_tabs:
                row.update(success=False, observed=None, first=required["timeout"], total=required["timeout"])
    scored = [r for r in rows if r["index"]]
    counts = Counter((r["case"], r["index"]) for r in rows)
    if not scored or counts != Counter((k, i) for k in CASES for i in range(1 + max(r["index"] for r in rows))):
        raise ValueError("Need one warm-up per case and complete, balanced rounds")
    print(label, commits.pop()[:12], *rows[0]["model_key"])
    for case in [*CASES, "all"]:
        group = [r for r in scored if case == "all" or r["case"] == case]
        valid = [r["observed"] for r in group if r["observed"] is not None]
        print(case, f'{sum(r["success"] for r in group)}/{len(group)}',
              "first", round(median(r["first"] for r in group), 3),
              "total", round(median(r["total"] for r in group), 3),
              "valid only", round(median(valid), 3) if valid else "N/A",
              "errors", sum(r["tool_errors"] for r in group))
    return scored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", nargs="+")
    args = parser.parse_args()
    base = audit(args.labels[0])
    def tasks(group):
        return {(r["case"], r["index"], r["prompt"]) for r in group}
    for label in args.labels[1:]:
        changed = audit(label)
        if changed[0]["model_key"] != base[0]["model_key"]:
            raise ValueError("Use the same provider and model on both revisions")
        if tasks(base) != tasks(changed):
            raise ValueError("Inputs or sample counts differ between revisions")
        ratio = median(r["first"] for r in changed) / median(r["first"] for r in base)
        total = sum(r["total"] for r in changed) / sum(r["total"] for r in base)
        print(f"Capped first-action reduction {1-ratio:.1%}, total reduction {1-total:.1%}")
        passed = ratio <= .70 and total <= 1 and sum(r["success"] for r in changed) >= sum(r["success"] for r in base)
        print("Pilot target met:", passed)


if __name__ == "__main__":
    main()
