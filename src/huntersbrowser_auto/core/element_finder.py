"""Natural language element search using fuzzy string matching.

No LLM required — the agent IS the LLM. This module provides a fast,
deterministic convenience layer for common queries like "login button"
or "email input". The agent can also read the raw accessibility tree
and pick elements directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from huntersbrowser_auto.core.types import (
    INTERACTIVE_ROLES,
    ROLE_KEYWORDS,
    AccessibilityNode,
    FindResult,
    PageSnapshot,
)


@dataclass
class ElementFinder:
    """Find elements in a PageSnapshot using natural language queries."""

    min_confidence: float = 0.25
    max_results: int = 10

    # Scoring weights
    w_name: float = 0.40
    w_label: float = 0.30
    w_role: float = 0.20
    w_interactive: float = 0.10

    def find(
        self,
        query: str,
        snapshot: PageSnapshot,
        *,
        limit: int | None = None,
        interactive_only: bool = False,
    ) -> list[FindResult]:
        """Search for elements matching a natural language query.

        Args:
            query: Natural language like "login button", "email input", "submit"
            snapshot: The PageSnapshot from read_page()
            limit: Max results (default: self.max_results)
            interactive_only: If True, only search interactive elements

        Returns:
            List of FindResult sorted by confidence descending.
        """
        limit = limit or self.max_results
        parsed = _parse_query(query)
        candidates: list[FindResult] = []

        nodes = snapshot.nodes
        if interactive_only:
            nodes = [n for n in nodes if n.is_interactive]

        for node in nodes:
            if not node.ref:
                continue
            score, reasons = self._score_node(node, parsed)
            if score >= self.min_confidence:
                candidates.append(
                    FindResult(
                        ref=node.ref,
                        role=node.role,
                        name=node.name,
                        confidence=round(score, 3),
                        match_reasons=reasons,
                    )
                )

        candidates.sort(key=lambda r: r.confidence, reverse=True)
        return candidates[:limit]

    def _score_node(
        self, node: AccessibilityNode, parsed: _ParsedQuery
    ) -> tuple[float, list[str]]:
        """Score a single node against a parsed query."""
        reasons: list[str] = []
        scores: dict[str, float] = {}

        # --- Name score (weight: 0.40) ---
        if parsed.content_terms and node.name:
            name_score = fuzz.token_sort_ratio(
                node.name.lower(), parsed.content_text
            ) / 100.0
            scores["name"] = name_score
            if name_score > 0.5:
                reasons.append(f"name_match({name_score:.0%})")
        else:
            scores["name"] = 0.0

        # --- Label / description score (weight: 0.30) ---
        label_texts = [
            t
            for t in [node.description, node.value]
            if t
        ]
        if label_texts and parsed.content_terms:
            best_label = max(
                fuzz.token_sort_ratio(lt.lower(), parsed.content_text) / 100.0
                for lt in label_texts
            )
            scores["label"] = best_label
            if best_label > 0.5:
                reasons.append(f"label_match({best_label:.0%})")
        else:
            scores["label"] = 0.0

        # --- Role score (weight: 0.20) ---
        role_score = 0.0
        if parsed.role_hints:
            for hint_roles in parsed.role_hints:
                if node.role in hint_roles:
                    role_score = 1.0
                    reasons.append("role_match")
                    break
            # Partial match: the role contains a query term
            if role_score == 0.0:
                for term in parsed.content_terms:
                    if term in node.role or node.role in term:
                        role_score = 0.4
                        reasons.append("role_partial")
                        break
        scores["role"] = role_score

        # --- Interactive bonus (weight: 0.10) ---
        interactive_score = 1.0 if node.is_interactive else 0.0
        scores["interactive"] = interactive_score

        # --- Exact substring bonus ---
        if parsed.content_text and node.name:
            if parsed.content_text in node.name.lower():
                scores["name"] = max(scores["name"], 0.9)
                if "name_match" not in str(reasons):
                    reasons.append("exact_substring")

        total = (
            self.w_name * scores["name"]
            + self.w_label * scores["label"]
            + self.w_role * scores["role"]
            + self.w_interactive * scores["interactive"]
        )

        return total, reasons


# ---------------------------------------------------------------------------
# Query parsing
# ---------------------------------------------------------------------------

@dataclass
class _ParsedQuery:
    """A parsed natural-language query."""

    raw: str = ""
    content_terms: list[str] = field(default_factory=list)
    content_text: str = ""
    role_hints: list[set[str]] = field(default_factory=list)


_SPLIT_RE = re.compile(r"[\s\-_/]+")


def _parse_query(query: str) -> _ParsedQuery:
    """Split a natural language query into content terms and role hints."""
    tokens = _SPLIT_RE.split(query.strip().lower())
    content: list[str] = []
    role_hints: list[set[str]] = []

    for token in tokens:
        if not token:
            continue
        matched_roles = ROLE_KEYWORDS.get(token)
        if matched_roles:
            role_hints.append(matched_roles)
        else:
            content.append(token)

    # If the query is ONLY role keywords (e.g. "button"), treat them as content too
    if not content and role_hints:
        content = [query.strip().lower()]

    return _ParsedQuery(
        raw=query,
        content_terms=content,
        content_text=" ".join(content),
        role_hints=role_hints,
    )
