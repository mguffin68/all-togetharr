"""Audit Cardigann definition files: compile-check every *.yml in a directory."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from all_togetharr.indexers.cardigann.compile import Finding, compile_definition


def audit(directory: Path) -> tuple[int, list[Finding]]:
    """Compile-check every *.yml directly in `directory`, sorted by name."""
    directory = Path(directory)
    files = sorted(p for p in directory.glob("*.yml") if p.is_file())
    findings: list[Finding] = []
    for path in files:
        findings.extend(compile_definition(path))
    return len(files), findings


def format_report(total: int, findings: list[Finding]) -> str:
    files_with_findings = len({f.source for f in findings})
    ok = total - files_with_findings
    lines = [
        f"definitions: {total}",
        f"ok: {ok}",
        f"with findings: {files_with_findings}",
        f"findings: {len(findings)}",
    ]
    counts = Counter(f.construct for f in findings)
    for construct, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"  {construct}: {count}")
    for f in findings:
        first_line = f.message.splitlines()[0] if f.message.splitlines() else ""
        lines.append(f"{f.source} {f.path} [{f.construct}] {first_line}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: cardigann_audit.py <directory>", file=sys.stderr)
        return 2
    directory = Path(args[0])
    if not directory.is_dir():
        print("usage: cardigann_audit.py <directory>", file=sys.stderr)
        return 2
    total, findings = audit(directory)
    print(format_report(total, findings))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
