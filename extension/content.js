/**
 * HuntersBrowser Auto — Content Script
 *
 * Injected into every page. Builds the accessibility tree from the DOM,
 * assigns ref IDs, and maintains a refMap for interaction.
 *
 * Communicates with background.js via chrome.runtime messages.
 */

(() => {
  "use strict";

  // ref_id → HTMLElement
  const refMap = new Map();
  let refCounter = 0;

  // ── Implicit ARIA roles by HTML tag ────────────────────────────────
  const TAG_ROLES = {
    A: "link",
    BUTTON: "button",
    INPUT: "textbox",
    TEXTAREA: "textbox",
    SELECT: "combobox",
    OPTION: "option",
    IMG: "img",
    H1: "heading", H2: "heading", H3: "heading",
    H4: "heading", H5: "heading", H6: "heading",
    NAV: "navigation",
    MAIN: "main",
    HEADER: "banner",
    FOOTER: "contentinfo",
    ASIDE: "complementary",
    FORM: "form",
    TABLE: "table",
    TR: "row",
    TH: "columnheader",
    TD: "cell",
    UL: "list",
    OL: "list",
    LI: "listitem",
    DETAILS: "group",
    SUMMARY: "button",
    DIALOG: "dialog",
    PROGRESS: "progressbar",
    METER: "meter",
    LABEL: "label",
    FIELDSET: "group",
    LEGEND: "legend",
    SECTION: "region",
    ARTICLE: "article",
    FIGURE: "figure",
  };

  // Input type → role override
  const INPUT_ROLES = {
    checkbox: "checkbox",
    radio: "radio",
    range: "slider",
    number: "spinbutton",
    search: "searchbox",
    submit: "button",
    reset: "button",
    button: "button",
  };

  const INTERACTIVE_ROLES = new Set([
    "button", "link", "textbox", "checkbox", "radio", "combobox",
    "listbox", "menuitem", "menuitemcheckbox", "menuitemradio",
    "option", "tab", "switch", "slider", "spinbutton", "searchbox",
    "treeitem",
  ]);

  // ── Build accessibility tree ───────────────────────────────────────

  function getRole(el) {
    // Explicit ARIA role takes precedence
    const ariaRole = el.getAttribute("role");
    if (ariaRole) return ariaRole;

    const tag = el.tagName;

    // Input type specialization
    if (tag === "INPUT") {
      const inputType = (el.type || "text").toLowerCase();
      return INPUT_ROLES[inputType] || "textbox";
    }

    return TAG_ROLES[tag] || "generic";
  }

  function getAccessibleName(el) {
    // 1. aria-label
    const ariaLabel = el.getAttribute("aria-label");
    if (ariaLabel) return ariaLabel.trim();

    // 2. aria-labelledby
    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      const parts = labelledBy.split(/\s+/).map((id) => {
        const ref = document.getElementById(id);
        return ref ? ref.textContent.trim() : "";
      });
      const combined = parts.filter(Boolean).join(" ");
      if (combined) return combined;
    }

    // 3. label[for]
    if (el.id) {
      const label = document.querySelector(`label[for="${el.id}"]`);
      if (label) return label.textContent.trim();
    }

    // 4. Wrapping <label>
    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel !== el) {
      // Get label text excluding the input itself
      const clone = parentLabel.cloneNode(true);
      clone.querySelectorAll("input, select, textarea").forEach((c) => c.remove());
      const text = clone.textContent.trim();
      if (text) return text;
    }

    // 5. placeholder
    if (el.placeholder) return el.placeholder.trim();

    // 6. title
    if (el.title) return el.title.trim();

    // 7. alt (for images)
    if (el.alt) return el.alt.trim();

    // 8. value (for submit/button inputs)
    if (el.tagName === "INPUT" && (el.type === "submit" || el.type === "button")) {
      return (el.value || "").trim();
    }

    // 9. Inner text (for buttons, links, headings — but not inputs)
    if (!["INPUT", "SELECT", "TEXTAREA"].includes(el.tagName)) {
      const text = el.textContent || "";
      const trimmed = text.trim().substring(0, 100);
      if (trimmed) return trimmed;
    }

    return "";
  }

  function buildTree(root, depth = 0, maxDepth = 15) {
    if (depth > maxDepth) return null;

    const role = getRole(root);
    const name = getAccessibleName(root);

    // Skip invisible elements
    if (root.offsetParent === null && root.tagName !== "BODY" && root.tagName !== "HTML") {
      const style = getComputedStyle(root);
      if (style.display === "none" || style.visibility === "hidden") {
        return null;
      }
    }

    // Assign ref
    refCounter++;
    const ref = `ref_${refCounter}`;
    refMap.set(ref, root);

    const node = {
      ref,
      role,
      name,
      depth,
      children: [],
    };

    // Value for inputs
    if (root.tagName === "INPUT" || root.tagName === "TEXTAREA" || root.tagName === "SELECT") {
      node.value = root.value || null;
    }

    // State
    if (root.tagName === "INPUT" && (root.type === "checkbox" || root.type === "radio")) {
      node.checked = root.checked;
    }
    if (root.tagName === "OPTION") {
      node.selected = root.selected;
    }
    if (root.hasAttribute("aria-expanded")) {
      node.expanded = root.getAttribute("aria-expanded") === "true";
    }
    if (root.disabled) node.disabled = true;
    if (root.required) node.required = true;
    if (document.activeElement === root) node.focused = true;

    // Heading level
    if (/^H[1-6]$/.test(root.tagName)) {
      node.level = parseInt(root.tagName[1]);
    }

    // Children
    for (const child of root.children) {
      const childNode = buildTree(child, depth + 1, maxDepth);
      if (childNode) {
        node.children.push(childNode);
      }
    }

    return node;
  }

  // ── Actions ────────────────────────────────────────────────────────

  function clickByRef(ref) {
    const el = refMap.get(ref);
    if (!el) return { success: false, error: `Unknown ref: ${ref}` };
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.click();
    return { success: true, url: location.href, title: document.title };
  }

  function fillByRef(ref, value) {
    const el = refMap.get(ref);
    if (!el) return { success: false, error: `Unknown ref: ${ref}` };
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.focus();

    // Clear existing value
    const nativeInputValueSetter =
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set ||
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;

    if (nativeInputValueSetter) {
      nativeInputValueSetter.call(el, value);
    } else {
      el.value = value;
    }

    // Dispatch events to trigger framework reactivity
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));

    return { success: true, url: location.href, title: document.title };
  }

  function hoverByRef(ref) {
    const el = refMap.get(ref);
    if (!el) return { success: false, error: `Unknown ref: ${ref}` };
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.dispatchEvent(new MouseEvent("mouseenter", { bubbles: true }));
    el.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
    return { success: true };
  }

  function selectByRef(ref, optionText) {
    const el = refMap.get(ref);
    if (!el || el.tagName !== "SELECT") {
      return { success: false, error: `Unknown ref or not a select: ${ref}` };
    }
    for (const opt of el.options) {
      if (opt.text === optionText || opt.value === optionText) {
        el.value = opt.value;
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return { success: true };
      }
    }
    return { success: false, error: `Option not found: ${optionText}` };
  }

  // ── Message handler ────────────────────────────────────────────────

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    // Activate indicator when we receive any automation command
    if (msg.action === "deactivate_indicator") {
      deactivateIndicator();
      sendResponse({ result: { success: true } });
      return true;
    }
    activateIndicator();

    try {
      switch (msg.action) {
        case "read_page": {
          refMap.clear();
          refCounter = 0;
          const filter = msg.params?.filter || "all";
          const maxDepth = msg.params?.max_depth || 15;
          const tree = buildTree(document.body, 0, maxDepth);
          sendResponse({
            result: {
              url: location.href,
              title: document.title,
              tree,
            },
          });
          break;
        }
        case "click":
          sendResponse({ result: clickByRef(msg.params.ref) });
          break;
        case "fill":
          sendResponse({ result: fillByRef(msg.params.ref, msg.params.value) });
          break;
        case "hover":
          sendResponse({ result: hoverByRef(msg.params.ref) });
          break;
        case "select":
          sendResponse({ result: selectByRef(msg.params.ref, msg.params.option) });
          break;
        case "execute_js": {
          try {
            const result = eval(msg.params.expression);
            sendResponse({ result: { value: result } });
          } catch (e) {
            sendResponse({ result: { value: null, error: e.message } });
          }
          break;
        }
        case "scroll": {
          const dir = msg.params?.direction || "down";
          const amt = (msg.params?.amount || 3) * 100;
          if (dir === "down") window.scrollBy(0, amt);
          else if (dir === "up") window.scrollBy(0, -amt);
          else if (dir === "right") window.scrollBy(amt, 0);
          else if (dir === "left") window.scrollBy(-amt, 0);
          sendResponse({ result: { success: true, url: location.href, title: document.title } });
          break;
        }
        case "double_click": {
          const el = refMap.get(msg.params.ref);
          if (!el) { sendResponse({ result: { success: false, error: `Unknown ref: ${msg.params.ref}` } }); break; }
          el.scrollIntoView({ block: "center", behavior: "instant" });
          el.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
          sendResponse({ result: { success: true, url: location.href, title: document.title } });
          break;
        }
        case "check": {
          const el = refMap.get(msg.params.ref);
          if (!el) { sendResponse({ result: { success: false, error: `Unknown ref: ${msg.params.ref}` } }); break; }
          const want = msg.params.checked !== false;
          if (el.checked !== want) el.click();
          sendResponse({ result: { success: true } });
          break;
        }
        default:
          sendResponse({ error: `Unknown action: ${msg.action}` });
      }
    } catch (e) {
      sendResponse({ error: e.message });
    }
    return true; // Keep channel open for async response
  });

  // ── Automation indicator — red glowing border ───────────────────────
  // Only shown when the relay server is actively connected

  function showAutomationIndicator() {
    if (document.getElementById("__hunters_auto_indicator")) return;

    const style = document.createElement("style");
    style.id = "__hunters_auto_indicator";
    style.textContent = `
      @keyframes huntersGlow {
        0%, 100% { box-shadow: inset 0 0 8px 2px rgba(255, 50, 50, 0.6); }
        50% { box-shadow: inset 0 0 15px 4px rgba(255, 50, 50, 0.9); }
      }
      html.__hunters_active::after {
        content: "";
        position: fixed;
        top: 0; left: 0; right: 0; bottom: 0;
        pointer-events: none;
        z-index: 2147483647;
        border: 3px solid rgba(255, 50, 50, 0.7);
        animation: huntersGlow 2s ease-in-out infinite;
      }
      #__hunters_auto_badge {
        display: none;
        position: fixed;
        top: 8px;
        right: 8px;
        z-index: 2147483647;
        background: rgba(220, 30, 30, 0.9);
        color: white;
        font-family: -apple-system, BlinkMacSystemFont, sans-serif;
        font-size: 11px;
        font-weight: 600;
        padding: 4px 10px;
        border-radius: 4px;
        pointer-events: none;
        letter-spacing: 0.5px;
        box-shadow: 0 2px 8px rgba(220, 30, 30, 0.4);
      }
      html.__hunters_active #__hunters_auto_badge {
        display: block;
      }
    `;
    document.head.appendChild(style);

    const badge = document.createElement("div");
    badge.id = "__hunters_auto_badge";
    badge.textContent = "\u26a1 AUTOMATED";
    document.body.appendChild(badge);
  }

  function activateIndicator() {
    showAutomationIndicator();
    document.documentElement.classList.add("__hunters_active");
  }

  function deactivateIndicator() {
    document.documentElement.classList.remove("__hunters_active");
  }

  // Don't show on load — only when relay sends a command
  showAutomationIndicator(); // Pre-inject styles, but hidden until activated

  // Mark content script as ready
  window.__huntersBrowserReady = true;
})();
