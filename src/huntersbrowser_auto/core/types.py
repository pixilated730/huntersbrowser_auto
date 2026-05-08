"""Core data models for huntersbrowser_auto."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AccessibilityNode(BaseModel):
    """A single node in the accessibility tree with a ref ID for interaction."""

    ref: str = ""
    role: str = ""
    name: str = ""
    value: str | None = None
    description: str | None = None
    focused: bool = False
    checked: bool | None = None
    selected: bool | None = None
    expanded: bool | None = None
    required: bool | None = None
    disabled: bool | None = None
    level: int | None = None
    depth: int = 0
    children: list[AccessibilityNode] = Field(default_factory=list)

    @property
    def is_interactive(self) -> bool:
        return self.role in INTERACTIVE_ROLES


class PageSnapshot(BaseModel):
    """Full page accessibility snapshot with element refs."""

    url: str
    title: str
    nodes: list[AccessibilityNode] = Field(default_factory=list)
    tree: AccessibilityNode | None = None
    interactive_count: int = 0
    total_count: int = 0

    def format_tree(self, max_chars: int = 50_000) -> str:
        """Format the tree as indented text with ref IDs."""
        if not self.tree:
            return "(empty page)"
        lines: list[str] = []
        _format_node(self.tree, lines, max_chars)
        return "\n".join(lines)


class FindResult(BaseModel):
    """Result of a natural language element search."""

    ref: str
    role: str
    name: str
    confidence: float
    match_reasons: list[str] = Field(default_factory=list)


class ActionResult(BaseModel):
    """Result of a browser interaction."""

    success: bool
    error: str | None = None
    url: str | None = None
    title: str | None = None


class PageState(BaseModel):
    """Current page state after navigation."""

    url: str
    title: str
    cookies: list[dict] = Field(default_factory=list)


class LoginResult(BaseModel):
    """Result of an auto-login attempt."""

    success: bool
    error: str | None = None
    url: str | None = None
    cookies: list[dict] = Field(default_factory=list)
    strategy: str | None = None


class CapturedRequest(BaseModel):
    """A captured network request."""

    url: str
    method: str = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    post_data: str | None = None
    resource_type: str = ""
    status: int | None = None
    response_headers: dict[str, str] = Field(default_factory=dict)
    timestamp: float = 0.0


class Evidence(BaseModel):
    """Pentest evidence snapshot."""

    label: str
    url: str
    screenshot: bytes | None = None
    cookies: list[dict] = Field(default_factory=list)
    requests: list[CapturedRequest] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    timestamp: float = 0.0


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

INTERACTIVE_ROLES = frozenset({
    "button",
    "link",
    "textbox",
    "checkbox",
    "radio",
    "combobox",
    "listbox",
    "menuitem",
    "menuitemcheckbox",
    "menuitemradio",
    "option",
    "tab",
    "switch",
    "slider",
    "spinbutton",
    "searchbox",
    "treeitem",
})

# Mapping from common query keywords to accessibility roles
ROLE_KEYWORDS: dict[str, set[str]] = {
    "button": {"button"},
    "btn": {"button"},
    "link": {"link"},
    "anchor": {"link"},
    "input": {"textbox", "searchbox", "spinbutton"},
    "field": {"textbox", "searchbox", "spinbutton", "combobox"},
    "text": {"textbox", "searchbox"},
    "textbox": {"textbox"},
    "search": {"searchbox", "textbox"},
    "checkbox": {"checkbox"},
    "check": {"checkbox"},
    "radio": {"radio"},
    "select": {"combobox", "listbox"},
    "dropdown": {"combobox", "listbox"},
    "combo": {"combobox"},
    "menu": {"menuitem", "menuitemcheckbox", "menuitemradio"},
    "tab": {"tab"},
    "slider": {"slider"},
    "switch": {"switch"},
    "toggle": {"switch", "checkbox"},
    "heading": {"heading"},
    "header": {"heading"},
    "image": {"img"},
    "img": {"img"},
    "navigation": {"navigation"},
    "nav": {"navigation"},
}


# ---------------------------------------------------------------------------
# Tree formatting helper
# ---------------------------------------------------------------------------

def _format_node(
    node: AccessibilityNode,
    lines: list[str],
    max_chars: int,
    _char_count: list[int] | None = None,
) -> None:
    if _char_count is None:
        _char_count = [0]
    if _char_count[0] >= max_chars:
        if not lines or lines[-1] != "  ... (truncated)":
            lines.append("  ... (truncated)")
        return

    indent = "  " * node.depth
    parts: list[str] = [f"{indent}{node.role}"]

    if node.name:
        parts.append(f'"{node.name}"')
    if node.value is not None:
        parts.append(f'value="{node.value}"')
    if node.checked is True:
        parts.append("[checked]")
    if node.selected is True:
        parts.append("[selected]")
    if node.expanded is not None:
        parts.append(f'[{"expanded" if node.expanded else "collapsed"}]')
    if node.focused:
        parts.append("[focused]")
    if node.disabled:
        parts.append("[disabled]")
    if node.required:
        parts.append("[required]")
    if node.level is not None:
        parts.append(f"level={node.level}")
    if node.ref:
        parts.append(f"[{node.ref}]")

    line = " ".join(parts)
    lines.append(line)
    _char_count[0] += len(line) + 1

    for child in node.children:
        _format_node(child, lines, max_chars, _char_count)
