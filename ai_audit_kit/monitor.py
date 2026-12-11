"""Silent-change monitor for endpoints a small organization relies on.

Snapshot a fixed probe set (LLM prompts or plain HTTP GETs) into a
baseline JSON file, then re-run the probes later and diff: exact-hash
match means unchanged, token similarity separates minor wording drift
from real behavior changes worth a human look.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

from .http_util import chat_completion, fetch
from .yamlmini import load_config_text


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def token_similarity(a: str, b: str) -> float:
    """Jaccard similarity over lowercase word tokens."""
    ta = set(re.findall(r"[a-z0-9]+", a.lower()))
    tb = set(re.findall(r"[a-z0-9]+", b.lower()))
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def load_probes(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        config = load_config_text(f.read(), path)
    if not isinstance(config, dict) or not config.get("probes"):
        raise ValueError(f"{path}: config must define a non-empty 'probes' list")
    return config


def run_probe(probe: dict, config: dict, mock_fixtures: dict | None = None) -> str:
    if mock_fixtures is not None:
        if probe["id"] in mock_fixtures:
            return str(mock_fixtures[probe["id"]])
        return str(probe.get("mock_response", ""))
    ptype = probe.get("type", "llm")
    if ptype == "http":
        result = fetch(str(probe.get("url", "")), timeout=20.0)
        if result.error:
            raise RuntimeError(f"probe {probe['id']}: {result.error}")
        return result.text
    base_url = os.environ.get("AI_AUDIT_BASE_URL") or config.get("base_url") or "https://api.openai.com/v1"
    model = os.environ.get("AI_AUDIT_MODEL") or config.get("model") or "gpt-4o-mini"
    api_key = os.environ.get(config.get("api_key_env") or "AI_AUDIT_API_KEY")
    messages = [{"role": "user", "content": str(probe.get("prompt", ""))}]
    return chat_completion(base_url, model, messages, api_key=api_key)


def take_snapshot(config: dict, mock_fixtures: dict | None = None) -> dict:
    probes = {}
    for probe in config.get("probes", []):
        text = run_probe(probe, config, mock_fixtures)
        probes[probe["id"]] = {"sha256": sha256_text(text), "text": text, "length": len(text)}
    return {
        "name": config.get("name", "monitor"),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "probes": probes,
    }


def compare(baseline: dict, current: dict, threshold: float = 0.9) -> dict:
    rows = []
    changed = 0
    for probe_id, base in baseline.get("probes", {}).items():
        cur = current.get("probes", {}).get(probe_id)
        if cur is None:
            rows.append({"id": probe_id, "status": "missing", "similarity": 0.0,
                         "baseline_sha256": base["sha256"], "current_sha256": None})
            changed += 1
            continue
        if cur["sha256"] == base["sha256"]:
            status, similarity = "unchanged", 1.0
        else:
            similarity = round(token_similarity(base["text"], cur["text"]), 3)
            status = "minor_change" if similarity >= threshold else "changed"
            if status == "changed":
                changed += 1
        rows.append({"id": probe_id, "status": status, "similarity": similarity,
                     "baseline_sha256": base["sha256"], "current_sha256": cur["sha256"],
                     "baseline_text": base["text"], "current_text": cur["text"]})
    return {
        "name": baseline.get("name", "monitor"),
        "baseline_captured_at": baseline.get("captured_at"),
        "checked_at": current.get("captured_at"),
        "threshold": threshold,
        "changed_probes": changed,
        "total_probes": len(rows),
        "alert": changed > 0,
        "probes": rows,
    }


def render_markdown(report: dict) -> str:
    verdict = "⚠️ CHANGE DETECTED" if report["alert"] else "✅ No material change"
    lines = [
        f"# Monitor check — {report['name']}",
        "",
        f"Baseline: {report['baseline_captured_at']} · Checked: {report['checked_at']} · "
        f"Similarity threshold: {report['threshold']}",
        "",
        f"**{verdict}** — {report['changed_probes']}/{report['total_probes']} probe(s) materially changed.",
        "",
        "| Probe | Status | Similarity |",
        "| --- | --- | --- |",
    ]
    for row in report["probes"]:
        lines.append(f"| {row['id']} | {row['status']} | {row['similarity']} |")
    for row in report["probes"]:
        if row["status"] in ("changed", "minor_change"):
            lines += ["", f"## {row['id']} ({row['status']}, similarity {row['similarity']})", "",
                      "**Baseline:**", "", row.get("baseline_text", ""), "",
                      "**Current:**", "", row.get("current_text", "")]
    lines += ["", "Generated by ai-audit-kit (prototype). A 'changed' flag means the endpoint's "
                  "behavior moved enough to deserve a human review — it does not by itself prove harm.", ""]
    return "\n".join(lines)


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(data: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
