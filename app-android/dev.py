"""Start the BaiZe backend for an Android emulator or a phone on the same hotspot."""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener
import venv


ANDROID = Path(__file__).resolve().parent
ROOT = ANDROID.parent
BACKEND = ROOT / "backend"
REQUIREMENTS = BACKEND / "requirements.txt"
DEV_ENV = ANDROID / ".venv"
DIRECT_HTTP = build_opener(ProxyHandler({}))
LOCAL_NETWORKS = tuple(ipaddress.IPv4Network(block) for block in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


def hotspot_ip(value):
    candidates = []
    if value == "auto" and os.name == "nt":
        query = (
            "Get-NetIPConfiguration | Where-Object { $_.NetAdapter.HardwareInterface "
            "-and $_.NetAdapter.Status -eq 'Up' -and $_.IPv4DefaultGateway } | "
            "Sort-Object { $_.NetAdapter.NdisPhysicalMedium -ne 9 } | "
            "ForEach-Object { $_.IPv4Address.IPAddress }"
        )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", query],
                capture_output=True, text=True, check=True, timeout=20,
            )
            candidates = result.stdout.split()
        except (OSError, subprocess.SubprocessError):
            candidates = []
    if value == "auto" and not candidates:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect(("192.0.2.1", 80))
                candidates = [route.getsockname()[0]]
        except OSError:
            candidates = []
        try:
            addresses = socket.gethostbyname_ex(socket.gethostname())[2]
            candidates.extend(sorted(addresses, key=lambda ip: ip.endswith(".1")))
        except OSError:
            pass
    elif value != "auto":
        candidates = [value]

    for candidate in candidates:
        try:
            address = ipaddress.IPv4Address(candidate)
        except ipaddress.AddressValueError:
            continue
        if any(address in network for network in LOCAL_NETWORKS):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as local:
                try:
                    local.bind((str(address), 0))
                    return str(address)
                except OSError:
                    continue
    raise RuntimeError("Connect this computer to the hotspot, then retry or pass --hotspot <computer IPv4>.")


def check_backend(address):
    url = urlsplit(address.rstrip("/").removesuffix("/api/v1"))
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Use a backend address such as http://192.168.43.4:8000.")
    base = url.geturl().rstrip("/")
    with DIRECT_HTTP.open(base + "/health", timeout=4) as response:
        if json.load(response).get("status") != "ok":
            raise RuntimeError("The health endpoint did not report status=ok.")
    try:
        with DIRECT_HTTP.open(base + "/api/v1/stars", timeout=4):
            raise RuntimeError("The starfield endpoint did not require login.")
    except HTTPError as error:
        if error.code != 401:
            raise
        if json.load(error).get("code") != 401:
            raise RuntimeError("The endpoint returned a different authentication response than BaiZe.") from error
    return base


def prepare_backend():
    python = DEV_ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print("Creating the backend development environment...", flush=True)
        venv.create(DEV_ENV, with_pip=True)

    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    stamp = DEV_ENV / "requirements.sha256"
    if not stamp.exists() or stamp.read_text(encoding="ascii") != digest:
        subprocess.run([str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)], check=True)
        stamp.write_text(digest, encoding="ascii")

    key_file = DEV_ENV / "server-keys.local"
    if not key_file.exists():
        keys = {key: secrets.token_urlsafe(32) for key in (
            "JWT_SECRET", "DEVICE_SERVICE_KEY", "DEVICE_PROVISION_KEY",
        )}
        key_file.write_text(json.dumps(keys), encoding="ascii")
    env = os.environ | json.loads(key_file.read_text(encoding="ascii")) | {
        "DATABASE_URL": f"sqlite+aiosqlite:///{(DEV_ENV / 'baize-dev.db').as_posix()}",
        "AUTO_CREATE_TABLES": "false",
        "ACTION_SEED_DIR": str(ROOT / "ai-workflows" / "seeds" / "actions"),
    }
    if os.name == 'nt' and not env.get('BAIZE_FILM_KEY'):
        try:
            import win32cred
            credential = win32cred.CredRead('BaiZe/Film/KKSJ', win32cred.CRED_TYPE_GENERIC)
            env['BAIZE_FILM_KEY'] = credential['CredentialBlob'].decode('utf-16-le')
        except (ImportError, OSError, UnicodeError):
            print('Film AI not configured. Local editing remains available.', flush=True)
    subprocess.run([str(python), "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)
    return python, env


def serve(host, port, phone_ip):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
        except OSError as error:
            raise RuntimeError(f"Port {port} is occupied. Stop the other server or pass --port <number>.") from error

    python, env = prepare_backend()
    if phone_ip:
        env["BAIZE_LAN_IP"] = phone_ip
    process = subprocess.Popen(
        [str(python), "-m", "uvicorn", "app.main:app", "--host", host, "--port", str(port)],
        cwd=BACKEND, env=env,
    )
    try:
        deadline = time.monotonic() + 25
        while process.poll() is None and time.monotonic() < deadline:
            try:
                check_backend(f"http://127.0.0.1:{port}")
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("The backend did not start. Check the log above.")

        print(f"\nLocal browser: http://127.0.0.1:{port}/demo/watch-stage", flush=True)
        print(f"Android emulator: http://10.0.2.2:{port}", flush=True)
        if phone_ip:
            check_backend(f"http://{phone_ip}:{port}")
            print(f"LAN device: http://{phone_ip}:{port}/demo/watch-stage", flush=True)
        print("Open BaiZe > Backend address. Keep this terminal open. Ctrl+C stops the backend.", flush=True)
        return process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--hotspot", metavar="IP", nargs="?", const="auto", help="also serve phones on the same hotspot")
    modes.add_argument("--check", metavar="URL", help="check an existing backend without starting a server")
    modes.add_argument("--host", choices=["127.0.0.1", "0.0.0.0"], help="use 0.0.0.0 for LAN hardware")
    parser.add_argument("--port", type=int, default=8000, help="local backend port (default: 8000)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        if args.check:
            base = check_backend(args.check)
            print(f"BaiZe connection OK: {base}/api/v1/")
            return 0
        phone_ip = hotspot_ip(args.hotspot) if args.hotspot else None
        host = args.host or ("0.0.0.0" if phone_ip else "127.0.0.1")
        if host == "0.0.0.0" and not phone_ip:
            phone_ip = hotspot_ip("auto")
        return serve(host, args.port, phone_ip)
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"BaiZe: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
