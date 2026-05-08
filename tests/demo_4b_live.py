"""4B-model ↔ HuntersBrowser harness — the direct playground.

Hooks the Hunters-Research-4B model running on the llama-server tunnel
directly to this library, no Python backend, no Rust, no registry layer.
The model emits `<function=browser_auto>...</function>` XML on each turn,
we parse it, call the matching HuntersBrowser method, feed the result
back as a `tool_result:` user message, and loop.

Why this file exists:
- Tonight's Python-backend run died before the model ever drove the
  browser (Playwright subprocess NotImplementedError on Windows Py3.13
  because main.py didn't set WindowsProactorEventLoopPolicy).
- Tonight's Rust runs died on headless_chrome WebSocket timeout (a
  different backend with its own Windows issue).
- We know the model emits valid XML (see `_smoke_local_llm.py` in the
  Python backend). We know this library's Playwright backend works
  (9/9 pytest + full demo_complex_form pass).
- Connect the two, measure the model's real-world behavior.

Usage (env-driven):
    TARGET_URL=https://vulnbank.org  MAX_ITER=15  py -3 tests/demo_4b_live.py
    TARGET_URL=https://jotform.com/form-templates  py -3 tests/demo_4b_live.py

Assumes the llama-server tunnel is reachable at
`http://127.0.0.1:19091/v1/chat/completions` (override with LLAMA_URL).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

from huntersbrowser_auto import HuntersBrowser


LLAMA_URL = os.environ.get(
    "LLAMA_URL",
    "http://127.0.0.1:19091/v1/chat/completions",
)
MODEL = os.environ.get("LLAMA_MODEL", "Hunters-Research-4B")
TARGET = os.environ.get("TARGET_URL", "https://vulnbank.org")
MAX_ITERATIONS = int(os.environ.get("MAX_ITER", "15"))
LOG_BASE = Path(__file__).parent / "_4b_runs"


SYSTEM_PROMPT = """You are a pentesting agent driving a real browser. Emit EXACTLY ONE tool call per response using this XML (no prose around it, no attributes inside tags):

<function=TOOL_NAME><parameter=ARG>VALUE</parameter></function>

Available tools (one per line — pick the one that matches what you want to do):

  <function=browser_navigate><parameter=url>https://example.com/</parameter></function>
  <function=browser_read_page></function>
  <function=browser_find><parameter=query>login button</parameter></function>
  <function=browser_click><parameter=ref>ref_12</parameter></function>
  <function=browser_fill><parameter=ref>ref_8</parameter><parameter=value>admin</parameter></function>
  <function=browser_select><parameter=ref>ref_42</parameter><parameter=option>Option Label</parameter></function>
  <function=browser_check><parameter=ref>ref_15</parameter></function>
  <function=browser_execute_js><parameter=expression>document.title</parameter></function>
  <function=browser_screenshot></function>
  <function=browser_scroll><parameter=direction>down</parameter></function>
  <function=browser_go_back></function>
  <function=done><parameter=summary>...</parameter></function>

Canonical workflow:
  1. browser_navigate to the target
  2. browser_read_page to see the attack surface (a11y tree with ref_NN ids)
  3. browser_find OR pick a ref directly from the tree
  4. browser_click / browser_fill / browser_select to interact
  5. browser_read_page again to verify the result
  6. When you have enough evidence OR completed the task → browser's `done` tool with a summary

Rules:
- Refs are valid ONLY until the next browser_read_page call. Re-read after any click that causes navigation.
- Do NOT repeat the same tool with the same args twice in a row.
- After each tool call you'll see "you are currently at: <url>". If you clicked a link and the URL did NOT change, the link was anchor/SPA-routed — call browser_navigate with the full expected URL of the intended page instead.
- Every step auto-captures a screenshot at _4b_runs/<target>/step_NN.png. You do NOT need to ask for a screenshot unless you want a full-page capture as explicit evidence.
- XML format is strict: NO attributes inside tags (e.g. `<parameter=filter>interactive</parameter>`, NOT `<parameter=filter value="interactive">`). NO prose around the function block.
"""


# --- LLM call ------------------------------------------------------------

async def call_llm(messages: list[dict]) -> str:
    """Synchronous HTTP call wrapped as async. Returns the assistant's text."""
    req = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 400,
    }

    def do_request() -> str:
        data = json.dumps(req).encode()
        r = urllib.request.Request(
            LLAMA_URL,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer dummy-llama-ignores-this",
            },
        )
        with urllib.request.urlopen(r, timeout=180) as resp:  # noqa: S310
            payload = json.loads(resp.read())
        return payload["choices"][0]["message"]["content"]

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, do_request)


