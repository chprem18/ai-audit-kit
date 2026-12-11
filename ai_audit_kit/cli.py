"""Command-line interface: audit-site, eval, monitor."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .eval_runner import load_eval_config, render_markdown as eval_markdown, run_eval
from .monitor import compare, load_json, load_probes, render_markdown as monitor_markdown, save_json, take_snapshot
from .site_audit import audit_fixture, audit_site, render_markdown as audit_markdown


def _write(text: str, path: str | None) -> None:
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


def _read(path: str | None) -> str | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def cmd_audit_site(args) -> int:
    if args.html_file:
        result = audit_fixture(
            _read(args.html_file) or "",
            robots_text=_read(args.robots_file),
            llms_text=_read(args.llms_file),
            sitemap_ok=args.sitemap_ok,
        )
    else:
        result = audit_site(args.url, timeout=args.timeout)
    if args.out_json:
        save_json(result, args.out_json)
    _write(audit_markdown(result), args.out_md)
    print(f"Score: {result['score']}/100 ({result['band']})", file=sys.stderr)
    return 0


def cmd_eval(args) -> int:
    config = load_eval_config(args.config)
    fixtures = load_json(args.fixtures) if args.fixtures else None
    report = run_eval(config, mock=args.mock, fixtures=fixtures)
    if args.out_json:
        save_json(report, args.out_json)
    _write(eval_markdown(report), args.out_md)
    print(f"Gate: {'PASS' if report['gate_passed'] else 'FAIL'} "
          f"({report['passed_cases']}/{report['total_cases']} cases)", file=sys.stderr)
    return 0 if (report["gate_passed"] or args.no_fail) else 1


def cmd_monitor(args) -> int:
    config = load_probes(args.probes)
    fixtures = load_json(args.mock_file) if args.mock_file else None
    if args.action == "snapshot":
        snapshot = take_snapshot(config, mock_fixtures=fixtures)
        save_json(snapshot, args.out)
        print(f"Baseline saved to {args.out} ({len(snapshot['probes'])} probes)", file=sys.stderr)
        return 0
    baseline = load_json(args.baseline)
    current = take_snapshot(config, mock_fixtures=fixtures)
    report = compare(baseline, current, threshold=args.threshold)
    if args.out_json:
        save_json(report, args.out_json)
    _write(monitor_markdown(report), args.out_md)
    print(f"Changed probes: {report['changed_probes']}/{report['total_probes']}", file=sys.stderr)
    return 0 if (not report["alert"] or args.no_fail) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-audit-kit",
                                     description="Audit AI systems a small organization depends on.")
    parser.add_argument("--version", action="version", version=f"ai-audit-kit {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("audit-site", help="Score a website's AI visibility (0–100).")
    p.add_argument("url", nargs="?", default="", help="Site URL, e.g. https://example.com")
    p.add_argument("--out-md", help="Write the Markdown report here (default: stdout)")
    p.add_argument("--out-json", help="Also write the JSON report here")
    p.add_argument("--timeout", type=float, default=15.0)
    p.add_argument("--html-file", help="Audit a local HTML file instead of fetching (offline demo)")
    p.add_argument("--robots-file", help="Local robots.txt to pair with --html-file")
    p.add_argument("--llms-file", help="Local llms.txt to pair with --html-file")
    p.add_argument("--sitemap-ok", action="store_true", help="Treat sitemap.xml as reachable (fixture mode)")
    p.set_defaults(func=cmd_audit_site)

    p = sub.add_parser("eval", help="Run a rubric-based LLM evaluation with pass/fail gates.")
    p.add_argument("--config", required=True, help="Eval config (YAML or JSON)")
    p.add_argument("--mock", action="store_true", help="Offline demo mode: use mock responses, no network or API key")
    p.add_argument("--fixtures", help="JSON file mapping case id -> response (mock mode)")
    p.add_argument("--out-md", help="Write the Markdown report here (default: stdout)")
    p.add_argument("--out-json", help="Also write the JSON report here")
    p.add_argument("--no-fail", action="store_true", help="Exit 0 even when the gate fails")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("monitor", help="Snapshot endpoint probes and flag silent changes.")
    p.add_argument("action", choices=["snapshot", "check"])
    p.add_argument("--probes", required=True, help="Probe config (YAML or JSON)")
    p.add_argument("--out", help="Baseline file to write (snapshot)")
    p.add_argument("--baseline", help="Baseline file to compare against (check)")
    p.add_argument("--mock-file", help="JSON file mapping probe id -> response (offline demo)")
    p.add_argument("--threshold", type=float, default=0.9, help="Similarity at/above which drift is 'minor'")
    p.add_argument("--out-md", help="Write the Markdown report here (check; default: stdout)")
    p.add_argument("--out-json", help="Also write the JSON report here (check)")
    p.add_argument("--no-fail", action="store_true", help="Exit 0 even when changes are detected")
    p.set_defaults(func=cmd_monitor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "audit-site" and not args.url and not args.html_file:
        parser.error("audit-site needs a URL or --html-file")
    if args.command == "monitor" and args.action == "snapshot" and not args.out:
        parser.error("monitor snapshot needs --out")
    if args.command == "monitor" and args.action == "check" and not args.baseline:
        parser.error("monitor check needs --baseline")
    try:
        return args.func(args)
    except (RuntimeError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
