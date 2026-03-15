#!/usr/bin/env python3
"""
Minecraft Port Scanner
Analizza le porte aperte di un server Minecraft e identifica i servizi attivi.
"""

import socket
import threading
import argparse
import struct
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime


# Porte note di Minecraft e relativi servizi
MINECRAFT_PORTS = {
    25565: {"name": "Minecraft Java Edition",    "proto": "TCP", "default": True},
    25566: {"name": "Minecraft Java (alt)",       "proto": "TCP", "default": False},
    25567: {"name": "Minecraft Java (alt)",       "proto": "TCP", "default": False},
    19132: {"name": "Minecraft Bedrock",          "proto": "UDP", "default": True},
    19133: {"name": "Minecraft Bedrock (alt)",    "proto": "UDP", "default": False},
    25575: {"name": "RCON (remote console)",      "proto": "TCP", "default": True},
    8123:  {"name": "Dynmap web",                 "proto": "TCP", "default": True},
    4242:  {"name": "BlueMap web",                "proto": "TCP", "default": False},
    25580: {"name": "BungeeCord / Velocity",      "proto": "TCP", "default": True},
    25581: {"name": "BungeeCord node 2",          "proto": "TCP", "default": False},
    25582: {"name": "BungeeCord node 3",          "proto": "TCP", "default": False},
    9000:  {"name": "CoreProtect / web plugin",   "proto": "TCP", "default": False},
}

COLORS = {
    "green":  "\033[92m",
    "red":    "\033[91m",
    "yellow": "\033[93m",
    "cyan":   "\033[96m",
    "bold":   "\033[1m",
    "reset":  "\033[0m",
}


def c(text, color):
    return f"{COLORS[color]}{text}{COLORS['reset']}"


# ─────────────────────────────────────────────
# Scansione TCP
# ─────────────────────────────────────────────

