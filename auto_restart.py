import json
import os
import socket
import struct
import time
import urllib.request
import uuid

# ================= SETTINGS =================
MC_HOST = "Steller.mcsh.gg"
MC_PORT = 25565
BOT_NAME = "NodeWatcher"
USER_ID = "1429414056057634988"
PANEL_URL = "https://www.mcserverhost.com/servers/b9bc3d67-d37e-45d0-b3a7-d2aa5cf27dd0"
WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK", "")
# ============================================


def pack_varint(val):
    out = bytearray()
    if val < 0:
        val += 1 << 32
    while True:
        byte = val & 0x7F
        val >>= 7
        if val:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def unpack_varint(data, offset=0):
    num = 0
    for i in range(5):
        val = data[offset + i]
        num |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return num, offset + i + 1
    raise ValueError("VarInt too big")


def read_varint(sock):
    num = 0
    for i in range(5):
        b = sock.recv(1)
        if not b:
            raise EOFError("Connection closed")
        val = b[0]
        num |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return num
    raise ValueError("VarInt too big")


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("Connection closed")
        buf.extend(chunk)
    return bytes(buf)


def pack_string(text):
    b = text.encode("utf-8")
    return pack_varint(len(b)) + b


def pack_packet(packet_id, data=b""):
    body = pack_varint(packet_id) + data
    return pack_varint(len(body)) + body


def extract_text(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        parts = [obj.get("text", "")]
        for extra in obj.get("extra", []):
            parts.append(extract_text(extra))
        return "".join(parts)
    if isinstance(obj, list):
        return "".join(extract_text(x) for x in obj)
    return ""


def send_discord(message):
    if not WEBHOOK_URL:
        print("[WARN] DISCORD_WEBHOOK secret not found.")
        return
    payload = json.dumps({"content": message}).encode("utf-8")
    req = urllib.request.Request(
        WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "AutoRestart/2.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"[DISCORD] Sent HTTP {resp.status}")


def ping_server():
    try:
        with socket.create_connection((MC_HOST, MC_PORT), timeout=10) as sock:
            handshake = (
                pack_varint(769)
                + pack_string(MC_HOST)
                + struct.pack(">H", MC_PORT)
                + pack_varint(1)
            )
            sock.sendall(pack_packet(0x00, handshake))
            sock.sendall(pack_packet(0x00))

            length = read_varint(sock)
            packet = recv_exact(sock, length)
            pkt_id, pos = unpack_varint(packet, 0)
            if pkt_id != 0x00:
                return None

            str_len, pos = unpack_varint(packet, pos)
            raw_json = packet[pos : pos + str_len].decode("utf-8", errors="ignore")
            data = json.loads(raw_json)

            players = data.get("players", {})
            version = data.get("version", {})
            return {
                "motd": extract_text(data.get("description", "")).strip(),
                "online": players.get("online", 0),
                "max": players.get("max", 0),
                "protocol": version.get("protocol", 769) or 769,
            }
    except Exception as e:
        print(f"[PING FAILED] {e}")
        return None


def wake_server(protocol=769):
    reply = "Wake signal sent"
    try:
        with socket.create_connection((MC_HOST, MC_PORT), timeout=10) as sock:
            sock.settimeout(5)
            handshake = (
                pack_varint(protocol)
                + pack_string(MC_HOST)
                + struct.pack(">H", MC_PORT)
                + pack_varint(2)
            )
            sock.sendall(pack_packet(0x00, handshake))

            offline_uuid = uuid.uuid3(
                uuid.NAMESPACE_DNS, f"OfflinePlayer:{BOT_NAME}"
            ).bytes
            login_start = pack_string(BOT_NAME) + offline_uuid
            sock.sendall(pack_packet(0x00, login_start))

            try:
                length = read_varint(sock)
                packet = recv_exact(sock, length)
                pkt_id, pos = unpack_varint(packet, 0)
                if pkt_id == 0x00:
                    str_len, pos = unpack_varint(packet, pos)
                    raw = packet[pos : pos + str_len].decode("utf-8", errors="ignore")
                    try:
                        reply = extract_text(json.loads(raw)).strip() or reply
                    except Exception:
                        reply = raw.strip() or reply
            except Exception:
                pass
    except Exception as e:
        reply = f"Wake attempt error: {e}"
    print(f"[WAKE REPLY] {reply}")
    return reply


def main():
    is_manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    info = ping_server()

    # 1. Server did not respond at all -> Turn it ON
    if info is None:
        print("[OFFLINE] Server is off. Sending wake-up signal...")
        reply = wake_server()
        time.sleep(8)
        verify = ping_server()
        after_status = verify["motd"] if verify else "No response yet"
        send_discord(
            f"<@{USER_ID}> **{MC_HOST}** was **OFFLINE**. Sent signal to turn it ON!\n"
            f"> Wake reply: `{reply}`\n"
            f"> Status after 8s: `{after_status}`\n"
            f"Open panel: {PANEL_URL}"
        )
        return

    motd = info["motd"]
    motd_lower = motd.lower()
    online = info["online"]
    max_players = info["max"]
    print(f"[STATUS] Players: {online}/{max_players} | MOTD: {motd}")

    starting_words = (
        "starting",
        "restarting",
        "booting",
        "queue",
        "waking",
        "loading",
        "saving",
    )
    offline_words = (
        "offline",
        "sleeping",
        "asleep",
        "stopped",
        "hibernat",
        "join to start",
        "powered off",
        "turn on",
    )

    # 2. Server is already starting or restarting -> Just wait
    if any(w in motd_lower for w in starting_words):
        print("[WAIT] Server is already starting/restarting. Waiting until next check...")
        if is_manual:
            send_discord(
                f"<@{USER_ID}> **{MC_HOST}** is already starting/restarting (`{motd}`). Waiting.\n"
                f"Open panel: {PANEL_URL}"
            )
        return

    # 3. Server is sleeping / powered off -> Turn it ON
    if any(w in motd_lower for w in offline_words) or max_players == 0:
        print("[SLEEPING] Server is off/sleeping. Turning it ON...")
        reply = wake_server(info["protocol"])
        time.sleep(8)
        verify = ping_server()
        after_status = verify["motd"] if verify else "Starting..."
        send_discord(
            f"<@{USER_ID}> **{MC_HOST}** went to sleep. Turning it back **ON**!\n"
            f"> Wake reply: `{reply}`\n"
            f"> Status after 8s: `{after_status}`\n"
            f"Open panel: {PANEL_URL}"
        )
        return

    # 4. Players are online -> Stand by until everyone leaves
    if online > 0:
        print(f"[STANDBY] {online} player(s) online. Waiting until everyone leaves...")
        if is_manual:
            send_discord(
                f"<@{USER_ID}> **{MC_HOST}** has **{online}/{max_players}** player(s) online. Standing by until they leave.\n"
                f"Open panel: {PANEL_URL}"
            )
        return

    # 5. Server is ON and empty -> Keep watching
    print("[WATCHING] Server is ON (0 players). Standing by...")
    if is_manual:
        send_discord(
            f"<@{USER_ID}> Watch check OK! **{MC_HOST}** is **ONLINE** (0/{max_players} players).\n"
            f"Open panel: {PANEL_URL}"
        )


if __name__ == "__main__":
    main()
        
