import json
import os
import socket
import struct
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
        headers={"Content-Type": "application/json", "User-Agent": "AutoRestart/1.0"},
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

    if info is None:
        print("[STATUS] Server did not respond. Sending wake-up signal...")
        reply = wake_server()
        send_discord(
            f"<@{USER_ID}> **{MC_HOST}** was offline. Sent restart/wake-up signal!\n"
            f"> Server reply: `{reply}`\n"
            f"Open panel: {PANEL_URL}"
        )
        return

    motd = info["motd"]
    motd_lower = motd.lower()
    print(f"[STATUS] Players: {info['online']}/{info['max']} | MOTD: {motd}")

    starting_words = ("starting", "booting", "queue", "waking", "loading")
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

    if any(w in motd_lower for w in starting_words):
        print("[INFO] Server is already starting or in the queue.")
        if is_manual:
            send_discord(
                f"<@{USER_ID}> **{MC_HOST}** is already starting up right now (`{motd}`).\n"
                f"Open panel: {PANEL_URL}"
            )
    elif any(w in motd_lower for w in offline_words) or info["max"] == 0:
        print("[INFO] Server is sleeping/offline. Sending wake-up signal...")
        reply = wake_server(info["protocol"])
        send_discord(
            f"<@{USER_ID}> **{MC_HOST}** went to sleep. Sent restart/wake-up signal!\n"
            f"> Server reply: `{reply}`\n"
            f"Open panel: {PANEL_URL}"
        )
    else:
        print("[INFO] Server is online and running fine.")
        if is_manual:
            send_discord(
                f"<@{USER_ID}> Auto-Restart test OK! **{MC_HOST}** is **ONLINE** "
                f"({info['online']}/{info['max']} players).\n"
                f"Open panel: {PANEL_URL}"
            )


if __name__ == "__main__":
    main()
                    
