import json
import os
import re
import urllib.request
from playwright.sync_api import sync_playwright

# ================= CONFIGURATION =================
WEBHOOK_URL = os.environ["DISCORD_WEBHOOK"]
USER_ID = "YOUR_USER_ID_HERE"       # Paste your Discord User ID inside quotes

STATUS_URL = "https://mcserverhost.com/status"
REGION_NAME = "Mumbai, IN"
NODE_NAME = "bom-b001"

TARGET_LOAD = 60                    # Ping when load is <= this % (change to 50 or 40 if you prefer)
RESET_LOAD = 65                     # Re-arm alert once load rises above this %
STATE_FILE = "state.txt"
# =================================================


def fetch_node_stats():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()

        try:
            page.goto(STATUS_URL, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(5000)

            node_loc = page.locator(f"text={NODE_NAME}")
            if node_loc.count() == 0 or not node_loc.first.is_visible():
                region_loc = page.locator(f"text={REGION_NAME}")
                if region_loc.count() > 0:
                    region_loc.first.click()
                    page.wait_for_timeout(2000)

            body_text = page.inner_text("body")
        finally:
            browser.close()

    load_match = re.search(
        rf"{re.escape(NODE_NAME)}.*?Server\s*Load\s*(\d+)%",
        body_text,
        re.DOTALL | re.IGNORECASE,
    )
    if not load_match:
        print("[DEBUG] Page text preview:", body_text[:300].replace("\n", " "))
        return None, None

    load_percent = int(load_match.group(1))
    section = body_text[load_match.start():load_match.start() + 300]
    queue_match = re.search(r"Servers in the start queue\s*(\d+)", section, re.IGNORECASE)
    queue_count = int(queue_match.group(1)) if queue_match else 0

    return load_percent, queue_count


def send_ping(load, queue):
    payload = json.dumps({
        "content": (
            f"<@{USER_ID}> **{NODE_NAME}** load dropped to **{load}%**! "
            f"(Start queue: **{queue}**)\n{STATUS_URL}"
        )
    }).encode("utf-8")

    req = urllib.request.Request(
        WEBHOOK_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "NodeMonitor/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"[PING SENT] HTTP {resp.status}")


def main():
    state = "ready"
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            state = f.read().strip()

    load, queue = fetch_node_stats()
    if load is None:
        print(f"[WARN] Could not find stats for {NODE_NAME}.")
        return

    print(f"[CHECK] {NODE_NAME} -> Load: {load}% | Queue: {queue} | State: {state}")

    if load <= TARGET_LOAD and state != "sent":
        send_ping(load, queue)
        state = "sent"
    elif load > RESET_LOAD and state == "sent":
        print(f"[RESET] Load rose above {RESET_LOAD}%. Alert re-armed.")
        state = "ready"

    with open(STATE_FILE, "w") as f:
        f.write(state)


if __name__ == "__main__":
    main()