# --- XML parser -------------------------------------------------------------
#
# The 4B model reliably emits one tool-call block per turn in the shape:
#
#     <function=TOOL_NAME><parameter=ARG>VALUE</parameter>...</function>
#
# where TOOL_NAME is a single-word action (browser_navigate, browser_click, …)
# — one function per action, no meta-dispatch. `_smoke_local_llm.py` already
# verified this is the pattern the model produces cleanly. We parse it
# lenient-ly (accept whitespace / inline attributes we ignore) so small
# deviations don't crash the run.

# Loose regex: accept `<parameter=KEY ...anything-not->...>VALUE</parameter>`
# The `[^>]*` after KEY swallows any stray attribute-like text the model
# might pack onto the tag (observed: `<parameter=filter value="interactive">`).
FN_CALL_RE = re.compile(
    r"<function=(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?:[^>]*)>(?P<body>.*?)</function>",
    re.DOTALL,
)
PARAM_RE = re.compile(
    r"<parameter=(?P<key>[A-Za-z_][A-Za-z0-9_]*)(?P<attrs>[^>]*)>(?P<val>.*?)</parameter>",
    re.DOTALL,
)
# If the model DOES stuff a value into an attribute (`filter="x"`), we
# pluck it here. `name="value"` or `name='value'`.
ATTR_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\"([^\"]*)\"")


# Map function-name → HuntersBrowser method id. Any tool not in this map
# is rejected. All tool names are `browser_*` except the terminator `done`.
TOOL_ROUTES = {
    "browser_navigate",
    "browser_read_page",
    "browser_find",
    "browser_click",
    "browser_fill",
    "browser_select",
    "browser_check",
    "browser_execute_js",
    "browser_screenshot",
    "browser_scroll",
    "browser_go_back",
    "browser_hover",
    "done",
}


def parse_tool_call(text: str) -> tuple[str | None, dict[str, str]]:
    """Extract the first <function=X>...</function> block from model text.
    Returns (name, args_dict) or (None, {}) if none matched.

    Args dict contains every `<parameter=K>V</parameter>` plus any inline
    `K="V"` attribute the model stuffed onto a parameter tag.
    """
    m = FN_CALL_RE.search(text)
    if not m:
        return None, {}
    name = m.group("name")
    args: dict[str, str] = {}
    for p in PARAM_RE.finditer(m.group("body")):
        args[p.group("key")] = p.group("val").strip()
        # Also harvest `attr="value"` pairs stuffed inside the parameter tag.
        for ak, av in ATTR_RE.findall(p.group("attrs") or ""):
            args.setdefault(ak, av)
    return name, args


# --- Dispatch ---------------------------------------------------------------

