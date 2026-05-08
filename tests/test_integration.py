"""Integration test: full pipeline with a real headless browser.

Tests: navigate → read_page → find → fill → click → verify
"""

import pytest
from huntersbrowser_auto import HuntersBrowser


LOGIN_PAGE_HTML = """
<!DOCTYPE html>
<html>
<head><title>Test Login</title></head>
<body>
  <h1>Welcome to Test App</h1>
  <form id="loginForm">
    <label for="username">Username</label>
    <input type="text" id="username" name="username" placeholder="Enter username">
    <label for="password">Password</label>
    <input type="password" id="password" name="password" placeholder="Enter password">
    <button type="submit" id="loginBtn">Sign In</button>
  </form>
  <a href="/forgot">Forgot Password?</a>
  <div id="result" style="display:none"></div>
  <script>
    document.getElementById('loginForm').addEventListener('submit', function(e) {
      e.preventDefault();
      var user = document.getElementById('username').value;
      var pass = document.getElementById('password').value;
      var result = document.getElementById('result');
      if (user === 'admin' && pass === 'secret123') {
        result.textContent = 'Login successful!';
        result.style.display = 'block';
        document.title = 'Dashboard';
      } else {
        result.textContent = 'Invalid credentials';
        result.style.display = 'block';
      }
    });
  </script>
</body>
</html>
"""

FORM_PAGE_HTML = """
<!DOCTYPE html>
<html>
<head><title>Survey Form</title></head>
<body>
  <h1>Customer Survey</h1>
  <form id="surveyForm">
    <label for="name">Full Name</label>
    <input type="text" id="name" name="name">

    <label for="email">Email Address</label>
    <input type="email" id="email" name="email">

    <label for="rating">Rating</label>
    <select id="rating" name="rating">
      <option value="1">Poor</option>
      <option value="2">Fair</option>
      <option value="3">Good</option>
      <option value="4">Excellent</option>
    </select>

    <label for="newsletter">
      <input type="checkbox" id="newsletter" name="newsletter"> Subscribe to newsletter
    </label>

    <button type="submit">Submit Survey</button>
  </form>
</body>
</html>
"""


@pytest.fixture
async def browser():
    b = HuntersBrowser(mode="headless")
    await b.start()
    yield b
    await b.stop()


@pytest.fixture
async def session(browser):
    sid = await browser.create_session()
    yield sid
    await browser.close_session(sid)


class TestReadPage:
    async def test_snapshot_returns_nodes(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)

        assert snap.url.startswith("about:") or "blank" in snap.url or snap.total_count > 0
        assert snap.total_count > 0
        assert snap.interactive_count > 0
        assert snap.tree is not None

    async def test_format_tree_readable(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)
        tree_text = snap.format_tree()

        assert "ref_" in tree_text
        assert len(tree_text) > 50

    async def test_interactive_filter(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        all_snap = await browser.read_page(session, filter="all")
        int_snap = await browser.read_page(session, filter="interactive")

        # Interactive should have fewer total nodes
        assert int_snap.total_count <= all_snap.total_count


class TestFind:
    async def test_find_username_field(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)
        results = browser.find("username", snap)

        assert len(results) > 0
        # Should find the username textbox
        textbox_results = [r for r in results if r.role == "textbox"]
        assert len(textbox_results) > 0

    async def test_find_sign_in_button(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)
        results = browser.find("Sign In button", snap)

        assert len(results) > 0
        assert results[0].role == "button"
        assert "Sign In" in results[0].name


class TestInteraction:
    async def test_fill_input(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)
        # Find username field
        results = browser.find("username", snap)
        textbox = [r for r in results if r.role == "textbox"][0]

        result = await browser.fill(session, textbox.ref, "admin")
        assert result.success

        # Verify the value was set
        value = await browser.execute_js(
            session, "document.getElementById('username').value"
        )
        assert value == "admin"

    async def test_click_button(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        snap = await browser.read_page(session)

        # Fill username and password
        user_results = browser.find("username", snap)
        pass_results = browser.find("password", snap)
        user_ref = [r for r in user_results if r.role == "textbox"][0].ref
        pass_ref = [r for r in pass_results if r.role == "textbox"][0].ref

        await browser.fill(session, user_ref, "admin")
        await browser.fill(session, pass_ref, "secret123")

        # Find and click submit
        btn_results = browser.find("Sign In", snap)
        btn_ref = [r for r in btn_results if r.role == "button"][0].ref
        result = await browser.click(session, btn_ref)

        assert result.success

        # Verify login succeeded (title changes to "Dashboard")
        title = await browser.execute_js(session, "document.title")
        assert title == "Dashboard"

    async def test_select_dropdown(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(FORM_PAGE_HTML)

        snap = await browser.read_page(session)
        rating_results = browser.find("rating", snap)
        combobox = [r for r in rating_results if r.role == "combobox"]

        if combobox:
            result = await browser.select(session, combobox[0].ref, "Excellent")
            assert result.success

            value = await browser.execute_js(
                session, "document.getElementById('rating').value"
            )
            assert value == "4"


class TestFullLoginFlow:
    """End-to-end: navigate → read → find → fill → click → verify."""

    async def test_complete_login(self, browser, session):
        page = browser._backend._get_page(session)
        await page.set_content(LOGIN_PAGE_HTML)

        # 1. Read the page
        snap = await browser.read_page(session, filter="interactive")
        assert snap.interactive_count > 0

        # 2. Find fields
        user_results = browser.find("username input", snap, interactive_only=True)
        pass_results = browser.find("password input", snap, interactive_only=True)
        btn_results = browser.find("sign in button", snap, interactive_only=True)

        assert len(user_results) > 0
        assert len(pass_results) > 0
        assert len(btn_results) > 0

        # 3. Fill and submit
        await browser.fill(session, user_results[0].ref, "admin")
        await browser.fill(session, pass_results[0].ref, "secret123")
        await browser.click(session, btn_results[0].ref)

        # 4. Verify
        title = await browser.execute_js(session, "document.title")
        assert title == "Dashboard"

        result_text = await browser.execute_js(
            session, "document.getElementById('result').textContent"
        )
        assert "successful" in result_text.lower()
