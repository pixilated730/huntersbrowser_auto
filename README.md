# huntersbrowser_auto

Accessibility-tree-based browser automation for penetration testing.

## Install

```bash
pip install -e ".[all]"
playwright install chromium
```

## Quick Start

```python
from huntersbrowser_auto import HuntersBrowser

async def main():
    async with HuntersBrowser(mode="headless") as browser:
        sid = await browser.create_session()
        await browser.navigate(sid, "https://example.com")

        snap = await browser.read_page(sid, filter="interactive")
        print(snap.format_tree())

        results = browser.find("search input", snap)
        await browser.fill(sid, results[0].ref, "test query")
```