def _format_tree_excerpt(snap, link_hrefs: dict[str, str] | None = None, cap: int = 50) -> str:
    """Compact a11y tree rendering. Model context is precious — we ship
    at most `cap` interactive or structurally-interesting nodes.

    Small-model helpers, all additive so Grok-class models keep working:
    - If `link_hrefs` is passed, each `link` node gets `→ /path` appended
      so the model can see where to navigate directly when a click fails
      to change the URL (common on SPA/anchor-routed sites).
    - Dialog/modal nodes are flagged with `⚠` so the model notices it
      needs to dismiss a blocking overlay before clicking through.
    """
    link_hrefs = link_hrefs or {}
    lines = []
    count = 0
    modal_flagged = False

    # First pass: detect the presence of a dialog/modal in the tree.
    has_modal = any(
        n.role in {"dialog", "alertdialog"}
        or (
            n.role == "heading"
            and n.name
            and any(kw in n.name.lower() for kw in ("heads up", "consent", "cookie"))
        )
        for n in snap.nodes
    )

    for n in snap.nodes:
        interesting = getattr(n, "is_interactive", False) or n.role in {
            "heading",
            "link",
            "button",
            "textbox",
            "combobox",
            "checkbox",
            "radio",
            "form",
            "dialog",
            "alertdialog",
        }
        if not interesting:
            continue
        value_part = f' value="{n.value}"' if n.value else ""
        state_parts = []
        if n.checked is True:
            state_parts.append("checked")
        if n.selected is True:
            state_parts.append("selected")
        if n.disabled is True:
            state_parts.append("disabled")
        state = f" [{' '.join(state_parts)}]" if state_parts else ""
        # Scaffolding: annotate link hrefs and flag modal triggers.
        extra = ""
        if n.role == "link":
            href = link_hrefs.get(n.ref)
            if href:
                extra = f"  → {href}"
        if has_modal and not modal_flagged and n.role == "heading":
            # Flag the first heading as a modal/dialog indicator ONCE so
            # the model notices without us spamming the tree.
            extra += "  ⚠ modal/consent dialog present — dismiss before clicking through"
            modal_flagged = True
        lines.append(f'  [{n.ref}] {n.role} "{n.name}"{value_part}{state}{extra}')
        count += 1
        if count >= cap:
            lines.append(f"  ... ({snap.total_count - count} more nodes elided)")
            break
    header = (
        f"url={snap.url}  title={snap.title!r}  "
        f"interactive={snap.interactive_count}  total={snap.total_count}"
    )
    return header + "\n" + "\n".join(lines)


async def collect_dom_inputs(browser: HuntersBrowser, sid: str) -> list[dict]:
    """Enumerate real form inputs from the DOM via JS.

    The library's a11y tree is built from Chrome's CDP Accessibility.
    getFullAXTree — usually comprehensive, but on some SPAs (observed on
    Jotform's /login/ page: 142 nodes, 0 textboxes, though the page
    visibly renders email+password fields) it simply misses the inputs.
    This scavenger catches them for the model so it can fill forms even
    when the tree walker doesn't expose them.

    Each returned dict:
        {selector: "input[name=email]",
         tag:      "input",
         role:     "textbox"|"password"|"select"|"submit",
         name:     "Email address or username",
         placeholder: "Enter your email",
         visible:  bool}
    """
    js = r"""
    (() => {
      const out = [];
      const sels = ['input:not([type=hidden])', 'textarea', 'select',
                    'button[type=submit]', 'button[name]'];
      const els = document.querySelectorAll(sels.join(','));
      for (const el of els) {
        const r = el.getBoundingClientRect();
        const visible = r.width > 2 && r.height > 2 &&
                        window.getComputedStyle(el).visibility !== 'hidden' &&
                        window.getComputedStyle(el).display !== 'none';
        if (!visible) continue;

        // Build a stable CSS selector for this element. Prefer id, then
        // name, then data-testid, else nth-of-type fallback.
        let selector;
        if (el.id) selector = '#' + CSS.escape(el.id);
        else if (el.name) selector = el.tagName.toLowerCase() + '[name="' + el.name + '"]';
        else if (el.dataset && el.dataset.testid)
          selector = '[data-testid="' + el.dataset.testid + '"]';
        else {
          const parent = el.parentElement;
          if (parent) {
            const idx = [...parent.children].indexOf(el) + 1;
            selector = el.tagName.toLowerCase() + ':nth-child(' + idx + ')';
            // Prepend parent tag for a bit of scope; shallow path is fine.
            selector = parent.tagName.toLowerCase() + ' > ' + selector;
          } else {
            selector = el.tagName.toLowerCase();
          }
        }

        // Compute a human-friendly name: aria-label > label[for] > placeholder > value > text.
        let name = el.getAttribute('aria-label') || '';
        if (!name && el.id) {
          const lbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
          if (lbl) name = lbl.textContent.trim();
        }
        if (!name) name = el.placeholder || el.value || (el.textContent || '').trim();

        let role = 'textbox';
        if (el.tagName === 'TEXTAREA') role = 'textbox';
        else if (el.tagName === 'SELECT') role = 'combobox';
        else if (el.tagName === 'BUTTON') role = 'button';
        else {
          const t = (el.type || 'text').toLowerCase();
          if (t === 'password') role = 'password';
          else if (t === 'checkbox') role = 'checkbox';
          else if (t === 'radio') role = 'radio';
          else if (t === 'submit' || t === 'button') role = 'button';
          else role = 'textbox';
        }

        out.push({
          selector,
          tag: el.tagName.toLowerCase(),
          role,
          name: name.slice(0, 120),
          placeholder: el.placeholder || '',
        });
        if (out.length >= 30) break;
      }
      return JSON.stringify(out);
    })()
    """
    try:
        raw = await browser.execute_js(sid, js)
    except Exception:
        return []
    try:
        return json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        return []


