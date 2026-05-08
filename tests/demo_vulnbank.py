"""Test against vulnbank.org — headless browser pentest reconnaissance.

Demonstrates the full flow a Hunters agent would use:
1. Navigate to target
2. Read page structure
3. Find forms and inputs
4. Analyze for potential vulnerabilities
5. Capture evidence
"""

import asyncio
import logging

from huntersbrowser_auto import HuntersBrowser

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


async def main():
    print("=" * 60)
    print("VULNBANK.ORG — Headless Pentest Reconnaissance")
    print("=" * 60)

    browser = HuntersBrowser(mode="headless", headless=True, viewport=(1920, 1080))
    await browser.start()
    sid = await browser.create_session()

    # 1. Navigate to target
    print("\n[1] Navigating to vulnbank.org...")
    state = await browser.navigate(sid, "https://vulnbank.org/")
    print(f"    URL: {state.url}")
    print(f"    Title: {state.title}")

    # 2. Read page — full tree
    print("\n[2] Reading page accessibility tree...")
    snap = await browser.read_page(sid, filter="all")
    print(f"    Total elements: {snap.total_count}")
    print(f"    Interactive: {snap.interactive_count}")

    # Show interactive elements
    print("\n    Interactive elements:")
    interactive = [n for n in snap.nodes if n.is_interactive]
    for el in interactive[:25]:
        indent = "  " * el.depth
        extra = f' value="{el.value}"' if el.value else ""
        print(f"      {indent}[{el.ref}] {el.role} \"{el.name}\"{extra}")

    # 3. Find key elements
    print("\n[3] Searching for interesting elements...")

    for query in ["login", "username", "password", "search", "submit", "register", "email"]:
        results = browser.find(query, snap, interactive_only=True)
        if results and results[0].confidence > 0.3:
            top = results[0]
            print(f"    \"{query}\" -> [{top.ref}] {top.role} \"{top.name}\" (conf: {top.confidence})")

    # 4. Look for forms (potential attack surface)
    print("\n[4] Analyzing attack surface...")
    forms = [n for n in snap.nodes if n.role == "form"]
    textboxes = [n for n in snap.nodes if n.role == "textbox"]
    links = [n for n in snap.nodes if n.role == "link" and n.name]
    buttons = [n for n in snap.nodes if n.role == "button" and n.name]

    print(f"    Forms: {len(forms)}")
    print(f"    Text inputs: {len(textboxes)}")
    print(f"    Links: {len(links)}")
    print(f"    Buttons: {len(buttons)}")

    if textboxes:
        print("\n    Text inputs (potential injection points):")
        for tb in textboxes:
            print(f"      [{tb.ref}] \"{tb.name}\" {f'value=\"{tb.value}\"' if tb.value else ''}")

    if links:
        print(f"\n    First 10 links:")
        for link in links[:10]:
            print(f"      [{link.ref}] \"{link.name[:60]}\"")

    # 5. Check page source for interesting patterns via JS
    print("\n[5] Checking page for interesting patterns...")
    checks = {
        "Forms on page": "document.forms.length",
        "Inputs on page": "document.querySelectorAll('input').length",
        "Hidden inputs": "document.querySelectorAll('input[type=hidden]').length",
        "Comments in HTML": "(document.documentElement.innerHTML.match(/<!--/g) || []).length",
        "External scripts": "document.querySelectorAll('script[src]').length",
        "Inline scripts": "document.querySelectorAll('script:not([src])').length",
        "Meta tags": "document.querySelectorAll('meta').length",
        "Cookies set": "document.cookie.split(';').filter(c => c.trim()).length",
    }
    for label, expr in checks.items():
        try:
            val = await browser.execute_js(sid, expr)
            print(f"    {label}: {val}")
        except Exception as e:
            print(f"    {label}: error ({e})")

    # 6. Check for tech stack indicators
    print("\n[6] Technology fingerprinting...")
    tech_checks = {
        "jQuery": "typeof jQuery !== 'undefined' ? jQuery.fn.jquery : false",
        "React": "typeof React !== 'undefined' || !!document.querySelector('[data-reactroot]')",
        "Angular": "typeof angular !== 'undefined' || !!document.querySelector('[ng-app]')",
        "Vue": "typeof Vue !== 'undefined' || !!document.querySelector('[data-v-]')",
        "Bootstrap": "typeof bootstrap !== 'undefined' || document.querySelector('link[href*=bootstrap]') !== null",
    }
    for tech, expr in tech_checks.items():
        try:
            val = await browser.execute_js(sid, expr)
            if val and val != "false":
                print(f"    {tech}: detected ({val})")
        except Exception:
            pass

    # 7. Screenshot as evidence
    print("\n[7] Capturing evidence...")
    ss = await browser.screenshot(sid)
    with open("E:/development/cybersecurity/huntersbrowser_auto/evidence_vulnbank_home.png", "wb") as f:
        f.write(ss)
    print(f"    Homepage screenshot: {len(ss):,} bytes")

    # 8. Try to find and navigate to login page
    print("\n[8] Looking for login page...")
    login_links = browser.find("login", snap)
    login_candidates = [r for r in login_links if r.role == "link"]

    if login_candidates:
        print(f"    Found login link: [{login_candidates[0].ref}] \"{login_candidates[0].name}\"")
        print("    Clicking...")
        result = await browser.click(sid, login_candidates[0].ref)
        print(f"    Navigated: {result.success}, URL: {result.url}")

        await asyncio.sleep(2)

        # Read login page
        login_snap = await browser.read_page(sid, filter="interactive")
        print(f"\n    Login page interactive elements: {login_snap.interactive_count}")

        login_interactive = [n for n in login_snap.nodes if n.is_interactive]
        for el in login_interactive[:15]:
            print(f"      [{el.ref}] {el.role} \"{el.name}\"")

        # Screenshot login page
        ss2 = await browser.screenshot(sid)
        with open("E:/development/cybersecurity/huntersbrowser_auto/evidence_vulnbank_login.png", "wb") as f:
            f.write(ss2)
        print(f"\n    Login page screenshot: {len(ss2):,} bytes")
    else:
        print("    No login link found on homepage")

    # 9. Get cookies
    print("\n[9] Cookies:")
    cookies = await browser.get_cookies(sid)
    for c in cookies[:10]:
        print(f"    {c.get('name')}: {c.get('value', '')[:30]}... (domain: {c.get('domain')})")

    await browser.close_session(sid)
    await browser.stop()

    print("\n" + "=" * 60)
    print("RECONNAISSANCE COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
