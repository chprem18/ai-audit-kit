"""Rubric-based LLM output evaluation with pass/fail gates.

Modeled on the author's promptfoo evaluation-gate work: deterministic
checks first (contains / regex / length / JSON shape), optional
judge-model scoring second, and a hard gate on the overall pass rate.

Runs fully offline with ``--mock``: responses come from each case's
``mock_response`` (or a fixtures file), so the demo and tests need no
API key and no network.
"""

from __future__ import annotations

import json
import os
import re

from .http_util import chat_completion
from .yamlmini import load_config_text

CHECK_TYPES = ("contains", "not_contains", "regex", "min_length", "max_length",
               "json_parse", "json_has_keys", "starts_with")


def run_check(check: dict, response: str) -> dict:
    ctype = check.get("type", "")
    detail = ""
    passed = False
    if ctype == "contains":
        value = str(check.get("value", ""))
        hay = response if check.get("case_sensitive") else response.lower()
        needle = value if check.get("case_sensitive") else value.lower()
        passed = needle in hay
        detail = f"contains {value!r}"
    elif ctype == "not_contains":
        value = str(check.get("value", ""))
        passed = value.lower() not in response.lower()
        detail = f"does not contain {value!r}"
    elif ctype == "regex":
        pattern = str(check.get("pattern", ""))
        passed = re.search(pattern, response) is not None
        detail = f"matches /{pattern}/"
    elif ctype == "min_length":
        passed = len(response) >= int(check.get("value", 0))
        detail = f"length >= {check.get('value')} (got {len(response)})"
    elif ctype == "max_length":
        passed = len(response) <= int(check.get("value", 0))
        detail = f"length <= {check.get('value')} (got {len(response)})"
    elif ctype == "starts_with":
        value = str(check.get("value", ""))
        passed = response.lstrip().startswith(value)
        detail = f"starts with {value!r}"
    elif ctype == "json_parse":
        try:
            json.loads(response)
            passed = True
        except Exception:
            passed = False
        detail = "response parses as JSON"
    elif ctype == "json_has_keys":
        keys = [str(k) for k in check.get("keys", [])]
        try:
            data = json.loads(response)
            passed = isinstance(data, dict) and all(k in data for k in keys)
        except Exception:
            passed = False
        detail = f"JSON object has keys {keys}"
    else:
        detail = f"unknown check type {ctype!r}"
    return {"type": ctype, "passed": passed, "detail": detail}


def _judge_prompt(criteria: str, prompt: str, response: str) -> str:
    return (
        "You are grading an AI assistant's response.\n"
        f"Criteria: {criteria}\n\n"
        f"User prompt:\n{prompt}\n\nAssistant response:\n{response}\n\n"
        'Reply with only JSON: {"score": <0.0-1.0>, "reason": "<one sentence>"}'
    )


def _parse_judge(text: str) -> tuple[float, str]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            return max(0.0, min(1.0, float(data.get("score", 0)))), str(data.get("reason", ""))
        except Exception:
            pass
    return 0.0, "judge output was not parseable JSON"


def get_response(case: dict, config: dict, mock: bool, fixtures: dict | None) -> str:
    if mock:
        if fixtures and case["id"] in fixtures:
            return str(fixtures[case["id"]])
        if case.get("mock_response") is not None:
            return str(case["mock_response"])
        return ""
    base_url = os.environ.get("AI_AUDIT_BASE_URL") or config.get("base_url") or "https://api.openai.com/v1"
    model = os.environ.get("AI_AUDIT_MODEL") or config.get("model") or "gpt-4o-mini"
    api_key = os.environ.get(config.get("api_key_env") or "AI_AUDIT_API_KEY")
    messages = []
    if case.get("system"):
        messages.append({"role": "system", "content": str(case["system"])})
    messages.append({"role": "user", "content": str(case.get("prompt", ""))})
    return chat_completion(base_url, model, messages, api_key=api_key)


