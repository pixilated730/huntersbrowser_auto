"""Tests for the ElementFinder — natural language element search."""

import pytest

from huntersbrowser_auto.core.types import AccessibilityNode, PageSnapshot
from huntersbrowser_auto.core.element_finder import ElementFinder


def _make_snapshot(nodes: list[AccessibilityNode]) -> PageSnapshot:
    """Helper to create a PageSnapshot with a flat node list."""
    return PageSnapshot(
        url="https://example.com",
        title="Test Page",
        nodes=nodes,
        interactive_count=sum(1 for n in nodes if n.is_interactive),
        total_count=len(nodes),
    )


def _node(ref: str, role: str, name: str, **kwargs) -> AccessibilityNode:
    return AccessibilityNode(ref=ref, role=role, name=name, **kwargs)


class TestElementFinder:
    def setup_method(self):
        self.finder = ElementFinder()

    def test_find_button_by_name(self):
        snap = _make_snapshot([
            _node("ref_1", "heading", "Welcome"),
            _node("ref_2", "textbox", "Username"),
            _node("ref_3", "textbox", "Password"),
            _node("ref_4", "button", "Sign In"),
            _node("ref_5", "link", "Forgot Password?"),
        ])
        results = self.finder.find("Sign In button", snap)
        assert len(results) > 0
        assert results[0].ref == "ref_4"
        assert results[0].role == "button"

    def test_find_login_button(self):
        snap = _make_snapshot([
            _node("ref_1", "textbox", "Email"),
            _node("ref_2", "textbox", "Password"),
            _node("ref_3", "button", "Log In"),
            _node("ref_4", "link", "Register"),
        ])
        results = self.finder.find("login button", snap)
        assert len(results) > 0
        # "Log In" button should score highest
        assert results[0].ref == "ref_3"

    def test_find_email_input(self):
        snap = _make_snapshot([
            _node("ref_1", "textbox", "Email Address"),
            _node("ref_2", "textbox", "Password"),
            _node("ref_3", "button", "Submit"),
        ])
        results = self.finder.find("email input", snap)
        assert len(results) > 0
        assert results[0].ref == "ref_1"

    def test_find_password_field(self):
        snap = _make_snapshot([
            _node("ref_1", "textbox", "Username"),
            _node("ref_2", "textbox", "Password"),
            _node("ref_3", "button", "Login"),
        ])
        results = self.finder.find("password", snap)
        assert len(results) > 0
        assert results[0].ref == "ref_2"

    def test_find_navigation_link(self):
        snap = _make_snapshot([
            _node("ref_1", "link", "Home"),
            _node("ref_2", "link", "About"),
            _node("ref_3", "link", "Contact"),
            _node("ref_4", "button", "Submit"),
        ])
        results = self.finder.find("About link", snap)
        assert len(results) > 0
        assert results[0].ref == "ref_2"

    def test_interactive_only_filter(self):
        snap = _make_snapshot([
            _node("ref_1", "heading", "Title"),
            _node("ref_2", "paragraph", "Some text"),
            _node("ref_3", "button", "Click Me"),
            _node("ref_4", "textbox", "Enter value"),
        ])
        results = self.finder.find("Click", snap, interactive_only=True)
        # Should not include heading or paragraph
        refs = [r.ref for r in results]
        assert "ref_1" not in refs
        assert "ref_2" not in refs

    def test_empty_query_returns_nothing(self):
        snap = _make_snapshot([
            _node("ref_1", "button", "Submit"),
        ])
        results = self.finder.find("", snap)
        # With empty query, scores will be low
        assert len(results) == 0 or results[0].confidence < 0.5

    def test_no_match(self):
        snap = _make_snapshot([
            _node("ref_1", "button", "Submit"),
            _node("ref_2", "textbox", "Name"),
        ])
        results = self.finder.find("xyznonexistent", snap)
        # Should return no results above confidence threshold
        assert all(r.confidence < 0.5 for r in results)

    def test_checkbox_toggle(self):
        snap = _make_snapshot([
            _node("ref_1", "checkbox", "Remember me"),
            _node("ref_2", "checkbox", "Accept terms"),
            _node("ref_3", "button", "Submit"),
        ])
        results = self.finder.find("accept terms checkbox", snap)
        assert len(results) > 0
        assert results[0].ref == "ref_2"

    def test_role_only_query(self):
        """Query with just a role keyword like 'button'."""
        snap = _make_snapshot([
            _node("ref_1", "heading", "Page Title"),
            _node("ref_2", "button", "Save"),
            _node("ref_3", "button", "Cancel"),
            _node("ref_4", "textbox", "Input"),
        ])
        results = self.finder.find("button", snap)
        assert len(results) >= 2
        # Both buttons should appear
        refs = {r.ref for r in results[:3]}
        assert "ref_2" in refs
        assert "ref_3" in refs


class TestPageSnapshotFormatTree:
    def test_format_basic(self):
        tree = AccessibilityNode(
            ref="ref_1",
            role="WebArea",
            name="Test Page",
            depth=0,
            children=[
                AccessibilityNode(ref="ref_2", role="heading", name="Welcome", depth=1, level=1),
                AccessibilityNode(ref="ref_3", role="textbox", name="Username", depth=1),
                AccessibilityNode(ref="ref_4", role="button", name="Submit", depth=1),
            ],
        )
        snap = PageSnapshot(
            url="https://example.com",
            title="Test Page",
            tree=tree,
            nodes=[],
            total_count=4,
            interactive_count=2,
        )
        output = snap.format_tree()
        assert "WebArea" in output
        assert "[ref_1]" in output
        assert 'heading "Welcome"' in output
        assert "[ref_2]" in output
        assert 'textbox "Username"' in output
        assert 'button "Submit"' in output