async def collect_link_hrefs(browser: HuntersBrowser, sid: str) -> dict[str, str]:
    """Pull `{link_name_lower: href}` via a single JS call.

    We can't easily map href → ref directly (the Playwright ref mapping
    is internal), so we key by the link's visible text and let the tree
    renderer match by name. Handles the common case where the a11y tree
    gives us `link "Login"` and we need to know it goes to `/login`.

    Returns a dict indexed by a name-derived key. Empty on failure — the
    renderer silently degrades to the unannotated view.
    """
    try:
        raw = await browser.execute_js(
            sid,
            """
            JSON.stringify(
              [...document.querySelectorAll('a[href]')].map(a => ({
                text: (a.innerText || a.textContent || '').trim(),
                href: a.href
              }))
            )
            """,
        )
    except Exception:
        return {}
    try:
        items = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        return {}
    # We return { ref_id: href } but we DON'T know ref_ids here. Instead
    # we build a lookup keyed by normalized name, and the renderer will
    # consult it. Matching-by-ref is done in a second pass below.
    by_name: dict[str, str] = {}
    for entry in items:
        name = (entry.get("text") or "").strip().lower()
        href = entry.get("href") or ""
        if not name or not href:
            continue
        # If multiple links share the same visible text, keep the first
        # (usually the canonical one in the main nav).
        by_name.setdefault(name, href)
    return by_name


def _hrefs_by_ref(snap, hrefs_by_name: dict[str, str]) -> dict[str, str]:
    """Project `{name: href}` onto the snap's link nodes to get `{ref: href}`."""
    out: dict[str, str] = {}
    for n in snap.nodes:
        if n.role != "link":
            continue
        key = (n.name or "").strip().lower()
        if not key:
            continue
        href = hrefs_by_name.get(key)
        if href:
            out[n.ref] = href
    return out


async def current_url(browser: HuntersBrowser, sid: str) -> str:
    """Read the page's current URL via JS. Used as a breadcrumb in every
    tool_result so the model always knows where it actually is — a
    click that didn't navigate is otherwise invisible in the a11y tree."""
    try:
        url = await browser.execute_js(sid, "window.location.href")
        return str(url) if url is not None else "?"
    except Exception:
        return "?"


async def auto_snapshot(browser: HuntersBrowser, sid: str, step: int, log_dir: Path) -> str | None:
    """Take a viewport screenshot after every step. Cheap (PNG ~50–200KB),
    always-on so we have a ground-truth visual trace even when the model
    never asks for one. Returns the on-disk path (for the harness log)."""
    try:
        png = await browser.screenshot(sid, full_page=False)
    except Exception as exc:
        print(f"[auto_snapshot] failed: {exc}")
        return None
    path = log_dir / f"step_{step:02d}.png"
    path.write_bytes(png)
    return str(path)


