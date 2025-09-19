"""Compare model selection JSON files between two digest directories and optionally render Markdown.

This script will:
 - find selection JSON files under each digest directory
 - pair files by filename and compare `selected`, `borderline`, and `excluded` (by thread_id)
 - write a JSON report
 - optionally render a human-friendly Markdown report

Usage:
  python phase5/tools/model_output_comparison.py <dir_a> <dir_b> --out-json report.json [--out-md report.md]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Set, Tuple, Any


def find_selection_files(root: Path) -> Dict[str, Path]:
    results: Dict[str, Path] = {}
    for p in root.rglob("*-selection.json"):
        results[p.name] = p
    return results


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def ids_from_list(items: List[Dict[str, Any]]) -> Set[str]:
    return {it.get("thread_id") for it in items if isinstance(it, dict) and "thread_id" in it}


def compare_selections(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    sections = ["selected", "borderline", "excluded"]
    report: Dict[str, Any] = {"diffs": {}, "summary": {}}
    total_unique = set()

    for sec in sections:
        a_items = a.get(sec, []) if isinstance(a, dict) else []
        b_items = b.get(sec, []) if isinstance(b, dict) else []
        a_ids = ids_from_list(a_items)
        b_ids = ids_from_list(b_items)
        only_a = sorted(list(a_ids - b_ids))
        only_b = sorted(list(b_ids - a_ids))
        common = sorted(list(a_ids & b_ids))
        report["diffs"][sec] = {"only_a": only_a, "only_b": only_b, "common": common}
        report["summary"][sec] = {
            "count_a": len(a_ids),
            "count_b": len(b_ids),
            "only_a": len(only_a),
            "only_b": len(only_b),
            "common": len(common),
        }
        total_unique.update(a_ids)
        total_unique.update(b_ids)

    report["summary"]["total_unique_threads"] = len(total_unique)
    return report


def build_full_report(dir_a: Path, dir_b: Path) -> Dict[str, Any]:
    a_files = find_selection_files(dir_a)
    b_files = find_selection_files(dir_b)

    pairs: List[Tuple[Path, Path]] = []
    only_in_a = sorted([name for name in a_files.keys() if name not in b_files])
    only_in_b = sorted([name for name in b_files.keys() if name not in a_files])
    for name in sorted(set(a_files.keys()) & set(b_files.keys())):
        pairs.append((a_files[name], b_files[name]))

    report: Dict[str, Any] = {
        "dir_a": str(dir_a),
        "dir_b": str(dir_b),
        "matched_files": [p[0].name for p in pairs],
        "only_in_a": only_in_a,
        "only_in_b": only_in_b,
        "pairs": {},
    }

    for a_path, b_path in pairs:
        key = a_path.name
        comparison_out = compare_selections(load_json(a_path), load_json(b_path))
        report["pairs"][key] = comparison_out

    return report


def render_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# Model output comparison report")
    lines.append("")
    lines.append(f"- Directory A: `{report.get('dir_a')}`")
    lines.append(f"- Directory B: `{report.get('dir_b')}`")
    lines.append("")

    matched = report.get("matched_files", [])
    only_a = report.get("only_in_a", [])
    only_b = report.get("only_in_b", [])
    lines.append("## Summary")
    lines.append(f"- Matched files: {len(matched)}")
    if matched:
        for m in matched:
            lines.append(f"  - {m}")
    lines.append(f"- Only in A: {len(only_a)}")
    if only_a:
        for m in only_a:
            lines.append(f"  - {m}")
    lines.append(f"- Only in B: {len(only_b)}")
    if only_b:
        for m in only_b:
            lines.append(f"  - {m}")
    lines.append("")

    pairs = report.get("pairs", {})
    for name, pairdata in pairs.items():
        lines.append(f"## File: {name}")
        summary = pairdata.get("summary", {})
        sel = summary.get("selected", {})
        lines.append(f"- Selected: A={sel.get('count_a',0)} B={sel.get('count_b',0)} common={sel.get('common',0)}")
        border = summary.get("borderline", {})
        lines.append(f"- Borderline: A={border.get('count_a',0)} B={border.get('count_b',0)} common={border.get('common',0)}")
        exc = summary.get("excluded", {})
        lines.append(f"- Excluded: A={exc.get('count_a',0)} B={exc.get('count_b',0)} common={exc.get('common',0)}")
        lines.append("")

        diffs = pairdata.get("diffs", {})
        # Selected diffs
        sel_diff = diffs.get("selected", {})
        if sel_diff:
            lines.append("### Selected differences")
            if sel_diff.get("common"):
                lines.append(f"- Common selected ({len(sel_diff.get('common'))}): {', '.join(sel_diff.get('common'))}")
            if sel_diff.get("only_a"):
                lines.append(f"- Only in A ({len(sel_diff.get('only_a'))}): {', '.join(sel_diff.get('only_a'))}")
            if sel_diff.get("only_b"):
                lines.append(f"- Only in B ({len(sel_diff.get('only_b'))}): {', '.join(sel_diff.get('only_b'))}")
            lines.append("")

        # Borderline diffs
        b_diff = diffs.get("borderline", {})
        if b_diff:
            lines.append("### Borderline differences")
            if b_diff.get("common"):
                lines.append(f"- Common borderline ({len(b_diff.get('common'))}): {', '.join(b_diff.get('common'))}")
            if b_diff.get("only_a"):
                lines.append(f"- Only in A ({len(b_diff.get('only_a'))}): {', '.join(b_diff.get('only_a'))}")
            if b_diff.get("only_b"):
                lines.append(f"- Only in B ({len(b_diff.get('only_b'))}): {', '.join(b_diff.get('only_b'))}")
            lines.append("")

        # Excluded diffs
        e_diff = diffs.get("excluded", {})
        if e_diff:
            lines.append("### Excluded differences")
            if e_diff.get("common"):
                lines.append(f"- Common excluded ({len(e_diff.get('common'))}): {', '.join(e_diff.get('common'))}")
            if e_diff.get("only_a"):
                lines.append(f"- Only excluded in A ({len(e_diff.get('only_a'))}): {', '.join(e_diff.get('only_a'))}")
            if e_diff.get("only_b"):
                lines.append(f"- Only excluded in B ({len(e_diff.get('only_b'))}): {', '.join(e_diff.get('only_b'))}")
            lines.append("")

    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare model selection JSONs between two digest dirs and optionally render Markdown")
    parser.add_argument("dir_a", type=Path, help="First digest directory")
    parser.add_argument("dir_b", type=Path, help="Second digest directory")
    parser.add_argument("--out-json", type=Path, default=Path("phase5/tools/model_output_comparison_report.json"), help="Output JSON report path")
    parser.add_argument("--out-md", type=Path, default=None, help="Optional output Markdown path")
    args = parser.parse_args(argv)

    report = build_full_report(args.dir_a, args.dir_b)

    # write JSON
    out_json = args.out_json
    out_json.parent.mkdir(parents=True, exist_ok=True)
    with out_json.open("w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    print(f"Wrote comparison JSON report to {out_json}")

    # optionally write Markdown
    if args.out_md:
        md_text = render_markdown(report)
        out_md = args.out_md
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_text, encoding="utf-8")
        print(f"Wrote comparison Markdown report to {out_md}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
