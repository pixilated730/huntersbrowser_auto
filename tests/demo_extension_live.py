"""Live test: Control your real Brave browser through the extension.

Run this script, then watch your browser — it will:
1. Open a new tab
2. Navigate to a website
3. Read the page using accessibility tree
4. Find elements and interact with them
"""

import asyncio
import logging

from huntersbrowser_auto import HuntersBrowser

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


async def main():
    print("=" * 60)
    print("LIVE BROWSER TEST — Controlling your Brave browser")
    print("=" * 60)
    print()
    print("Starting relay server on ws://localhost:8696...")
    print("The extension should auto-connect within 3 seconds.")
    print()

    browser = HuntersBrowser(mode="extension", extension_timeout=30)
    await browser.start()

    print("\nExtension connected! Starting automation...\n")

    # Create a new tab (this opens a real tab in your browser)
    print("[1] Creating new tab...")
    sid = await browser.create_session()
    print(f"    Tab created: session_id={sid}")

    # Navigate to example.com
    print("[2] Navigating to example.com...")
    state = await browser.navigate(sid, "https://example.com")
    print(f"    URL: {state.url}")
    print(f"    Title: {state.title}")

    # Read the page
    print("[3] Reading page accessibility tree...")
    snap = await browser.read_page(sid)
    print(f"    Total elements: {snap.total_count}")
    print(f"    Interactive elements: {snap.interactive_count}")
    print()
    print("    Accessibility tree:")
    tree = snap.format_tree()
    for line in tree.split("\n")[:20]:
        print(f"    {line}")

    # Find the "More information" link
    print()
    print('[4] Finding "More information" link...')
    results = browser.find("More information", snap)
    if results:
        print(f"    Found: {results[0].ref} -> {results[0].role} \"{results[0].name}\"")
        print(f"    Confidence: {results[0].confidence}")

        # Click it
        print("[5] Clicking the link...")
        r = await browser.click(sid, results[0].ref)
        print(f"    Success: {r.success}")

        # Wait for navigation
        await asyncio.sleep(2)

        # Read new page
        print("[6] Reading new page...")
        snap2 = await browser.read_page(sid)
        print(f"    URL: {snap2.url}")
        print(f"    Title: {snap2.title}")
    else:
        print("    Link not found, skipping click test")

    # Screenshot
    print("[7] Taking screenshot...")
    screenshot = await browser.screenshot(sid)
    path = "E:/development/cybersecurity/huntersbrowser_auto/extension_screenshot.png"
    with open(path, "wb") as f:
        f.write(screenshot)
    print(f"    Saved: {path} ({len(screenshot)} bytes)")

    # Cookies
    print("[8] Reading cookies...")
    cookies = await browser.get_cookies(sid)
    print(f"    {len(cookies)} cookies")

    print()
    print("=" * 60)
    print("LIVE TEST COMPLETE — Your browser was controlled via extension!")
    print("=" * 60)

    # Keep server alive briefly so you can see the tab
    print()
    print("Keeping relay alive for 10 seconds so you can see the result...")
    await asyncio.sleep(10)

    await browser.close_session(sid)
    await browser.stop()


if __name__ == "__main__":
    asyncio.run(main())
