/**
 * HuntersBrowser Auto — Background Service Worker
 *
 * Connects as a WebSocket CLIENT to the Python relay server.
 * Receives commands, dispatches them to content scripts or Chrome APIs,
 * and sends results back through the WebSocket.
 *
 * Flow:
 *   Python RelayServer (ws://localhost:8696)
 *       ↕ WebSocket
 *   This background.js
 *       ↕ chrome.tabs.sendMessage
 *   content.js (DOM access, accessibility tree, interactions)
 */

const RELAY_URL = "ws://localhost:8696";
const RECONNECT_INTERVAL_MS = 3000;
const MAX_RECONNECT_ATTEMPTS = Infinity; // Never give up — keep trying like Claude in Chrome

let ws = null;
let reconnectAttempts = 0;
let activeTabId = null;
let currentGroupId = null; // Tab group for this session

// ── WebSocket connection to relay server ─────────────────────────────

function connectToRelay() {
  if (ws && ws.readyState === WebSocket.OPEN) return;

  try {
    ws = new WebSocket(RELAY_URL);
  } catch (e) {
    console.log("[HuntersBrowser] Cannot create WebSocket:", e.message);
    scheduleReconnect();
    return;
  }

  ws.onopen = () => {
    console.log("[HuntersBrowser] Connected to relay server");
    reconnectAttempts = 0;

    // Identify ourselves as the extension
    ws.send(JSON.stringify({
      type: "extension",
      extensionId: chrome.runtime.id,
      version: chrome.runtime.getManifest().version,
    }));
  };

  ws.onmessage = async (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (e) {
      console.error("[HuntersBrowser] Invalid JSON from relay:", e);
      return;
    }

    const { id, action, params = {} } = msg;
    if (!id || !action) return;

    try {
      const result = await handleCommand(action, params);
      ws.send(JSON.stringify({ id, result }));
    } catch (e) {
      ws.send(JSON.stringify({ id, error: e.message }));
    }
  };

  ws.onclose = () => {
    console.log("[HuntersBrowser] Disconnected from relay");
    ws = null;
    // Deactivate automation indicator on all tabs
    deactivateAllTabs();
    scheduleReconnect();
  };

  ws.onerror = (e) => {
    console.log("[HuntersBrowser] WebSocket error (relay probably not running yet)");
    // onclose will fire after this
  };
}

function scheduleReconnect() {
  if (reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
    console.log("[HuntersBrowser] Max reconnect attempts reached. Run the relay server and reload the extension.");
    return;
  }
  reconnectAttempts++;
  setTimeout(connectToRelay, RECONNECT_INTERVAL_MS);
}

// ── Track active tab ─────────────────────────────────────────────────

chrome.tabs.onActivated.addListener(({ tabId }) => {
  activeTabId = tabId;
});

// Get initial active tab
chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  if (tabs[0]) activeTabId = tabs[0].id;
});

// ── Command dispatcher ───────────────────────────────────────────────