def get_judge_score(case: dict, config: dict, response: str, check_fraction: float, mock: bool) -> dict:
    criteria = str(case.get("judge_criteria") or (config.get("judge") or {}).get("criteria")
                   or "The response is accurate, helpful, and follows the instructions.")
    if mock:
        if case.get("mock_judge_score") is not None:
            return {"score": float(case["mock_judge_score"]), "reason": "fixture judge score (mock mode)"}
        return {"score": round(check_fraction, 3),
                "reason": "mock judge mirrors deterministic checks (offline demo)"}
    base_url = os.environ.get("AI_AUDIT_BASE_URL") or config.get("base_url") or "https://api.openai.com/v1"
    judge_cfg = config.get("judge") or {}
    model = judge_cfg.get("model") or os.environ.get("AI_AUDIT_MODEL") or config.get("model") or "gpt-4o-mini"
    api_key = os.environ.get(config.get("api_key_env") or "AI_AUDIT_API_KEY")
    text = chat_completion(base_url, model,
                           [{"role": "user", "content": _judge_prompt(criteria, str(case.get("prompt", "")), response)}],
                           api_key=api_key)
    score, reason = _parse_judge(text)
    return {"score": score, "reason": reason}


def run_eval(config: dict, mock: bool = False, fixtures: dict | None = None) -> dict:
    pass_threshold = float(config.get("pass_threshold", 0.7))
    min_pass_rate = float(config.get("min_pass_rate", 0.8))
    judge_enabled = bool((config.get("judge") or {}).get("enabled"))
    cases_out = []
    for case in config.get("cases", []):
        response = get_response(case, config, mock, fixtures)
        checks = [run_check(c, response) for c in case.get("checks", [])]
        check_fraction = (sum(1 for c in checks if c["passed"]) / len(checks)) if checks else 1.0
        judge = None
        score = check_fraction
        if judge_enabled:
            judge = get_judge_score(case, config, response, check_fraction, mock)
            score = 0.7 * check_fraction + 0.3 * judge["score"]
        cases_out.append({
            "id": case.get("id", ""),
            "prompt": case.get("prompt", ""),
            "response": response,
            "checks": checks,
            "check_fraction": round(check_fraction, 3),
            "judge": judge,
            "score": round(score, 3),
            "passed": score >= pass_threshold,
        })
    total = len(cases_out)
    passed = sum(1 for c in cases_out if c["passed"])
    pass_rate = (passed / total) if total else 0.0
    return {
        "name": config.get("name", "eval"),
        "mode": "mock" if mock else "live",
        "pass_threshold": pass_threshold,
        "min_pass_rate": min_pass_rate,
        "total_cases": total,
        "passed_cases": passed,
        "pass_rate": round(pass_rate, 3),
        "gate_passed": pass_rate >= min_pass_rate,
        "cases": cases_out,
    }


def load_eval_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        config = load_config_text(f.read(), path)
    if not isinstance(config, dict) or not config.get("cases"):
        raise ValueError(f"{path}: config must define a non-empty 'cases' list")
    return config


def render_markdown(report: dict) -> str:
    gate = "PASS ✅" if report["gate_passed"] else "FAIL ❌"
    lines = [
        f"# Eval report — {report['name']}",
        "",
        f"Mode: {report['mode']} · Cases passed: {report['passed_cases']}/{report['total_cases']} "
        f"({report['pass_rate']:.0%}) · Gate (≥{report['min_pass_rate']:.0%}): **{gate}**",
        "",
        "| Case | Score | Result | Checks | Judge |",
        "| --- | --- | --- | --- | --- |",
    ]
    for case in report["cases"]:
        checks = ", ".join(f"{'✓' if c['passed'] else '✗'} {c['detail']}" for c in case["checks"]) or "—"
        judge = f"{case['judge']['score']:.2f} — {case['judge']['reason']}" if case["judge"] else "—"
        lines.append(f"| {case['id']} | {case['score']:.2f} | {'PASS' if case['passed'] else 'FAIL'} | {checks} | {judge} |")
    lines += ["", "## Responses", ""]
    for case in report["cases"]:
        lines += [f"### {case['id']}", "", f"**Prompt:** {case['prompt']}", "",
                  "**Response:**", "", case["response"] or "(empty)", ""]
    lines.append("Generated by ai-audit-kit (prototype).")
    return "\n".join(lines)
