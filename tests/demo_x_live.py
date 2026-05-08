"""Live demo: Open X.com in a red-glowing tab group, find Elon's profile."""

import asyncio
import logging

from huntersbrowser_auto import HuntersBrowser

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


async def main():
    print("=" * 60)
    print("LIVE DEMO — X.com in automated tab group")
    print("=" * 60)
    print()
    print("1. Starting relay server...")
    print("2. Extension will auto-connect...")
    print("3. Watch your browser for the RED GLOWING tab group!")
    print()

    browser = HuntersBrowser(mode="extension", extension_timeout=120)
    await browser.start()
    print("Extension connected!\n")

    # Open X.com/elonmusk in a tab group
    print("[1] Creating tab with X.com/elonmusk...")
    sid = await browser.create_session()
    await browser.navigate(sid, "https://x.com/elonmusk")
    await asyncio.sleep(3)  # Let page load fully

    # Read the page
    print("[2] Reading page accessibility tree...")
    snap = await browser.read_page(sid, filter="all")
    print(f"    Total elements: {snap.total_count}")
    print(f"    Interactive: {snap.interactive_count}")

    # Show what we can see
    tree = snap.format_tree()
    lines = tree.split("\n")
    print(f"\n    First 40 lines of tree:")
    for line in lines[:40]:
        print(f"    {line}")

    # Find tweets/posts
    print("\n[3] Searching for tweet/post content...")

    # Look for article elements (tweets are articles)
    articles = [n for n in snap.nodes if n.role == "article"]
    print(f"    Found {len(articles)} articles (tweets/posts)")

    # Look for links with tweet content
    links = [n for n in snap.nodes if n.role == "link" and len(n.name) > 20]
    print(f"    Found {len(links)} links with content")
    for link in links[:5]:
        name_preview = link.name[:80].replace("\n", " ")
        print(f"      [{link.ref}] \"{name_preview}...\"")

    # Find interactive elements
    print("\n[4] Interactive elements found:")
    interactive = [n for n in snap.nodes if n.is_interactive]
    # Show buttons and links
    buttons = [n for n in interactive if n.role == "button" and n.name]
    named_links = [n for n in interactive if n.role == "link" and n.name]
    print(f"    Buttons: {len(buttons)}")
    for b in buttons[:8]:
        print(f"      [{b.ref}] button \"{b.name[:50]}\"")
    print(f"    Links: {len(named_links)}")
    for l in named_links[:8]:
        print(f"      [{l.ref}] link \"{l.name[:50]}\"")

    # Take a screenshot as evidence
    print("\n[5] Taking screenshot...")
    screenshot = await browser.screenshot(sid)
    path = "E:/development/cybersecurity/huntersbrowser_auto/x_screenshot.png"
    with open(path, "wb") as f:
        f.write(screenshot)
    print(f"    Saved: {path} ({len(screenshot)} bytes)")

    # Now open a second tab in the same group
    print("\n[6] Opening second tab (Elon's profile)...")
    sid2 = await browser.create_session()
    await browser.navigate(sid2, "https://x.com/elonmusk/status")
    await asyncio.sleep(2)

    snap2 = await browser.read_page(sid2, filter="interactive")
    print(f"    Page 2 interactive elements: {snap2.interactive_count}")

    print("\n" + "=" * 60)
    print("DEMO COMPLETE")
    print()
    print("What you should see in your browser:")
    print("  - RED tab group labeled '\u26a1 HuntersBrowser Auto'")
    print("  - RED GLOWING border around the page")
    print("  - '\u26a1 AUTOMATED' badge in top-right corner")
    print("  - Two tabs open in the group")
    print("=" * 60)

    print("\nKeeping alive for 30 seconds so you can inspect...")
    await asyncio.sleep(30)

    await browser.close_session(sid)
    await browser.close_session(sid2)
    await browser.stop()


if __name__ == "__main__":
    asyncio.run(main())
