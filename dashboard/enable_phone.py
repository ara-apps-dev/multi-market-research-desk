"""Authorize this Mac's Tailscale login to open the dashboard privately."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

from dashboard.tailnet_access import CONFIG, PrivateAccess

APP_CLI = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
TARGET = "http://127.0.0.1:8765"


def main():
    executable = str(APP_CLI) if APP_CLI.is_file() else shutil.which("tailscale")
    if not executable:
        raise SystemExit("Tailscale belum terpasang di Mac.")
    env = {**os.environ, "TAILSCALE_BE_CLI": "1"}

    def run(*args):
        return subprocess.run([executable, *args], text=True,
                              capture_output=True, env=env, timeout=25, check=False)

    def inspect(*args):
        outcome = run(*args)
        if outcome.returncode:
            raise SystemExit("Buka Tailscale dan sambungkan Mac ke akunmu terlebih dahulu.")
        return json.loads(outcome.stdout) if outcome.stdout.strip() else {}

    status = inspect("status", "--json")
    if status.get("BackendState") != "Running":
        raise SystemExit("Mac belum tersambung ke Tailscale. Selesaikan login dan izin VPN di aplikasi.")
    node = status["Self"]
    profile = status["User"][str(node["UserID"])]
    policy = PrivateAccess(node["DNSName"].rstrip("."), profile["LoginName"])
    origin = f"https://{policy.hostname}"
    with urllib.request.urlopen(f"{TARGET}/api/runtime", timeout=5) as response:
        if response.status != 200:
            raise SystemExit("Dashboard lokal belum aktif.")

    config = inspect("serve", "status", "--json") or {}
    if any((config.get("AllowFunnel") or {}).values()):
        raise SystemExit("Konfigurasi Funnel sudah ada. Tinjau sebelum mengaktifkan Serve.")
    web = config.get("Web") or {}
    route = (web.get(f"{policy.hostname}:443") or {}).get("Handlers", {}).get("/", {})
    if route and route.get("Proxy") != TARGET:
        raise SystemExit("Alamat HTTPS ini sudah dipakai layanan lain. Serve tidak diubah.")
    if not route:
        if (config.get("TCP") or {}).get("443") or web.get(f"{policy.hostname}:443"):
            raise SystemExit("Port HTTPS Tailscale sudah dipakai. Serve tidak diubah.")
        result = run("serve", "--bg", TARGET)
        if result.returncode:
            # The official CLI can return a consent URL for HTTPS. Display only
            # that URL if present, never the status JSON or account identity.
            for line in (result.stdout + "\n" + result.stderr).splitlines():
                line = line.strip()
                if line.startswith("https://login.tailscale.com/"):
                    print(line)
            raise SystemExit("Serve belum aktif. Selesaikan izin HTTPS di Tailscale bila diminta.")
    config = inspect("serve", "status", "--json") or {}
    route = ((config.get("Web") or {}).get(f"{policy.hostname}:443") or {}).get("Handlers", {}).get("/", {})
    if route.get("Proxy") != TARGET or any((config.get("AllowFunnel") or {}).values()):
        raise SystemExit("Rute privat belum terverifikasi. Akses dashboard tetap lokal.")

    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG.parent,
                                     prefix=".tailnet-", delete=False) as handle:
        json.dump(asdict(policy), handle)
        pending = handle.name
    os.replace(pending, CONFIG)
    try:
        with urllib.request.urlopen(origin + "/api/runtime", timeout=10) as response:
            response.read()
    except OSError:
        print(f"Rute privat dikonfigurasi: {origin}/")
        print("Akses HTTPS belum terverifikasi dari Mac. Cek dari iPhone yang terhubung.")
        return 1
    print(f"Buka di iPhone: {origin}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