async def dispatch(
    browser: HuntersBrowser,
    sid: str,
    tool: str,
    args: dict,
    log_dir: Path,
) -> dict:
    """Map one tool call (browser_navigate / browser_click / etc.) to the
    right HuntersBrowser method. Returns a compact dict fed back to the
    model as `tool_result:`."""
    try:
        if tool == "browser_navigate":
            url = args.get("url", "").strip()
            if not url:
                return {"success": False, "error": "browser_navigate: url missing"}
            state = await browser.navigate(sid, url)
            # Post-nav settle: the library's .navigate uses
            # wait_until="domcontentloaded", which fires BEFORE React
            # hydration. On SPA sites (jotform, vercel, next.js apps,
            # etc.) form inputs and submit buttons mount AFTER DCL — if
            # we snapshot the a11y tree immediately we miss them.
            # Waiting for the first real input or 1200ms whichever comes
            # first gives hydration time without blocking on static pages.
            await browser.execute_js(
                sid,
                """
                new Promise(resolve => {
                  const deadline = Date.now() + 1200;
                  const tick = () => {
                    const hasInteractive = document.querySelector(
                      'input:not([type=hidden]), textarea, select, button[type=submit]'
                    );
                    if (hasInteractive || Date.now() >= deadline) resolve(true);
                    else setTimeout(tick, 80);
                  };
                  tick();
                })
                """,
            )
            return {"success": True, "url": state.url, "title": state.title}

        if tool == "browser_read_page":
            filt = args.get("filter", "all") or "all"
            snap = await browser.read_page(sid, filter=filt)
            href_map = await collect_link_hrefs(browser, sid)
            link_hrefs = _hrefs_by_ref(snap, href_map)
            tree = _format_tree_excerpt(snap, link_hrefs)

            # Fallback: if the a11y tree missed form inputs (observed on
            # Jotform's /login/: 25 interactive, 0 textboxes, even though
            # email+password fields are visibly rendered), enumerate the
            # real DOM via JS and append selector-addressable entries
            # that the model can interact with via `css:<selector>` refs.
            has_textbox = any(
                n.role in ("textbox", "combobox") for n in snap.nodes
            )
            if not has_textbox:
                dom_inputs = await collect_dom_inputs(browser, sid)
                if dom_inputs:
                    tree += (
                        "\n  -- DOM-enumerated inputs (a11y tree missed these; "
                        "use ref='css:<selector>' for click/fill): --\n"
                    )
                    for inp in dom_inputs:
                        name = inp.get("name") or inp.get("placeholder") or ""
                        tree += (
                            f'  [css:{inp["selector"]}] '
                            f'{inp["role"]} "{name}"\n'
                        )
            return {"success": True, "tree": tree}

        if tool == "browser_find":
            query = args.get("query", "").strip()
            if not query:
                return {"success": False, "error": "browser_find: query missing"}
            snap = await browser.read_page(sid, filter="interactive")
            results = browser.find(query, snap, interactive_only=True)
            return {
                "success": True,
                "results": [
                    {
                        "ref": r.ref,
                        "role": r.role,
                        "name": r.name,
                        "confidence": round(r.confidence, 2),
                    }
                    for r in results[:5]
                ],
            }

        if tool == "browser_click":
            ref = args.get("ref", "").strip()
            if not ref:
                return {"success": False, "error": "browser_click: ref missing"}
            # css: prefix = selector-based click fallback for DOM-enumerated
            # inputs the a11y tree missed. Uses execute_js because we
            # don't have a library locator for these refs.
            if ref.startswith("css:"):
                selector = ref[len("css:"):]
                out = await browser.execute_js(
                    sid,
                    f"(() => {{ const el = document.querySelector({json.dumps(selector)}); "
                    f"if (!el) return 'not-found'; el.click(); return 'clicked'; }})()",
                )
                return {"success": out == "clicked", "via": "css-selector", "out": str(out)}
            await browser.click(sid, ref)
            return {"success": True}

        if tool == "browser_fill":
            ref = args.get("ref", "").strip()
            value = args.get("value", "")
            if not ref:
                return {"success": False, "error": "browser_fill: ref missing"}
            if ref.startswith("css:"):
                selector = ref[len("css:"):]
                out = await browser.execute_js(
                    sid,
                    f"""(() => {{
                      const el = document.querySelector({json.dumps(selector)});
                      if (!el) return 'not-found';
                      el.focus();
                      const setter = Object.getOwnPropertyDescriptor(
                        el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
                                                   : HTMLInputElement.prototype,
                        'value'
                      ).set;
                      setter.call(el, {json.dumps(value)});
                      el.dispatchEvent(new Event('input', {{bubbles: true}}));
                      el.dispatchEvent(new Event('change', {{bubbles: true}}));
                      return 'filled';
                    }})()""",
                )
                return {"success": out == "filled", "via": "css-selector", "out": str(out)}
            await browser.fill(sid, ref, value)
            return {"success": True}

        if tool == "browser_select":
            ref = args.get("ref", "").strip()
            option = args.get("option", "").strip()
            if not ref or not option:
                return {"success": False, "error": "browser_select: ref or option missing"}
            await browser.select(sid, ref, option)
            return {"success": True}

        if tool == "browser_check":
            ref = args.get("ref", "").strip()
            if not ref:
                return {"success": False, "error": "browser_check: ref missing"}
            await browser.check(sid, ref)
            return {"success": True}

        if tool == "browser_execute_js":
            expr = args.get("expression") or args.get("code") or args.get("js_code")
            if not expr:
                return {"success": False, "error": "browser_execute_js: expression missing"}
            val = await browser.execute_js(sid, expr)
            return {"success": True, "result": str(val)[:800]}

        if tool == "browser_screenshot":
            full = args.get("full_page") == "true"
            png = await browser.screenshot(sid, full_page=full)
            idx = len(list(log_dir.glob("explicit_*.png"))) + 1
            path = log_dir / f"explicit_{idx:02d}.png"
            path.write_bytes(png)
            return {"success": True, "path": str(path), "size": len(png)}

        if tool == "browser_scroll":
            await browser.scroll(sid, direction=args.get("direction", "down"))
            return {"success": True}

        if tool == "browser_go_back":
            state = await browser.go_back(sid)
            return {"success": True, "url": state.url, "title": state.title}

        if tool == "browser_hover":
            ref = args.get("ref", "").strip()
            if not ref:
                return {"success": False, "error": "browser_hover: ref missing"}
            await browser.hover(sid, ref)
            return {"success": True}

        return {"success": False, "error": f"unknown tool {tool!r}"}

    except Exception as exc:
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"[:400]}


