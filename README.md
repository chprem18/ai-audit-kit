# ai-audit-kit

Small, open tools that help a small organization audit the AI systems it depends on — before those systems quietly change underneath it.

**Status: prototype, December 2026.** Built by Prem Chand Chekuri, distilled from three pieces of applied work done that month: a GEO/AI-visibility audit pipeline for local businesses, a promptfoo-style evaluation gate for LLM drafts, and multi-provider LLM routing where the same prompt can silently be answered by a different model. This kit packages the audit ideas from that work into tools a two-person nonprofit or clinic can actually run.

Python 3.10+, standard library only (PyYAML is used when installed; a built-in subset parser covers the example configs otherwise). No accounts, no telemetry, no credentials in code — API keys come from environment variables.

## The three tools

### 1. `audit-site` — can AI assistants find and quote you?

Fetches a homepage plus `robots.txt`, `llms.txt`, and `sitemap.xml`, then scores AI visibility across ten weighted categories totaling 100 points: AI crawler access (14), llms.txt (6), structured data (14), titles & descriptions (11), content depth (8), freshness (6), trust signals (6), AI discovery (3), brand consistency (12), quotable answers (20). The output is a score, a band (Foundation / Developing / Strong / Excellent), and a ranked fix list ordered by points at stake — written for a non-technical owner, not an SEO consultant.

```bash
python3 -m ai_audit_kit audit-site https://example.com \
  --out-md report.md --out-json report.json
```

### 2. `eval` — does the model still answer the way you approved?

A rubric-based evaluation runner for OpenAI-compatible endpoints. Deterministic checks first (`contains`, `regex`, `min/max_length`, `json_parse`, `json_has_keys`, `starts_with`, `not_contains`), optional judge-model scoring second, and a hard pass/fail gate on the overall pass rate (exit code 1 when the gate fails, so it can guard a deploy or a cron job). Runs fully offline with `--mock`.

```bash
# offline demo — no key, no network
python3 -m ai_audit_kit eval --config examples/rubric.example.yaml --mock \
  --out-md eval-report.md --out-json eval-report.json

# live run against your provider
AI_AUDIT_API_KEY=... AI_AUDIT_BASE_URL=https://api.openai.com/v1 \
  python3 -m ai_audit_kit eval --config examples/rubric.example.yaml
```

### 3. `monitor` — did the endpoint change while you weren't looking?

Snapshot an endpoint's answers to a fixed probe set (LLM prompts or plain HTTP GETs) into a baseline JSON file. Re-run later and diff: exact-hash match means unchanged, token similarity separates harmless rewording (`minor_change`) from behavior changes that deserve a human look (`changed`, exit code 1). This is the tool for the most common small-org AI incident: a vendor updates a model, a policy answer flips from "30-day refunds" to "store credit only," and nobody notices for a month.

```bash
python3 -m ai_audit_kit monitor snapshot --probes examples/probes.example.json \
  --mock-file examples/mock_monitor_v1.json --out baseline.json

python3 -m ai_audit_kit monitor check --probes examples/probes.example.json \
  --baseline baseline.json --mock-file examples/mock_monitor_v2.json \
  --out-md monitor-report.md
```

## Quickstart

```bash
git clone <this repo> && cd ai-audit-kit
python3 -m unittest discover -s tests -v        # 12 tests, offline

python3 -m ai_audit_kit audit-site https://example.com
python3 -m ai_audit_kit audit-site --html-file examples/fixtures/sample-site.html \
  --robots-file examples/fixtures/sample-robots.txt --sitemap-ok
python3 -m ai_audit_kit eval --config examples/rubric.example.yaml --mock
```

## Example outputs

Real outputs from the commands above live in [`examples/`](examples/):

| File | What it shows |
| --- | --- |
| `example-com-audit.md` | Live audit of example.com — 23/100 (Foundation): a placeholder page with almost nothing for an AI to quote. |
| `sample-site-audit.md` | Offline audit of a fictional community clinic fixture — 84.8/100 (Strong), with ranked fixes (missing llms.txt, GPTBot blocked in robots.txt). |
| `eval-report.md` | Mock eval of a helpdesk assistant: 3/4 cases pass, gate passes; the failing case is a refund answer that omits the concrete 30-day window. |
| `monitor-report.md` | Baseline vs. drifted endpoint: refund policy flagged `changed` (similarity 0.08), hours rewording `minor_change` (0.95), escalation `unchanged`. |

## Configuration

- **Eval rubrics** are YAML or JSON: `cases` with `prompt`, `checks`, optional `judge_criteria`, and `mock_response` for offline runs. See `examples/rubric.example.yaml`.
- **Probe sets** are JSON or YAML: `probes` with `type: llm` (prompt) or `type: http` (url). See `examples/probes.example.json`.
- **Endpoints**: any OpenAI-compatible `/chat/completions` API. Configure with `base_url`/`model` in the config, or `AI_AUDIT_BASE_URL` / `AI_AUDIT_MODEL` / `AI_AUDIT_API_KEY` in the environment. Keys are read from the environment only and never written to reports.

## Honest scope

This is a prototype, not a compliance product:

- The site score is a heuristic readiness signal. It cannot guarantee placement in any AI system, and category weights are judgment calls, documented in `site_audit.py` so they can be argued with.
- Deterministic checks catch format and keyword failures; they cannot judge truth. The judge-model score is a second opinion, not ground truth — mock mode mirrors the deterministic checks and says so in the report.
- The monitor flags change, not harm. A `changed` probe means "a human should look," and the threshold is yours to tune.
- Audits fetch public pages only, respect the target's robots.txt for the crawler-access check, and make a handful of requests per run. There is no crawling of private or authenticated content.

## Roadmap

- Scheduled monitoring with alert delivery (email/webhook) for organizations without a DevOps person.
- Shared, community-maintained probe libraries for common small-org use cases (clinic intake, benefits eligibility, donor FAQs).
- Multi-page site audits and llms.txt generation from an existing sitemap.
- Eval case packs for multilingual and low-resource-language responses.

## License

MIT — see [LICENSE](LICENSE). Contributions welcome; small, well-tested changes preferred.