async function handleCommand(action, params) {
  // Resolve tab ID: explicit session_id > active tab
  const tabId = params.session_id
    ? parseInt(params.session_id)
    : params.tab_id
      ? parseInt(params.tab_id)
      : activeTabId;

  switch (action) {
    // -- Session management -----------------------------------------------

    case "create_session": {
      const tab = await chrome.tabs.create({ active: true, url: params.url || "about:blank" });
      // Wait for tab to finish loading
      if (params.url) await waitForTabLoad(tab.id);

      // Add tab to group (red theme to indicate automation)
      try {
        const groupName = params.group_name || "\u26a1 HuntersBrowser Auto";
        const groupColor = params.group_color || "red";
        if (!currentGroupId) {
          currentGroupId = await chrome.tabs.group({ tabIds: [tab.id] });
          if (chrome.tabGroups && chrome.tabGroups.update) {
            await chrome.tabGroups.update(currentGroupId, {
              title: groupName,
              color: groupColor,
              collapsed: false,
            });
          }
        } else {
          try {
            await chrome.tabs.group({ tabIds: [tab.id], groupId: currentGroupId });
          } catch (e) {
            currentGroupId = await chrome.tabs.group({ tabIds: [tab.id] });
            if (chrome.tabGroups && chrome.tabGroups.update) {
              await chrome.tabGroups.update(currentGroupId, {
                title: groupName,
                color: groupColor,
                collapsed: false,
              });
            }
          }
        }
      } catch (groupErr) {
        console.log("[HuntersBrowser] Tab groups not supported, skipping:", groupErr.message);
      }

      return { session_id: String(tab.id), group_id: currentGroupId };
    }

    case "close_session":
      await chrome.tabs.remove(tabId);
      return { success: true };

    // -- Navigation -------------------------------------------------------

    case "navigate":
      if (!tabId) throw new Error("No tab. Provide session_id or activate a tab.");
      await chrome.tabs.update(tabId, { url: params.url });
      await waitForTabLoad(tabId);
      return await getTabState(tabId);

    case "current_url": {
      const t = await chrome.tabs.get(tabId);
      return { url: t.url };
    }

    case "go_back":
      await chrome.tabs.goBack(tabId);
      await sleep(1500);
      return await getTabState(tabId);

    case "go_forward":
      await chrome.tabs.goForward(tabId);
      await sleep(1500);
      return await getTabState(tabId);

    case "reload":
      await chrome.tabs.reload(tabId);
      await waitForTabLoad(tabId);
      return await getTabState(tabId);

    // -- Accessibility tree + interactions (via content script) ------------

    case "read_page":
    case "click":
    case "double_click":
    case "fill":
    case "hover":
    case "select":
    case "check":
    case "execute_js":
      return await sendToContentScript(tabId, action, params);

    // -- Screenshot -------------------------------------------------------

    case "screenshot": {
      const dataUrl = await chrome.tabs.captureVisibleTab(null, { format: "png" });
      const b64 = dataUrl.replace(/^data:image\/png;base64,/, "");
      return { data: b64 };
    }

    // -- Cookies ----------------------------------------------------------

    case "get_cookies": {
      const tab = await chrome.tabs.get(tabId);
      const cookieParams = params.domain
        ? { domain: params.domain }
        : { url: tab.url };
      const cookies = await chrome.cookies.getAll(cookieParams);
      return {
        cookies: cookies.map((c) => ({
          name: c.name,
          value: c.value,
          domain: c.domain,
          path: c.path,
          secure: c.secure,
          httpOnly: c.httpOnly,
          expires: c.expirationDate || 0,
        })),
      };
    }

    case "set_cookies":
      for (const cookie of params.cookies || []) {
        const url = `http${cookie.secure ? "s" : ""}://${cookie.domain.replace(/^\./, "")}${cookie.path || "/"}`;
        await chrome.cookies.set({
          url,
          name: cookie.name,
          value: cookie.value,
          domain: cookie.domain,
          path: cookie.path || "/",
          secure: cookie.secure ?? false,
          httpOnly: cookie.httpOnly ?? false,
        });
      }
      return { success: true };

    case "clear_cookies": {
      const tab2 = await chrome.tabs.get(tabId);
      const allCookies = await chrome.cookies.getAll({ url: tab2.url });
      for (const c of allCookies) {
        await chrome.cookies.remove({ url: tab2.url, name: c.name });
      }
      return { success: true };
    }

    // -- Keyboard (via CDP debugger) --------------------------------------

    case "type_text": {
      await chrome.debugger.attach({ tabId }, "1.3");
      try {
        for (const char of params.text || "") {
          await chrome.debugger.sendCommand({ tabId }, "Input.dispatchKeyEvent", {
            type: "keyDown", text: char, unmodifiedText: char,
          });
          await chrome.debugger.sendCommand({ tabId }, "Input.dispatchKeyEvent", {
            type: "keyUp", key: char,
          });
        }
      } finally {
        await chrome.debugger.detach({ tabId });
      }
      return { success: true, url: (await chrome.tabs.get(tabId)).url };
    }

    case "press_key": {
      await chrome.debugger.attach({ tabId }, "1.3");
      try {
        const keyInfo = KEY_MAP[params.key] || { key: params.key, code: params.key };
        await chrome.debugger.sendCommand({ tabId }, "Input.dispatchKeyEvent", {
          type: "keyDown",
          key: keyInfo.key,
          code: keyInfo.code,
          windowsVirtualKeyCode: keyInfo.keyCode || 0,
        });
        await chrome.debugger.sendCommand({ tabId }, "Input.dispatchKeyEvent", {
          type: "keyUp",
          key: keyInfo.key,
          code: keyInfo.code,
        });
      } finally {
        await chrome.debugger.detach({ tabId });
      }
      return { success: true };
    }

    case "scroll":
      return await sendToContentScript(tabId, "scroll", params);

    // -- Network (via CDP debugger) ---------------------------------------

    case "get_network": {
      // Return captured network data from content script
      return await sendToContentScript(tabId, "get_network", params);
    }

    default:
      throw new Error(`Unknown action: ${action}`);
  }
}