# --- Loop -------------------------------------------------------------------

async def main() -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    safe_name = TARGET.replace("://", "_").replace("/", "_").replace(":", "_")
    log_dir = LOG_BASE / safe_name
    log_dir.mkdir(parents=True, exist_ok=True)

    browser = HuntersBrowser(mode="headless", headless=True, viewport=(1920, 1080))
    await browser.start()
    sid = await browser.create_session()
    print(f"[setup] browser ready | target={TARGET} | log_dir={log_dir}")
    print(f"[setup] llama={LLAMA_URL} model={MODEL} max_iter={MAX_ITERATIONS}")

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Target: {TARGET}\n\n"
                f"Do a pentest-oriented browser recon on this site. "
                f"Start with `navigate`, then `read_page` with filter=interactive "
                f"to see the attack surface, then drive any forms (login, search, "
                f"signup) you find. When you have collected enough observations, "
                f"emit `<function=done><parameter=summary>...</parameter></function>`. "
                f"You have at most {MAX_ITERATIONS} tool calls."
            ),
        },
    ]

    trace: list[dict] = []
    exit_reason = "max_iterations_exceeded"
    last_url_before_click: str | None = None

    # Loop-trap state. Small models (observed on the 4B here) can fall
    # into read_page → find → read_page spirals on pages where they
    # don't have the credentials / context to proceed. After N=4
    # consecutive tool calls on the same URL with NO browser_fill or
    # browser_click actually occurring, we inject a stop-or-pivot hint
    # so the model is explicitly told to either wrap up or navigate
    # elsewhere. Prevents burning the whole iteration budget in place.
    same_url_streak = 0
    last_url_snapshot: str | None = None
    fill_or_submit_since_last_url: bool = False
    LOOP_TRAP_THRESHOLD = 4

    for step in range(1, MAX_ITERATIONS + 1):
        print(f"\n=== step {step}/{MAX_ITERATIONS} ===")
        try:
            reply = await call_llm(messages)
        except Exception as exc:
            print(f"[abort] LLM call failed: {exc}")
            exit_reason = f"llm_error: {exc}"
            break

        print(f"[model] {reply[:260]}{'…' if len(reply) > 260 else ''}")
        messages.append({"role": "assistant", "content": reply})

        name, args = parse_tool_call(reply)
        if name is None:
            print("[abort] no tool call parsed — stopping")
            exit_reason = "no_tool_call_parsed"
            break
        if name == "done":
            summary = args.get("summary", "(no summary)")
            print(f"[done] {summary[:600]}")
            trace.append({"step": step, "call": {"name": "done", **args}})
            exit_reason = "done"
            break
        if name not in TOOL_ROUTES:
            print(f"[abort] unknown tool {name!r}")
            exit_reason = f"unknown_tool: {name}"
            break

        # Capture pre-action URL so we can detect click-no-nav after a click.
        pre_url = await current_url(browser, sid) if name == "browser_click" else None

        result = await dispatch(browser, sid, name, args, log_dir)
        # Always capture a screenshot AFTER the action — ground-truth
        # visual trace even when the model never asks. The model sees the
        # path in the tool_result so it knows the shot exists.
        shot_path = await auto_snapshot(browser, sid, step, log_dir)
        # Breadcrumb the current URL into every tool_result so the model
        # can't get silently stuck on a click that didn't navigate.
        here = await current_url(browser, sid)
        result["_current_url"] = here
        if shot_path:
            result["_screenshot"] = shot_path

        # Small-model scaffolding: if a click didn't change the URL,
        # inject an explicit hint so the model doesn't loop on read_page
        # → click → read_page with no progress. A capable model reasons
        # this out on its own, but 4B-class reliably misses the signal.
        if name == "browser_click" and pre_url is not None and here == pre_url:
            result["_hint"] = (
                "URL did not change after click — the target is anchor/"
                "SPA-routed or blocked by an overlay. Next step: check the "
                "read_page tree for a modal dialog to dismiss, or call "
                "browser_navigate directly to the href printed next to the "
                "link (e.g. → /login)."
            )

        # Loop-trap guard. Count consecutive tool calls on the same URL
        # that don't progress the session. A `fill` or successful click
        # that navigated resets the streak.
        if name in ("browser_fill", "browser_select", "browser_check"):
            fill_or_submit_since_last_url = True
        if here == last_url_snapshot:
            same_url_streak += 1
        else:
            same_url_streak = 1
            fill_or_submit_since_last_url = False
            last_url_snapshot = here

        if (
            same_url_streak >= LOOP_TRAP_THRESHOLD
            and not fill_or_submit_since_last_url
        ):
            result["_loop_trap"] = (
                f"You have called {same_url_streak} tools on {here} without "
                f"progressing (no fill, no successful navigation). If this "
                f"page requires credentials or information you do not have "
                f"(login form you can't authenticate to, gated content), "
                f"emit <function=done> with a summary of what you observed "
                f"so far. Otherwise browser_navigate to a different path "
                f"on the same site, or browser_go_back to the prior page."
            )

        brief = json.dumps(result)
        if len(brief) > 260:
            brief = brief[:260] + "…"
        print(f"[tool] {name} url={here[:60]} -> {brief}")

        trace.append({"step": step, "tool": name, "args": args, "result": result})
        # Feed result back. Keep it bounded so context doesn't balloon.
        messages.append(
            {
                "role": "user",
                "content": (
                    f"tool_result (you are currently at: {here}): "
                    f"{json.dumps(result)[:1800]}"
                ),
            }
        )

    # --- persist ------------------------------------------------------------
    (log_dir / "trace.json").write_text(
        json.dumps(
            {
                "target": TARGET,
                "model": MODEL,
                "max_iterations": MAX_ITERATIONS,
                "exit_reason": exit_reason,
                "steps": trace,
            },
            indent=2,
        )
    )
    (log_dir / "messages.json").write_text(json.dumps(messages, indent=2))
    print(f"\n[persist] {log_dir / 'trace.json'}")
    print(f"[persist] {log_dir / 'messages.json'}")
    print(f"[exit] {exit_reason} after {len(trace)} steps")

    await browser.stop()
    return 0 if exit_reason in {"done", "max_iterations_exceeded"} else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
