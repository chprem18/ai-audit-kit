"""AI visibility audit for a website.

Scores how findable, readable and quotable a site is for AI assistants,
across ten weighted categories totaling 100 points. The categories and
weights follow the GEO audit model used in the author's December 2026
local-business audit work (AI crawler access 14, llms.txt 6, structured
data 14, titles/descriptions 11, content depth 8, freshness 6, trust
signals 6, AI discovery 3, brand consistency 12, quotable answers 20).
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .http_util import fetch

AI_BOTS = [
    "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "anthropic-ai",
    "PerplexityBot", "Google-Extended", "CCBot", "Bytespaw",
    "meta-externalagent", "Applebot-Extended", "Amazonbot",
]

CATEGORIES = [
    ("ai_crawler_access", "AI crawler access", 14),
    ("llms_txt", "llms.txt", 6),
    ("structured_data", "Structured data", 14),
    ("titles_descriptions", "Titles & descriptions", 11),
    ("content_depth", "Content depth", 8),
    ("freshness", "Freshness", 6),
    ("trust_signals", "Trust signals", 6),
    ("ai_discovery", "AI discovery & listings", 3),
    ("brand_consistency", "Brand consistency", 12),
    ("quotable_answers", "Quotable answers", 20),
]


def band(score: float) -> str:
    if score >= 90:
        return "Excellent"
    if score >= 70:
        return "Strong"
    if score >= 40:
        return "Developing"
    return "Foundation"


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.metas: dict[str, str] = {}
        self.headings: list[tuple[int, str]] = []
        self.paragraphs: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.json_ld: list[str] = []
        self.has_microdata = False
        self.has_favicon = False
        self.list_count = 0
        self.table_count = 0
        self._capture: list[str] | None = None
        self._capture_kind = ""
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
            if tag == "script" and a.get("type", "").strip() == "application/ld+json":
                self._capture = []
                self._capture_kind = "jsonld"
            return
        if "itemscope" in a:
            self.has_microdata = True
        if tag == "title":
            self._capture, self._capture_kind = [], "title"
        elif tag == "meta":
            key = a.get("name") or a.get("property") or ""
            if key and a.get("content") is not None:
                self.metas[key.lower()] = a["content"]
        elif tag in ("h1", "h2", "h3"):
            self._capture, self._capture_kind = [], tag
        elif tag == "p":
            self._capture, self._capture_kind = [], "p"
        elif tag == "a":
            self._capture, self._capture_kind = [], "a"
            self._href = a.get("href", "")
        elif tag == "link" and "icon" in a.get("rel", ""):
            self.has_favicon = True
        elif tag in ("ul", "ol"):
            self.list_count += 1
        elif tag == "table":
            self.table_count += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            if self._capture_kind == "jsonld" and self._capture is not None:
                self.json_ld.append("".join(self._capture))
                self._capture = None
                self._capture_kind = ""
            self._skip = max(0, self._skip - 1)
            return
        if self._capture is None:
            return
        text = " ".join("".join(self._capture).split())
        kind = self._capture_kind
        if kind == "title" and tag == "title":
            self.title = text
        elif kind in ("h1", "h2", "h3") and tag == kind:
            self.headings.append((int(kind[1]), text))
        elif kind == "p" and tag == "p":
            if text:
                self.paragraphs.append(text)
        elif kind == "a" and tag == "a":
            self.links.append((getattr(self, "_href", ""), text))
        else:
            return
        self._capture = None
        self._capture_kind = ""

    def handle_data(self, data):
        if self._capture is not None:
            self._capture.append(data)


def parse_page(html: str) -> PageParser:
    parser = PageParser()
    parser.feed(html or "")
    return parser


def parse_robots(text: str) -> dict[str, list[str]]:
    """Return {user-agent-lower: [disallow paths]} plus '__sitemaps__'."""
    groups: dict[str, list[str]] = {}
    sitemaps: list[str] = []
    agents: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            agents = [value.lower()]
            groups.setdefault(agents[0], [])
        elif key == "disallow" and agents:
            groups.setdefault(agents[0], []).append(value)
        elif key == "sitemap":
            sitemaps.append(value)
    groups["__sitemaps__"] = sitemaps
    return groups


def bot_blocked(groups: dict, bot: str) -> bool:
    for agent in (bot.lower(), "*"):
        for path in groups.get(agent, []):
            if path == "/":
                return True
    return False


def _json_ld_types(page: PageParser) -> tuple[list[str], list[dict]]:
    types, objects = [], []
    for blob in page.json_ld:
        try:
            data = json.loads(blob)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict):
                objects.append(item)
                t = item.get("@type")
                if isinstance(t, list):
                    types.extend(str(x) for x in t)
                elif t:
                    types.append(str(t))
                graph = item.get("@graph")
                if isinstance(graph, list):
                    for node in graph:
                        if isinstance(node, dict) and node.get("@type"):
                            objects.append(node)
                            types.append(str(node["@type"]))
    return types, objects


def score_site(page: PageParser, robots_text: str | None, llms_text: str | None,
               sitemap_ok: bool, page_headers: dict | None = None, is_https: bool = True) -> dict:
    """Score a parsed page plus companion resources. Pure; testable offline."""
    page_headers = {k.lower(): v for k, v in (page_headers or {}).items()}
    results: dict[str, dict] = {}

    def put(key, points, findings, fixes):
        maximum = dict((k, m) for k, _, m in CATEGORIES)[key]
        results[key] = {"points": round(min(points, maximum), 1), "max": maximum,
                        "findings": findings, "fixes": fixes}

    # 1. AI crawler access
    if robots_text is None:
        put("ai_crawler_access", 12, ["No robots.txt found; crawlers are allowed by default."],
            ["Add a robots.txt that explicitly welcomes AI crawlers you want to allow."])
    else:
        groups = parse_robots(robots_text)
        blocked = [b for b in AI_BOTS if bot_blocked(groups, b)]
        allowed = len(AI_BOTS) - len(blocked)
        pts = 14 * allowed / len(AI_BOTS)
        findings = [f"{allowed}/{len(AI_BOTS)} known AI crawlers allowed by robots.txt."]
        fixes = []
        if blocked:
            findings.append("Blocked: " + ", ".join(blocked))
            fixes.append("Remove the blanket Disallow for AI crawlers you want indexing your content "
                         f"({', '.join(blocked[:4])}…) or scope it to private paths only.")
        put("ai_crawler_access", pts, findings, fixes)

    # 2. llms.txt
    if llms_text:
        pts = 6 if len(llms_text.strip()) >= 50 else 3
        put("llms_txt", pts, [f"llms.txt present ({len(llms_text.strip())} chars)."],
            [] if pts == 6 else ["Expand llms.txt with a short site summary and links to key pages."])
    else:
        put("llms_txt", 0, ["No llms.txt found."],
            ["Add /llms.txt: a short plain-text summary of who you are, what you offer, and links to key pages."])

    # 3. Structured data
    types, objects = _json_ld_types(page)
    pts, findings, fixes = 0, [], []
    if page.json_ld:
        pts += 6
        findings.append(f"{len(page.json_ld)} JSON-LD block(s); types: {', '.join(sorted(set(types))) or 'unparsed'}.")
    else:
        fixes.append("Add schema.org JSON-LD (Organization or LocalBusiness, WebSite) so AI systems can identify you reliably.")
    if any(t in types for t in ("Organization", "LocalBusiness", "WebSite", "Corporation", "NGO",
                                 "MedicalClinic", "MedicalOrganization", "EducationalOrganization",
                                 "GovernmentOrganization", "Dentist", "Physician")):
        pts += 4
    elif page.json_ld:
        fixes.append("Include an Organization/LocalBusiness entity with name, url, and contact details in your JSON-LD.")
    if any(t in types for t in ("FAQPage", "Product", "Article", "Service", "HowTo")):
        pts += 2
    if page.has_microdata:
        pts += 2
        findings.append("Microdata (itemscope) present.")
    put("structured_data", pts, findings, fixes)

    # 4. Titles & descriptions
    pts, findings, fixes = 0, [], []
    title = page.title
    if title:
        pts += 3
        if 15 <= len(title) <= 65:
            pts += 2
        else:
            fixes.append(f"Tune the page title length (currently {len(title)} chars; aim for 15–65).")
        findings.append(f"Title: {title!r}")
    else:
        fixes.append("Add a descriptive <title> naming the organization and what it does.")
    desc = page.metas.get("description", "")
    if desc:
        pts += 3
        if 50 <= len(desc) <= 165:
            pts += 1
        else:
            fixes.append(f"Tune the meta description length (currently {len(desc)} chars; aim for 50–165).")
    else:
        fixes.append("Add a meta description summarizing the organization in one or two sentences.")
    if page.metas.get("og:title") and page.metas.get("og:description"):
        pts += 1
    else:
        fixes.append("Add Open Graph title/description so shared and AI-fetched previews describe you correctly.")
    if page.metas.get("canonical") or page.metas.get("og:url"):
        pts += 1
    put("titles_descriptions", pts, findings, fixes)

    # 5. Content depth
    words = sum(len(p.split()) for p in page.paragraphs) + sum(len(t.split()) for _, t in page.headings)
    pts = 4 if words >= 300 else 2 if words >= 150 else 1 if words >= 50 else 0
    findings = [f"~{words} words of visible copy across {len(page.paragraphs)} paragraphs."]
    fixes = []
    if words < 300:
        fixes.append("Add substantive copy: what you do, who you serve, and how to reach you (300+ words on key pages).")
    if any(level == 1 for level, _ in page.headings):
        pts += 2
    else:
        fixes.append("Add a single clear H1 headline.")
    if len(page.headings) >= 3:
        pts += 1
    if len(page.paragraphs) >= 3:
        pts += 1
    put("content_depth", pts, findings, fixes)

    # 6. Freshness
    pts, findings, fixes = 0, [], []
    if page.metas.get("article:modified_time") or any("dateModified" in o or "datePublished" in o for o in objects):
        pts += 3
        findings.append("Machine-readable modified/published date present.")
    if page_headers.get("last-modified"):
        pts += 2
        findings.append(f"Last-Modified header: {page_headers['last-modified']}")
    body_text = " ".join(page.paragraphs)
    if re.search(r"\b(202[4-9]|203\d)\b", body_text):
        pts += 1
    if pts < 3:
        fixes.append("Publish visible, machine-readable dates (article:modified_time or dateModified) so AI systems can judge freshness.")
    put("freshness", pts, findings, fixes)

    # 7. Trust signals
    pts, findings, fixes = 0, [], []
    if is_https:
        pts += 2
    else:
        fixes.append("Serve the site over HTTPS.")
    hrefs = " ".join(h for h, _ in page.links).lower()
    link_text = " ".join(t for _, t in page.links).lower()
    if "mailto:" in hrefs or "tel:" in hrefs or "contact" in hrefs or "contact" in link_text:
        pts += 2
    else:
        fixes.append("Add a visible contact path (email, phone, or contact page).")
    if "about" in hrefs or "about" in link_text:
        pts += 1
    if "privacy" in hrefs or "privacy" in link_text:
        pts += 1
    put("trust_signals", pts, findings, fixes)

    # 8. AI discovery
    pts, findings, fixes = 0, [], []
    if sitemap_ok:
        pts += 2
        findings.append("sitemap.xml reachable.")
    else:
        fixes.append("Publish a sitemap.xml listing your public pages.")
    if robots_text and parse_robots(robots_text).get("__sitemaps__"):
        pts += 1
    elif sitemap_ok:
        fixes.append("Reference the sitemap from robots.txt (Sitemap: line).")
    put("ai_discovery", pts, findings, fixes)

    # 9. Brand consistency
    pts, findings, fixes = 0, [], []
    site_name = page.metas.get("og:site_name", "")
    schema_names = [str(o.get("name", "")) for o in objects if o.get("name")]
    if site_name:
        pts += 3
        findings.append(f"og:site_name: {site_name!r}")
    else:
        fixes.append("Set og:site_name so previews and AI summaries name you consistently.")
    brand = site_name or (schema_names[0] if schema_names else "")
    if brand and any(brand.lower() in n.lower() or n.lower() in brand.lower() for n in schema_names):
        pts += 4
    elif brand:
        fixes.append("Make the schema.org name match your og:site_name exactly.")
    if brand and brand.lower() in title.lower():
        pts += 3
    elif brand:
        fixes.append("Include your organization name in the page title.")
    if page.has_favicon:
        pts += 2
    put("brand_consistency", pts, findings, fixes)

    # 10. Quotable answers
    pts, findings, fixes = 0, [], []
    if "FAQPage" in types:
        pts += 6
        findings.append("FAQPage schema present.")
    else:
        fixes.append("Add an FAQ section with FAQPage schema answering your most common questions directly.")
    q_headings = [t for _, t in page.headings
                  if t.rstrip().endswith("?") or re.match(r"(?i)^(how|what|why|when|where|who|can|do|does)\b", t)]
    if len(q_headings) >= 2:
        pts += 5
    elif len(q_headings) == 1:
        pts += 3
    else:
        fixes.append("Use question-style headings (\"How much does X cost?\") with a direct answer underneath.")
    findings.append(f"{len(q_headings)} question-style heading(s).")
    if page.list_count:
        pts += 3
    if page.table_count:
        pts += 2
    answer_paras = [p for p in page.paragraphs if 100 <= len(p) <= 400]
    if len(answer_paras) >= 2:
        pts += 4
    elif len(answer_paras) == 1:
        pts += 2
    else:
        fixes.append("Write short, self-contained answer paragraphs (100–400 chars) that an AI can quote verbatim.")
    put("quotable_answers", pts, findings, fixes)

    total = round(sum(r["points"] for r in results.values()), 1)
    ranked_fixes = []
    for key, label, maximum in CATEGORIES:
        lost = maximum - results[key]["points"]
        for fix in results[key]["fixes"]:
            ranked_fixes.append({"category": label, "points_at_stake": round(lost, 1), "fix": fix})
    ranked_fixes.sort(key=lambda f: -f["points_at_stake"])
    return {
        "score": total,
        "band": band(total),
        "categories": {k: {"label": label, **results[k]} for k, label, _ in CATEGORIES},
        "top_fixes": ranked_fixes[:5],
        "all_fixes": ranked_fixes,
    }


def audit_site(url: str, timeout: float = 15.0) -> dict:
    """Fetch a site and its companion resources, then score it."""
    if not urlparse(url).scheme:
        url = "https://" + url
    page_res = fetch(url, timeout=timeout)
    if page_res.error:
        raise RuntimeError(f"could not fetch {url}: {page_res.error}")
    base = f"{urlparse(page_res.url).scheme}://{urlparse(page_res.url).netloc}"
    robots = fetch(urljoin(base + "/", "robots.txt"), timeout=timeout)
    llms = fetch(urljoin(base + "/", "llms.txt"), timeout=timeout)
    sitemap = fetch(urljoin(base + "/", "sitemap.xml"), timeout=timeout)
    result = score_site(
        parse_page(page_res.text),
        robots.text if robots.ok else None,
        llms.text if llms.ok else None,
        sitemap_ok=sitemap.ok,
        page_headers=page_res.headers,
        is_https=urlparse(page_res.url).scheme == "https",
    )
    result["url"] = page_res.url
    result["fetched"] = {"page_status": page_res.status, "robots_status": robots.status,
                         "llms_status": llms.status, "sitemap_status": sitemap.status}
    return result


def audit_fixture(html: str, robots_text: str | None = None, llms_text: str | None = None,
                  sitemap_ok: bool = False) -> dict:
    """Score local fixture content (offline demos and tests)."""
    result = score_site(parse_page(html), robots_text, llms_text, sitemap_ok)
    result["url"] = "(local fixture)"
    return result


def render_markdown(result: dict) -> str:
    lines = [
        f"# AI visibility audit — {result.get('url', '')}",
        "",
        f"**Score: {result['score']}/100 ({result['band']})**",
        "",
        "## Top fixes",
        "",
    ]
    if result["top_fixes"]:
        for i, fix in enumerate(result["top_fixes"], 1):
            lines.append(f"{i}. **{fix['category']}** ({fix['points_at_stake']} pts at stake) — {fix['fix']}")
    else:
        lines.append("No fixes identified. Keep content fresh and re-audit after major site changes.")
    lines += ["", "## Category breakdown", "", "| Category | Score | Findings |", "| --- | --- | --- |"]
    for key, label, _ in CATEGORIES:
        cat = result["categories"][key]
        findings = "<br>".join(cat["findings"]) or "—"
        lines.append(f"| {label} | {cat['points']}/{cat['max']} | {findings} |")
    lines += ["", "Generated by ai-audit-kit (prototype). Scores are a heuristic readiness signal, "
                  "not a guarantee of placement in any AI system.", ""]
    return "\n".join(lines)