// ── Content script communication ─────────────────────────────────────

async function sendToContentScript(tabId, action, params) {
  if (!tabId) throw new Error("No tab ID. Provide session_id parameter.");

  // Ensure content script is injected
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      func: () => typeof window.__huntersBrowserReady !== "undefined",
    });
  } catch (e) {
    // Content script not loaded — inject it
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"],
      });
      await sleep(200); // Give it time to initialize
    } catch (injectErr) {
      throw new Error(`Cannot access tab ${tabId}: ${injectErr.message}`);
    }
  }

  return new Promise((resolve, reject) => {
    chrome.tabs.sendMessage(tabId, { action, params }, (response) => {
      if (chrome.runtime.lastError) {
        reject(new Error(chrome.runtime.lastError.message));
        return;
      }
      if (response?.error) {
        reject(new Error(response.error));
        return;
      }
      resolve(response?.result || response || {});
    });
  });
}

// ── Utilities ────────────────────────────────────────────────────────

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function deactivateAllTabs() {
  try {
    const tabs = await chrome.tabs.query({});
    for (const tab of tabs) {
      try {
        chrome.tabs.sendMessage(tab.id, { action: "deactivate_indicator" });
      } catch (e) { /* tab may not have content script */ }
    }
  } catch (e) {
    console.log("[HuntersBrowser] Could not deactivate tabs:", e.message);
  }
}

async function getTabState(tabId) {
  const tab = await chrome.tabs.get(tabId);
  return { url: tab.url || "", title: tab.title || "", cookies: [] };
}

function waitForTabLoad(tabId, timeout = 15000) {
  return new Promise((resolve) => {
    const listener = (updatedTabId, changeInfo) => {
      if (updatedTabId === tabId && changeInfo.status === "complete") {
        chrome.tabs.onUpdated.removeListener(listener);
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
    setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(listener);
      resolve();
    }, timeout);
  });
}

const KEY_MAP = {
  Enter:     { key: "Enter",     code: "Enter",      keyCode: 13 },
  Tab:       { key: "Tab",       code: "Tab",         keyCode: 9 },
  Escape:    { key: "Escape",    code: "Escape",      keyCode: 27 },
  Backspace: { key: "Backspace", code: "Backspace",   keyCode: 8 },
  Delete:    { key: "Delete",    code: "Delete",      keyCode: 46 },
  ArrowUp:   { key: "ArrowUp",   code: "ArrowUp",     keyCode: 38 },
  ArrowDown: { key: "ArrowDown", code: "ArrowDown",   keyCode: 40 },
  ArrowLeft: { key: "ArrowLeft", code: "ArrowLeft",   keyCode: 37 },
  ArrowRight:{ key: "ArrowRight",code: "ArrowRight",  keyCode: 39 },
  Space:     { key: " ",         code: "Space",       keyCode: 32 },
  Home:      { key: "Home",      code: "Home",        keyCode: 36 },
  End:       { key: "End",       code: "End",         keyCode: 35 },
  PageUp:    { key: "PageUp",    code: "PageUp",      keyCode: 33 },
  PageDown:  { key: "PageDown",  code: "PageDown",    keyCode: 34 },
};

// ── Keep service worker alive (MV3 kills idle workers after 30s) ─────

// Periodic alarm keeps the service worker from being terminated
chrome.alarms.create("keepAlive", { periodInMinutes: 0.4 }); // Every 24 seconds
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "keepAlive") {
    // Just touching the WebSocket keeps us alive
    if (ws && ws.readyState === WebSocket.OPEN) {
      // Connection is healthy
    } else {
      connectToRelay();
    }
  }
});

// ── Start connection ─────────────────────────────────────────────────

connectToRelay();

console.log("[HuntersBrowser] Background service worker started, connecting to relay...");
