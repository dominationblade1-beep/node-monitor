import json
import socket
import struct
import subprocess
import time
import uuid

# ================= SETTINGS =================
MC_HOST = "Steller.mcsh.gg"
MC_PORT = 25565
PROTOCOL_VERSION = 774  # Minecraft 1.21.11
BOT_NAME = "NodeWatcher"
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


def resolve_target(host, default_port):
    try:
        out = subprocess.check_output(
            ["dig", "+short", "SRV", f"_minecraft._tcp.{host}"],
            text=True,
            timeout=5,
        ).strip()
        if out:
            records = []
            for line in out.splitlines():
                parts = line.split()
                if len(parts) == 4:
                    prio, weight, port, target = parts
                    records.append((int(prio), int(port), target.rstrip(".")))
            if records:
                records.sort(key=lambda x: x[0])
                _, port, target = records[0]
                print(f"[SRV] {host} -> {target}:{port}")
                return target, port
    except Exception as e:
        print(f"[SRV SKIP] {e}")
    return host, default_port


def ping_server(target_host, target_port):
    try:
        with socket.create_connection((target_host, target_port), timeout=10) as sock:
            handshake = (
                pack_varint(PROTOCOL_VERSION)
                + pack_string(MC_HOST)
                + struct.pack(">H", target_port)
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
            proto = version.get("protocol", PROTOCOL_VERSION)
            return {
                "motd": extract_text(data.get("description", "")).strip(),
                "version_name": str(version.get("name", "")).strip(),
                "online": players.get("online", 0),
                "max": players.get("max", 0),
                "protocol": proto if isinstance(proto, int) and proto > 0 else PROTOCOL_VERSION,
            }
    except Exception as e:
        print(f"[PING FAILED] {e}")
        return None


def wake_server(target_host, target_port, protocol=PROTOCOL_VERSION):
    reply = "Wake signal sent"
    try:
        with socket.create_connection((target_host, target_port), timeout=10) as sock:
            sock.settimeout(6)
            handshake = (
                pack_varint(protocol)
                + pack_string(MC_HOST)
                + struct.pack(">H", target_port)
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
                else:
                    reply = f"Server accepted login handshake (packet 0x{pkt_id:02x})"
            except Exception:
                pass
    except Exception as e:
        reply = f"Wake attempt error: {e}"
    print(f"[WAKE REPLY | proto {protocol}] {reply}")
    return reply


def classify_status(info):
    if info is None:
        return "offline"

    combined = f"{info['motd']} {info['version_name']}".lower()
    starting_words = (
        "starting",
        "restarting",
        "booting",
        "queue",
        "waking",
        "loading",
        "saving",
        "initializing",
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
        "unavailable",
    )

    if any(w in combined for w in starting_words):
        return "starting"
    if any(w in combined for w in offline_words) or info["max"] == 0:
        return "sleeping"
    if info["online"] > 0:
        return "players_online"
    return "online_empty"


def wake_and_verify(target_host, target_port, initial_proto):
    # Attempt 1: server-reported protocol (or 774)
    wake_server(target_host, target_port, initial_proto)
    time.sleep(10)

    check1 = ping_server(target_host, target_port)
    state1 = classify_status(check1)
    print(f"[VERIFY 1] State: {state1} | Info: {check1}")

    if state1 in ("starting", "players_online", "online_empty"):
        print("[SUCCESS] Server is booting or online.")
        return

    # Attempt 2: force Minecraft 1.21.11 protocol (774)
    print("[RETRY] Still sleeping/offline. Sending second wake signal (proto 774)...")
    wake_server(target_host, target_port, PROTOCOL_VERSION)
    time.sleep(10)

    check2 = ping_server(target_host, target_port)
    state2 = classify_status(check2)
    print(f"[VERIFY 2] State: {state2} | Info: {check2}")


def main():
    target_host, target_port = resolve_target(MC_HOST, MC_PORT)
    info = ping_server(target_host, target_port)
    state = classify_status(info)
    print(f"[STATUS] State: {state} | Info: {info}")

    if state in ("offline", "sleeping"):
        proto = info["protocol"] if info else PROTOCOL_VERSION
        wake_and_verify(target_host, target_port, proto)
    elif state == "starting":
        print("[WAIT] Server is already starting/restarting.")
    elif state == "players_online":
        print(f"[STANDBY] {info['online']}/{info['max']} player(s) online.")
    else:
        print(f"[WATCHING] Server is ONLINE (0/{info['max']} players).")


if __name__ == "__main__":
    main()
    
