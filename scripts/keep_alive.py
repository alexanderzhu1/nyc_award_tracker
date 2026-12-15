# -*- coding: utf-8 -*-
"""
keep_alive.py

Opens the Streamlit app in a headless browser so Streamlit Community Cloud
counts it as a visit. If the app has gone to sleep, clicks the
"Yes, get this app back up!" button and waits until the app has loaded.

A plain HTTP request (curl, requests) does not count: Streamlit only treats
a real browser session as activity, and a sleeping app needs the button click.

"Up" means the app itself rendered its title (EXPECTED_TEXT), not just that
Streamlit's page loaded, so a crashed or error page counts as a failure.

Each attempt uses a fresh browser. The script retries ATTEMPTS times before
giving up, and saves a screenshot and the page text of every failed attempt.

Run:
    pip install playwright && playwright install chromium
    python scripts/keep_alive.py [URL]
Exits 0 when the app is up, 1 if every attempt failed.
"""

import os
import re
import sys
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

DEFAULT_URL = "https://nycawardtracker.streamlit.app/"
EXPECTED_TEXT = os.environ.get("KEEP_ALIVE_EXPECT", "Council Budget Explorer")
WAKE_BUTTON = re.compile(r"get this app back up|wake (it|this app|the app)? ?up", re.I)
ATTEMPTS = int(os.environ.get("KEEP_ALIVE_ATTEMPTS", "3"))
LOAD_TIMEOUT_S = int(os.environ.get("KEEP_ALIVE_TIMEOUT", "300"))   # waking can take a few minutes
STAY_S = 20                                                         # time on the page once loaded
OUT_DIR = os.environ.get("KEEP_ALIVE_OUT", ".")


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def frames(page):
    """The app runs in an iframe inside Streamlit's page; look everywhere."""
    return [page.main_frame] + [f for f in page.frames if f is not page.main_frame]


def app_is_up(page):
    for f in frames(page):
        try:
            if f.locator("[data-testid='stApp']").count() and \
               f.get_by_text(EXPECTED_TEXT, exact=False).count():
                return True
        except PlaywrightError:
            pass
    return False


def click_wake_button(page):
    for f in frames(page):
        try:
            btn = f.get_by_role("button", name=WAKE_BUTTON)
            if btn.count():
                btn.first.click(timeout=15_000)
                return True
        except PlaywrightError:
            pass
    return False


def page_text(page):
    parts = []
    for f in frames(page):
        try:
            parts.append(f.locator("body").inner_text(timeout=5_000))
        except PlaywrightError:
            pass
    return "\n---\n".join(parts)


def attempt(p, url, n):
    browser = p.chromium.launch()
    try:
        page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
        log(f"Attempt {n}: opening {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)

        clicks = 0
        deadline = time.time() + LOAD_TIMEOUT_S
        while time.time() < deadline:
            if app_is_up(page):
                log("App is up" + (" (woken from sleep)" if clicks else ""))
                page.wait_for_timeout(STAY_S * 1000)   # stay so it registers as a real visit
                if app_is_up(page):
                    return True
                log("App went away while we were on it; retrying")
                break
            # Click the wake button whenever it shows (at most a few times per attempt).
            if clicks < 3 and click_wake_button(page):
                clicks += 1
                log(f"App is asleep; clicked the wake-up button ({clicks})")
            page.wait_for_timeout(5_000)

        shot = os.path.join(OUT_DIR, f"keep_alive_failure_{n}.png")
        page.screenshot(path=shot, full_page=True)
        with open(os.path.join(OUT_DIR, f"keep_alive_failure_{n}.txt"), "w") as fh:
            fh.write(page_text(page))
        log(f"Attempt {n} failed: '{EXPECTED_TEXT}' never appeared. Saved {shot}")
        return False
    except PlaywrightError as e:
        log(f"Attempt {n} failed with a browser error: {e}")
        return False
    finally:
        browser.close()


def main(url):
    with sync_playwright() as p:
        for n in range(1, ATTEMPTS + 1):
            if attempt(p, url, n):
                return 0
            if n < ATTEMPTS:
                time.sleep(30 * n)
    log(f"All {ATTEMPTS} attempts failed")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL))
