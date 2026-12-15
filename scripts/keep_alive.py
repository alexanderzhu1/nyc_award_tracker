# -*- coding: utf-8 -*-
"""
keep_alive.py

Opens the Streamlit app in a headless browser so Streamlit Community Cloud
counts it as a visit. If the app has gone to sleep, clicks
"Yes, get this app back up!" and waits until the app has loaded.

A plain HTTP request (curl, requests) does not count: Streamlit only treats
a real browser session as activity, and a sleeping app needs the button click.

Run:
    pip install playwright && playwright install chromium
    python scripts/keep_alive.py [URL]
Exits 0 when the app is up, 1 if it never loaded.
"""

import sys
import time

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

DEFAULT_URL = "https://nycawardtracker.streamlit.app/"
WAKE_BUTTON = "button:has-text('get this app back up')"
LOAD_TIMEOUT_S = 240


def app_loaded(page):
    """The app renders inside an iframe; it's up once that frame shows the Streamlit app."""
    for frame in page.frames:
        try:
            if frame.locator("[data-testid='stApp']").count() and \
               frame.locator("[data-testid='stMetricValue'], h1").count():
                return True
        except Exception:
            pass
    return False


def main(url):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        print(f"Opening {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)

        woke = False
        deadline = time.time() + LOAD_TIMEOUT_S
        while time.time() < deadline:
            if app_loaded(page):
                print("App is up" + (" (woken from sleep)" if woke else " (was already awake)"))
                # Stay a little so the session registers as a real visit.
                page.wait_for_timeout(15_000)
                browser.close()
                return 0
            button = page.locator(WAKE_BUTTON)
            if not woke and button.count():
                print("App is asleep; clicking the wake-up button")
                try:
                    button.first.click(timeout=10_000)
                    woke = True
                except PlaywrightTimeout:
                    pass
            page.wait_for_timeout(5_000)

        page.screenshot(path="keep_alive_failure.png", full_page=True)
        print(f"App did not load within {LOAD_TIMEOUT_S}s; screenshot saved to keep_alive_failure.png")
        browser.close()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL))
