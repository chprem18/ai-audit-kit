"""ai-audit-kit: small, open tools for auditing AI systems a small
organization depends on.

Prototype built December 2026. Three capabilities:

- ``audit-site``: score how findable and quotable a website is for AI
  assistants (AI crawler access, llms.txt, structured data, and more).
- ``eval``: rubric-based evaluation of LLM outputs with deterministic
  checks, optional judge-model scoring, and pass/fail gates.
- ``monitor``: snapshot an endpoint's answers to a fixed probe set and
  flag silent behavior changes against a baseline.
"""

__version__ = "0.1.0"
