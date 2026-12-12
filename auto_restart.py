import os
import socket
import time
from playwright.sync_api import sync_playwright

# ================= CONFIG =================
SERVER_IP = os.environ.get("SERVER_IP", "Steller.mcsh.gg")
SERVER_PORT = int(os.environ.get("SERVER_PORT", "25565"))
PANEL_URL = os.environ.get("PANEL_URL", "").strip()       # Your mcsh.gg server dashboard URL
PANEL_COOKIE = os.environ.get("PANEL_COOKIE", "").strip() # Session cookie from your browser

MAX_QUEUE_WAIT_SEC = 210  # Wait up to 3.5 mins (leaves buffer before next 5-min run)
CHECK_INTERVAL_SEC = 15
# ==========================================


def is_server_online() -> bool:
    """Normal mode check: fast TCP ping to Steller.mcsh.gg:25565."""
    try:
        with socket.create_connection((SERVER_IP, SERVER_PORT), timeout=5):
            return True
    except OSError:
        return False


def page_has_any(page, keywords: list[str]) -> bool:
    body = page.inner_text("body").lower()
    return any(word in body for word in keywords)


def try_start_server() -> None:
    if not PANEL_URL:
        print("[ERROR] PANEL_URL secret is missing. Staying in normal check mode.")
        return

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()

        # Load your saved login cookie so the bot stays signed in
        if PANEL_COOKIE:
            domain = PANEL_URL.split("//")[-1].split("/")[0]
            cookies = []
            for part in PANEL_COOKIE.split(";"):
                if "=" in part:
                    name, val = part.strip().split("=", 1)
                    cookies.append({"name": name, "value": val, "domain": domain, "path": "/"})
            if cookies:
                context.add_cookies(cookies)

        page = context.new_page()
        print(f"[PANEL] Opening {PANEL_URL}...")
        page.goto(PANEL_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(4000)

        # 1. Check if already in queue or starting
        if page_has_any(page, ["queue", "waiting in queue", "position", "starting"]):
            print("[QUEUE] Server is already in queue or starting. Waiting...")
        else:
            # 2. Try clicking the Start button
            start_btn = page.locator("button:has-text('Start'), a:has-text('Start')").first
            if start_btn.is_visible():
                print("[ACTION] Server offline — clicking Start...")
                start_btn.click()
                page.wait_for_timeout(4000)
            else:
                print("[NORMAL MODE] Start button not available right now. Will re-check next cycle.")
                browser.close()
                return

        # 3. Sense queue / startup progress and wait
        waited = 0
        while waited < MAX_QUEUE_WAIT_SEC:
            if is_server_online():
                print(f"[ONLINE] {SERVER_IP} is now ONLINE! Returning to normal mode.")
                browser.close()
                return

            if page_has_any(page, ["queue", "waiting", "position", "starting", "booting"]):
                print(f"[QUEUE/STARTING] Still waiting... ({waited}s / {MAX_QUEUE_WAIT_SEC}s)")
                time.sleep(CHECK_INTERVAL_SEC)
                waited += CHECK_INTERVAL_SEC
                page.reload(wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(3000)
            else:
                # Server stopped trying to start or failed
                print("[FALLBACK] Server is not starting anymore. Returning to normal mode.")
                break

        print("[NORMAL MODE] Cycle finished. Next 5-min run will check if the server can start.")
        browser.close()


def main():
    print(f"[CHECK] Checking {SERVER_IP}:{SERVER_PORT}...")
    if is_server_online():
        print("[NORMAL MODE] Server is ONLINE. Nothing to do.")
        return

    print("[OFFLINE] Server is offline! Switching to auto-start mode...")
    try_start_server()


if __name__ == "__main__":
    main()
                    
