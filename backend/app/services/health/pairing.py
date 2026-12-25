"""One dedicated ESP32 identity per account. Normal device keys stay write-only."""

import hashlib
import hmac
import ipaddress
import os
import socket

import sqlalchemy as sa
from fastapi import HTTPException

from app.core.config import settings
from app.models import Device, UserDevice

PRIVATE_NETWORKS = tuple(
    ipaddress.ip_network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def lan_ip():
    if address := os.getenv("BAIZE_LAN_IP"):
        return address
    # Direct Uvicorn may be routed through a VPN. Prefer a local IPv4 over its virtual gateway.
    candidates = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 80))
            candidates.append(route.getsockname()[0])
    except OSError:
        pass
    try:
        candidates.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    private = [
        ip for ip in candidates if any(ipaddress.ip_address(ip) in net for net in PRIVATE_NETWORKS)
    ]
    return next(
        (ip for ip in private if not ip.endswith(".1")), private[0] if private else "127.0.0.1"
    )


async def ensure_demo_pair(db, uid, request):
    # Called under the same owner lock and transaction as seed or pairing-info.
    device_id = "baize-demo-esp32-" + uid
    device = await db.scalar(sa.select(Device).filter_by(device_id=device_id))
    if device is None:
        device = Device(device_id=device_id, name="白泽演示手表", default_user_id=uid)
        db.add(device)
        await db.flush()
    owners = set(await db.scalars(sa.select(UserDevice.user_id).filter_by(device_id=device.id)))
    if device.deleted_at or owners - {uid} or device.default_user_id not in (None, uid):
        raise HTTPException(409, "演示设备归属冲突")
    if not owners:
        device.default_user_id = uid
        db.add(UserDevice(user_id=uid, device_id=device.id))
    secret = os.getenv("DEVICE_SERVICE_KEY") or settings.jwt_secret
    key = hmac.digest(secret.encode(), f"baize:watch:v1:{device.id}:{uid}".encode(), "sha256").hex()
    device.device_key_hash = hashlib.sha256(key.encode()).hexdigest()
    ip = lan_ip()
    server = request.scope.get("server")
    port = (server and server[1]) or request.url.port or 8000
    return {
        "device_id": device_id,
        "device_key": key,
        "server_ip": ip,
        "port": port,
        "server_url": f"http://{ip}:{port}",
        "headers": {"X-Device-Id": device_id, "X-Device-Key": key},
    }
