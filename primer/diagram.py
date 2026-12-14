"""Animated diagrams without trusting model-written Mermaid.

The teacher returns a small JSON spec (nodes and edges). We validate it and generate the Mermaid text
ourselves, so the syntax is always valid. Edge order becomes the animation order (Mermaid 12.3+ step animation).
"""
from __future__ import annotations

import re
from typing import Optional

from .llm import parse_json
from .errors import LLMError

MAX_NODES, MAX_EDGES, MAX_LABEL = 10, 12, 40
_HEADING = re.compile(r"^##\s+Diagram\b[^\n]*$", re.IGNORECASE | re.MULTILINE)
_NEXT_HEADING = re.compile(r"^##\s+", re.MULTILINE)


def _clean(label: object) -> str:
    text = re.sub(r"[\"\[\]{}()<>|`@;#\\\n\r\t]", " ", str(label))
    return " ".join(text.split())[:MAX_LABEL]


def to_mermaid(spec: object) -> Optional[str]:
    """Mermaid flowchart text for a spec, or None if the spec is unusable."""
    if not isinstance(spec, dict):
        return None
    names: dict[str, str] = {}
    lines: list[str] = []
    for node in spec.get("nodes", [])[:MAX_NODES] if isinstance(spec.get("nodes"), list) else []:
        if isinstance(node, dict) and str(node.get("id", "")).strip() and _clean(node.get("label", "")):
            key = str(node["id"]).strip()
            if key not in names:
                names[key] = f"n{len(names) + 1}"
                lines.append(f'  {names[key]}["{_clean(node["label"])}"]')
    edges = []
    for edge in spec.get("edges", []) if isinstance(spec.get("edges"), list) else []:
        if isinstance(edge, dict) and str(edge.get("from", "")).strip() in names and str(edge.get("to", "")).strip() in names:
            edges.append(edge)
    edges = edges[:MAX_EDGES]
    if len(names) < 2 or not edges:
        return None
    steps = []
    for number, edge in enumerate(edges, start=1):
        src, dst = names[str(edge["from"]).strip()], names[str(edge["to"]).strip()]
        label = _clean(edge.get("label", ""))
        arrow = f'-->|"{label}"|' if label else "-->"
        lines.append(f"  {src} e{number}@{arrow} {dst}")
        steps.append(f"  e{number}@{{ step: {number} }}")
    direction = "LR" if len(names) <= 5 else "TB"
    return "\n".join([f"flowchart {direction}", *lines, *steps])


def convert_diagram(markdown: str, as_mermaid: bool = True) -> str:
    """Replace every '## Diagram' JSON block of the lesson with a Mermaid block (or drop an unusable one)."""
    position = 0
    while True:
        match = _HEADING.search(markdown, position)
        if not match:
            return markdown
        rest = markdown[match.end():]
        following = _NEXT_HEADING.search(rest)
        body = rest[: following.start()] if following else rest
        tail = rest[following.start():] if following else ""
        mermaid = None
        try:
            mermaid = to_mermaid(parse_json(body))
        except LLMError:
            pass
        head = markdown[: match.start()]
        if as_mermaid and mermaid:
            title = match.group(0).strip()
            markdown = f"{head}{title}\n\n```mermaid\n{mermaid}\n```\n\n{tail}".rstrip() + "\n"
            position = len(head) + len(title)
        else:
            markdown = (head + tail).rstrip() + "\n"
            position = len(head)
