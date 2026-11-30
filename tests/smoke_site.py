"""
Stage 1 sanity check: a scripted (non-AI) Playwright run through both variants.

This proves two things before I spend any API money:
  1. The goal is actually completable on both A and B (otherwise a 0% success
     rate on B would just mean my site is broken, not that it has bad UX).
  2. All four planted flaws really exist on B and NOT on A.

Run:  python tests/smoke_site.py      (starts the servers itself if needed)
"""

import sys
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.serve_site import ensure_servers_running  # noqa: E402

results = []


def check(name, condition):
    results.append((name, bool(condition)))
    print(f"  {'PASS' if condition else 'FAIL'}  {name}")


def total_from(page, selector):
    return float(page.locator(selector).inner_text().replace("$", ""))


def run_variant_a(page, url):
    print("\nVariant A (clean)")
    page.goto(url)
    check("header has a labeled cart link", "Cart" in page.locator("#cart-link").inner_text())
    page.get_by_role("link", name="View Classic Burrito").click()
    check("item page loaded", page.locator("body").get_attribute("data-page") == "item")
    page.get_by_role("button", name="Add to cart").click()
    check("header cart count updates to 1", page.locator("#cart-count").inner_text() == "1")
    page.get_by_role("link", name="View cart →").click()
    check("cart page has a single clear 'Checkout' button", page.get_by_role("link", name="Checkout →").count() == 1)
    page.get_by_role("link", name="Checkout →").click()
    check("checkout has 4 fields", page.locator("#form input, #form select").count() == 4)
    # Submitting empty should give field-level errors, not a vague one.
    page.locator("#place-order").click()
    check("empty submit shows per-field errors", page.locator(".field .error").count() == 4)
    page.fill("#name", "Test User")
    page.fill("#email", "test@example.edu")
    page.fill("#card", "4242 4242 4242 4242")
    page.select_option("#pickup", "Student Union")
    page.locator("#place-order").click()
    page.wait_for_url("**/confirmation.html")
    check("reached confirmation", page.locator("body").get_attribute("data-page") == "confirmation")
    check("total is under $15", total_from(page, "#order-total") < 15)


def run_variant_b(page, url):
    print("\nVariant B (flawed)")
    page.goto(url)
    # F1
    check("F1: no cart link in header", page.locator(".site-header a[href='cart.html']").count() == 0)
    footer_cart = page.locator("#footer-cart")
    check("F1: footer cart icon exists but has no text/label",
          footer_cart.count() == 1 and footer_cart.inner_text().strip() == "" and not footer_cart.get_attribute("aria-label"))
    page.get_by_role("link", name="View Classic Burrito").click()
    page.get_by_role("button", name="Add to cart").click()
    check("F1: 'Added' toast has no link to cart", page.locator("#added a").count() == 0)
    page.wait_for_timeout(2300)
    check("F1: toast disappears", page.locator("#added").inner_text().strip() == "")
    footer_cart.click()
    check("cart reachable via footer icon", page.locator("body").get_attribute("data-page") == "cart")
    # F2
    check("F2: 'Continue' and 'Proceed' buttons both present",
          page.locator("#continue-btn").inner_text() == "Continue" and page.locator("#proceed-btn").inner_text() == "Proceed")
    page.locator("#continue-btn").click()
    check("F2: 'Continue' actually goes back to the menu", page.locator("body").get_attribute("data-page") == "menu")
    page.go_back()
    page.locator("#proceed-btn").click()
    check("F2: 'Proceed' goes to checkout", page.locator("body").get_attribute("data-page") == "checkout")
    # F3
    check("F3: checkout has 9 fields", page.locator("#form input").count() == 9)
    check("F3: phone label has no asterisk", page.locator("label[for='phone'] .req").count() == 0)
    # F4
    page.wait_for_timeout(800)
    check("F4: promo popup is visible", page.locator("#promo").is_visible())
    try:
        # trial=True runs Playwright's actionability checks without clicking.
        # It should time out because the popup intercepts pointer events.
        page.locator("#place-order").click(trial=True, timeout=1500)
        blocked = False
    except PWTimeout:
        blocked = True
    check("F4: popup blocks the Place order button", blocked)
    page.locator("#promo-close").click()
    check("F4: tiny x closes the popup", not page.locator("#promo").is_visible())
    # F3 again: fill everything except phone -> vague error
    for sel, val in [("#first", "Test"), ("#last", "User"), ("#email", "test@example.edu"),
                     ("#street", "1 Test St"), ("#city", "Testville"), ("#zip", "00000"),
                     ("#card", "4242 4242 4242 4242"), ("#exp", "12/30")]:
        page.fill(sel, val)
    page.locator("#place-order").click()
    err = page.locator("#form-error").inner_text()
    check("F3: missing phone -> vague error that doesn't mention phone", "problem" in err and "phone" not in err.lower())
    page.fill("#phone", "555-0100")
    page.locator("#place-order").click()
    page.wait_for_url("**/confirmation.html")
    check("reached confirmation (goal IS completable on B)", page.locator("body").get_attribute("data-page") == "confirmation")
    check("total is under $15", total_from(page, "#order-total") < 15)


def run_mobile(p, urls):
    print("\nMobile emulation (iPhone 13)")
    browser = p.chromium.launch()
    ctx = browser.new_context(**p.devices["iPhone 13"])
    page = ctx.new_page()
    for v, url in urls.items():
        page.goto(url)
        no_hscroll = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        check(f"{v}: menu renders on mobile without horizontal scroll", no_hscroll)
    browser.close()


def main():
    urls = ensure_servers_running()
    shots = Path(__file__).resolve().parent.parent / "runs" / "smoke"
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for variant, fn in [("A", run_variant_a), ("B", run_variant_b)]:
            page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
            fn(page, urls[variant])
            page.screenshot(path=str(shots / f"confirmation_{variant}.png"), full_page=True)
        browser.close()
        run_mobile(p, urls)

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
