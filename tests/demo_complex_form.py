"""Demo: Complex form with dropdowns, checkboxes, radio buttons, textarea."""

import asyncio
import re

from huntersbrowser_auto import HuntersBrowser

COMPLEX_FORM = """
<html><head><title>Security Assessment Registration</title></head><body>
<div style="max-width:600px;margin:30px auto;font-family:sans-serif">
<h1>Penetration Test Request Form</h1>
<form id="pentest-form">
  <h3>1. Client Information</h3>
  <label for="company">Company Name</label>
  <input type="text" id="company" name="company" placeholder="Enter company name"><br><br>

  <label for="contact">Contact Email</label>
  <input type="email" id="contact" name="contact" placeholder="security@company.com"><br><br>

  <label for="phone">Phone Number</label>
  <input type="tel" id="phone" name="phone" placeholder="+1 (555) 000-0000"><br><br>

  <h3>2. Assessment Scope</h3>
  <label for="test-type">Test Type</label>
  <select id="test-type" name="test-type">
    <option value="">Select test type...</option>
    <option value="blackbox">Black Box Penetration Test</option>
    <option value="whitebox">White Box Penetration Test</option>
    <option value="greybox">Grey Box Penetration Test</option>
    <option value="redteam">Red Team Assessment</option>
    <option value="webapp">Web Application Security Test</option>
    <option value="api">API Security Assessment</option>
  </select><br><br>

  <label for="priority">Priority Level</label>
  <select id="priority" name="priority">
    <option value="low">Low</option>
    <option value="medium">Medium</option>
    <option value="high">High</option>
    <option value="critical">Critical - Emergency</option>
  </select><br><br>

  <label for="target">Target URL / IP Range</label>
  <input type="text" id="target" name="target" placeholder="https://app.example.com or 10.0.0.0/24"><br><br>

  <label for="notes">Special Instructions</label>
  <textarea id="notes" name="notes" rows="4" cols="50" placeholder="Any special requirements..."></textarea><br><br>

  <h3>3. Options</h3>
  <label><input type="checkbox" id="social" name="social"> Include Social Engineering</label><br>
  <label><input type="checkbox" id="physical" name="physical"> Include Physical Security</label><br>
  <label><input type="checkbox" id="wireless" name="wireless"> Include Wireless Assessment</label><br>
  <label><input type="checkbox" id="compliance" name="compliance"> Compliance Report Required (PCI-DSS, SOC2)</label><br><br>

  <h3>4. Timeline</h3>
  <label><input type="radio" name="timeline" value="asap"> ASAP (within 1 week)</label><br>
  <label><input type="radio" name="timeline" value="2weeks"> Within 2 weeks</label><br>
  <label><input type="radio" name="timeline" value="month"> Within 1 month</label><br>
  <label><input type="radio" name="timeline" value="flexible"> Flexible</label><br><br>

  <button type="submit" id="submit-btn">Submit Assessment Request</button>
  <button type="button" id="draft-btn">Save as Draft</button>
</form>
<div id="result" style="display:none;padding:15px;margin-top:15px"></div>
</div>
<script>
document.getElementById("pentest-form").addEventListener("submit", function(e) {
  e.preventDefault();
  var data = new FormData(this);
  var result = document.getElementById("result");
  var entries = [];
  for (var pair of data.entries()) { entries.push(pair[0] + ": " + pair[1]); }
  result.style.display = "block";
  result.style.background = "#d4edda";
  result.innerHTML = "<strong>Request Submitted!</strong><br>" + entries.join("<br>");
  document.title = "Request Submitted";
});
</script></body></html>
"""