def scan_tcp(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


# ─────────────────────────────────────────────
# Scansione UDP (best-effort)
# ─────────────────────────────────────────────

def scan_udp(host: str, port: int, timeout: float = 2.0) -> bool:
    """
    Per UDP non c'è una vera "connessione". Invia un pacchetto di ping
    Bedrock e verifica se arriva una risposta.
    """
    # Pacchetto Unconnected Ping di RakNet (usato da Bedrock)
    ping_id = int(datetime.now().timestamp() * 1000) & 0xFFFFFFFFFFFFFFFF
    magic = b"\x00\xff\xff\x00\xfe\xfe\xfe\xfe\xfd\xfd\xfd\xfd\x12\x34\x56\x78"
    packet = struct.pack(">B", 0x01) + struct.pack(">Q", ping_id) + magic

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(packet, (host, port))
        data, _ = sock.recvfrom(1024)
        return len(data) > 0
    except (socket.timeout, OSError):
        return False
    finally:
        sock.close()


# ─────────────────────────────────────────────
# Ping Minecraft Java (status packet 1.7+)
# ─────────────────────────────────────────────

def minecraft_java_ping(host: str, port: int, timeout: float = 3.0) -> dict | None:
    """
    Esegue un vero handshake Minecraft e restituisce le info del server
    (versione, players online, MOTD).
    """
    try:
        sock = socket.create_connection((host, port), timeout=timeout)

        def pack_varint(val):
            result = b""
            while True:
                byte = val & 0x7F
                val >>= 7
                if val:
                    byte |= 0x80
                result += bytes([byte])
                if not val:
                    break
            return result

        def send_packet(packet_id, data=b""):
            payload = pack_varint(packet_id) + data
            sock.sendall(pack_varint(len(payload)) + payload)

        def read_varint():
            value, shift = 0, 0
            while True:
                b = sock.recv(1)[0]
                value |= (b & 0x7F) << shift
                if not (b & 0x80):
                    return value
                shift += 7

        # Handshake
        host_bytes = host.encode("utf-8")
        data = (
            pack_varint(-1)           # protocol version (-1 = status)
            + pack_varint(len(host_bytes))
            + host_bytes
            + struct.pack(">H", port)
            + pack_varint(1)          # next state: status
        )
        send_packet(0x00, data)
        send_packet(0x00)             # status request

        # Leggi la risposta
        read_varint()  # packet length
        read_varint()  # packet id
        str_len = read_varint()
        raw = b""
        while len(raw) < str_len:
            raw += sock.recv(str_len - len(raw))

        sock.close()
        info = json.loads(raw.decode("utf-8"))
        return info
    except Exception:
        return None


# ─────────────────────────────────────────────
# Scansione range di porte personalizzato
# ─────────────────────────────────────────────

def scan_port_range(host: str, start: int, end: int, timeout: float, threads: int) -> list[int]:
    open_ports = []
    lock = threading.Lock()

    def check(port):
        if scan_tcp(host, port, timeout):
            with lock:
                open_ports.append(port)

    with ThreadPoolExecutor(max_workers=threads) as ex:
        futures = {ex.submit(check, p): p for p in range(start, end + 1)}
        for f in as_completed(futures):
            pass  # risultati raccolti tramite lock

    return sorted(open_ports)


# ─────────────────────────────────────────────
# Report
# ─────────────────────────────────────────────

def print_header(host: str):
    print()
    print(c("═" * 60, "cyan"))
    print(c("  ⛏  Minecraft Port Scanner", "bold"))
    print(c(f"     Target: {host}", "cyan"))
    print(c(f"     Data:   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", "cyan"))
    print(c("═" * 60, "cyan"))
    print()


def print_result(port, service_name, proto, open_, extra=""):
    status = c("APERTA ✓", "green") if open_ else c("chiusa  ✗", "red")
    line = f"  {proto:3}  {port:5}  {status}  {service_name}"
    if extra:
        line += f"  {c(extra, 'yellow')}"
    print(line)


def run_scan(host: str, ports: list[int] | None = None,
             scan_range: tuple[int, int] | None = None,
             timeout: float = 2.0, threads: int = 50,
             deep: bool = False):

    print_header(host)

    results = {}

    # 1. Porte Minecraft note
    target_ports = ports or list(MINECRAFT_PORTS.keys())
    print(c("  Scansione porte Minecraft note...", "bold"))
    print(c("  " + "─" * 56, "cyan"))
    print(f"  {'PROT':3}  {'PORTA':5}  {'STATO':10}  SERVIZIO")
    print(c("  " + "─" * 56, "cyan"))

    def check_known(port):
        info = MINECRAFT_PORTS[port]
        proto = info["proto"]
        if proto == "TCP":
            open_ = scan_tcp(host, port, timeout)
        else:
            open_ = scan_udp(host, port, timeout)
        extra = ""
        if open_ and proto == "TCP" and deep:
            mc_info = minecraft_java_ping(host, port, timeout + 1)
            if mc_info:
                try:
                    v = mc_info["version"]["name"]
                    online = mc_info["players"]["online"]
                    mx = mc_info["players"]["max"]
                    extra = f"v{v} | {online}/{mx} players"
                except Exception:
                    pass
        return port, info["name"], proto, open_, extra

    with ThreadPoolExecutor(max_workers=threads) as ex:
        futs = {ex.submit(check_known, p): p for p in target_ports}
        res_list = []
        for f in as_completed(futs):
            res_list.append(f.result())

    for port, name, proto, open_, extra in sorted(res_list):
        print_result(port, name, proto, open_, extra)
        results[port] = {"open": open_, "service": name, "proto": proto}

    open_known = [p for p, r in results.items() if r["open"]]

    # 2. Range personalizzato
    if scan_range:
        start, end = scan_range
        print()
        print(c(f"\n  Scansione range TCP {start}-{end}...", "bold"))
        range_open = scan_port_range(host, start, end, timeout, threads)
        # Escludi porte già scansionate
        new_ports = [p for p in range_open if p not in results]
        if new_ports:
            print(c("  Porte TCP aperte extra:", "yellow"))
            for p in new_ports:
                print(f"    {c(str(p), 'green')}  (servizio sconosciuto)")
        else:
            print(c("  Nessuna porta extra trovata nel range.", "cyan"))

    # Riepilogo
    print()
    print(c("═" * 60, "cyan"))
    if open_known:
        print(c(f"  RISULTATO: {len(open_known)} porta/e aperta/e", "green"))
        for p in open_known:
            svc = results[p]["service"]
            print(f"    → {c(str(p), 'green')}  {svc}")
    else:
        print(c("  RISULTATO: nessuna porta aperta trovata.", "yellow"))
        print(c("  Suggerimenti:", "cyan"))
        print("    • Verifica che l'host sia raggiungibile (ping)")
        print("    • Il server potrebbe usare porte non standard (es. 25566)")
        print("    • Il firewall potrebbe bloccare le connessioni")
    print(c("═" * 60, "cyan"))
    print()


# ─────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Minecraft Port Scanner — analizza le porte di un server Minecraft"
    )
    parser.add_argument("host", help="IP o hostname del server (es. play.esempio.com)")
    parser.add_argument(
        "--ports", "-p", nargs="+", type=int, default=None,
        help="Porte specifiche da scansionare (default: tutte le porte Minecraft note)"
    )
    parser.add_argument(
        "--range", "-r", nargs=2, type=int, metavar=("START", "END"), default=None,
        help="Range di porte TCP da scansionare (es. --range 25560 25590)"
    )
    parser.add_argument(
        "--timeout", "-t", type=float, default=2.0,
        help="Timeout per ogni connessione in secondi (default: 2.0)"
    )
    parser.add_argument(
        "--threads", "-T", type=int, default=50,
        help="Numero di thread paralleli (default: 50)"
    )
    parser.add_argument(
        "--deep", "-d", action="store_true",
        help="Esegui ping Minecraft completo sulle porte aperte (versione, players)"
    )

    args = parser.parse_args()

    run_scan(
        host=args.host,
        ports=args.ports,
        scan_range=tuple(args.range) if args.range else None,
        timeout=args.timeout,
        threads=args.threads,
        deep=args.deep,
    )


if __name__ == "__main__":
    main()