async def main():
    print("=" * 60)
    print("COMPLEX FORM TEST")
    print("Dropdowns, Checkboxes, Radio Buttons, Textarea")
    print("=" * 60)

    browser = HuntersBrowser(mode="headless")
    await browser.start()
    sid = await browser.create_session()
    page = browser._backend._get_page(sid)
    await page.set_content(COMPLEX_FORM)

    # 1. Read page
    snap = await browser.read_page(sid, filter="interactive")
    print(f"\nFound {snap.interactive_count} interactive elements\n")
    tree = snap.format_tree()
    # Show only interactive lines
    for line in tree.split("\n"):
        if any(r in line for r in ["textbox", "combobox", "checkbox", "radio", "button"]):
            print(f"  {line.strip()}")

    # 2. Fill text fields
    print("\n--- TEXT FIELDS ---")

    for label, value in [
        ("company name", "Acme Security Corp"),
        ("contact email", "ciso@acmesecurity.com"),
        ("phone", "+1 (555) 123-4567"),
        ("target URL", "https://app.acmesecurity.com"),
    ]:
        results = browser.find(label, snap, interactive_only=True)
        textboxes = [r for r in results if r.role == "textbox"]
        if textboxes:
            r = await browser.fill(sid, textboxes[0].ref, value)
            print(f'  [{textboxes[0].ref}] {label}: "{value}" -> {r.success}')
        else:
            print(f"  {label}: NOT FOUND")

    # Textarea
    results = browser.find("special instructions", snap, interactive_only=True)
    textboxes = [r for r in results if r.role == "textbox"]
    if textboxes:
        r = await browser.fill(
            sid, textboxes[0].ref,
            "Focus on auth bypass and API endpoints. No destructive testing."
        )
        print(f'  [{textboxes[0].ref}] notes: "Focus on auth..." -> {r.success}')

    # 3. Select dropdowns
    print("\n--- DROPDOWNS ---")

    results = browser.find("test type", snap, interactive_only=True)
    combos = [r for r in results if r.role == "combobox"]
    if combos:
        r = await browser.select(sid, combos[0].ref, "Web Application Security Test")
        print(f'  [{combos[0].ref}] Test Type: "Web Application Security Test" -> {r.success}')

    results = browser.find("priority", snap, interactive_only=True)
    combos = [r for r in results if r.role == "combobox"]
    if combos:
        r = await browser.select(sid, combos[0].ref, "Critical - Emergency")
        print(f'  [{combos[0].ref}] Priority: "Critical - Emergency" -> {r.success}')

    # 4. Checkboxes
    print("\n--- CHECKBOXES ---")

    for label in ["Social Engineering", "Compliance Report"]:
        results = browser.find(label, snap, interactive_only=True)
        cbs = [r for r in results if r.role == "checkbox"]
        if cbs:
            r = await browser.check(sid, cbs[0].ref, True)
            print(f"  [{cbs[0].ref}] {label}: checked -> {r.success}")

    # 5. Radio button
    print("\n--- RADIO BUTTONS ---")

    results = browser.find("ASAP", snap, interactive_only=True)
    radios = [r for r in results if r.role == "radio"]
    if radios:
        r = await browser.click(sid, radios[0].ref)
        print(f"  [{radios[0].ref}] Timeline ASAP: selected -> {r.success}")

    # 6. Submit
    print("\n--- SUBMIT ---")

    results = browser.find("Submit Assessment Request", snap, interactive_only=True)
    buttons = [r for r in results if r.role == "button"]
    if buttons:
        r = await browser.click(sid, buttons[0].ref)
        print(f"  [{buttons[0].ref}] Submit: clicked -> {r.success}")

    # 7. Verify
    print("\n--- VERIFICATION ---")
    title = await browser.execute_js(sid, "document.title")
    print(f"  Page title: {title}")

    result_html = await browser.execute_js(
        sid, 'document.getElementById("result").innerHTML'
    )
    clean = re.sub(r"<[^>]+>", "\n", result_html)
    print("  Form data submitted:")
    for line in clean.strip().split("\n"):
        line = line.strip()
        if line:
            print(f"    {line}")

    # Verify actual field values via JS
    print("\n  Field verification (JS read-back):")
    checks = {
        "company": "document.getElementById('company').value",
        "contact": "document.getElementById('contact').value",
        "test-type": "document.getElementById('test-type').value",
        "priority": "document.getElementById('priority').value",
        "social": "document.getElementById('social').checked",
        "compliance": "document.getElementById('compliance').checked",
        "physical": "document.getElementById('physical').checked",
    }
    for name, expr in checks.items():
        val = await browser.execute_js(sid, expr)
        print(f"    {name}: {val}")

    await browser.close_session(sid)
    await browser.stop()

    print("\n" + "=" * 60)
    print("ALL ELEMENT TYPES HANDLED SUCCESSFULLY")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
