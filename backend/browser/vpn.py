from __future__ import annotations

import asyncio
import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import DATA_DIR, ensure_data_dirs

_VPN_ADAPTER_PATTERN = re.compile(
    r"(wireguard|mullvad|proton|nord|surfshark|expressvpn|openvpn|ivpn|wintun|tap-windows|cisco|fortinet|pia)",
    re.IGNORECASE,
)


class VPNKillSwitchBlockedError(PermissionError):
    """Raised when VPN Kill-Switch is ON and no real VPN/proxy tunnel is verified active."""


def _is_tcp_open(host: str, port: int, timeout: float = 0.06) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_system_vpn_adapters() -> list[str]:
    """Detects active third-party VPN tunnel adapters on Windows (WireGuard, Mullvad, Proton, etc.)."""
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | "
                "Select-Object Name, InterfaceDescription | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        raw = json.loads(proc.stdout)
        items = raw if isinstance(raw, list) else [raw]
        matched: list[str] = []
        for item in items:
            name = str(item.get("Name") or "")
            desc = str(item.get("InterfaceDescription") or "")
            # Exclude bare Tailscale mesh adapter here (handled specifically via ExitNodeStatus)
            if "tailscale" in name.lower() or "tailscale" in desc.lower():
                continue
            if _VPN_ADAPTER_PATTERN.search(name) or _VPN_ADAPTER_PATTERN.search(desc):
                matched.append(desc or name)
        return matched
    except Exception:
        return []


def _get_tailscale_info() -> dict[str, Any]:
    ts_bin = shutil.which("tailscale")
    if not ts_bin:
        return {"installed": False, "running": False, "active_exit_node": None, "exit_nodes": []}
    try:
        proc = subprocess.run(
            [ts_bin, "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"installed": True, "running": False, "active_exit_node": None, "exit_nodes": []}
        data = json.loads(proc.stdout)
        running = data.get("BackendState") == "Running"
        active_exit = None
        ex_status = data.get("ExitNodeStatus")
        if isinstance(ex_status, dict) and ex_status.get("Online"):
            ips = ex_status.get("TailscaleIPs") or []
            active_exit = ips[0].split("/")[0] if ips else str(ex_status.get("ID") or "Active")

        exit_nodes: list[dict[str, Any]] = []
        for peer in (data.get("Peer") or {}).values():
            if not isinstance(peer, dict) or not peer.get("ExitNodeOption"):
                continue
            ips = peer.get("TailscaleIPs") or []
            ip = ips[0] if ips else ""
            loc = peer.get("Location") or {}
            exit_nodes.append(
                {
                    "id": peer.get("ID") or ip,
                    "ip": ip,
                    "name": peer.get("HostName") or peer.get("DNSName") or ip,
                    "country": loc.get("Country") or "",
                    "city": loc.get("City") or "",
                    "online": bool(peer.get("Online", False)),
                    "active": bool(peer.get("ExitNode", False)),
                }
            )
        return {
            "installed": True,
            "running": running,
            "active_exit_node": active_exit,
            "exit_nodes": exit_nodes,
        }
    except Exception:
        return {"installed": True, "running": False, "active_exit_node": None, "exit_nodes": []}


class VPNManager:
    """
    Manages real VPN / proxy routing for Penelope's in-app Private Browser:
    - Built-in open-source Tor Expert Bundle (1-click Connect / Disconnect / Switch IP)
    - System VPN detection (WireGuard, Mullvad, ProtonVPN, NordVPN, OpenVPN)
    - Tailscale Exit Node switching
    - Per-app SOCKS5 / HTTP(S) VPN proxy
    - Live Exit IP verification & strict Kill-Switch
    """

    def __init__(self) -> None:
        self._tor_proc: subprocess.Popen[Any] | None = None
        self._sys_cache: tuple[float, list[str], dict[str, Any]] | None = None
        self._tor_check_cache: tuple[float, bool] | None = None
        atexit.register(self._cleanup_tor_sync)

    @property
    def tor_dir(self) -> Path:
        return DATA_DIR / "tor"

    @property
    def tor_exe(self) -> Path:
        return self.tor_dir / "tor" / "tor.exe"

    @property
    def tor_runtime_dir(self) -> Path:
        return self.tor_dir / "runtime"

    def _cleanup_tor_sync(self) -> None:
        if self._tor_proc and self._tor_proc.poll() is None:
            try:
                self._tor_proc.terminate()
                self._tor_proc.wait(timeout=4)
            except Exception:
                try:
                    self._tor_proc.kill()
                except Exception:
                    pass
        self._tor_proc = None

    def is_tor_installed(self) -> bool:
        return self.tor_exe.exists()

    def is_tor_running(self, *, force: bool = False) -> bool:
        if self._tor_proc and self._tor_proc.poll() is None:
            return True
        now = time.monotonic()
        if not force and self._tor_check_cache and (now - self._tor_check_cache[0]) < 15.0:
            return self._tor_check_cache[1]
        running = _is_tcp_open("127.0.0.1", 9050) or _is_tcp_open("127.0.0.1", 9150)
        self._tor_check_cache = (now, running)
        return running

    async def start_builtin_tor(self) -> None:
        """Starts Penelope's local open-source Tor daemon and waits for 100% bootstrap."""
        self._tor_check_cache = None
        if _is_tcp_open("127.0.0.1", 9050) or _is_tcp_open("127.0.0.1", 9150):
            return
        if not self.tor_exe.exists():
            raise RuntimeError(
                "Built-in Tor binary not found in data/tor/tor/tor.exe."
            )

        ensure_data_dirs()
        self.tor_runtime_dir.mkdir(parents=True, exist_ok=True)
        torrc_path = self.tor_dir / "torrc"
        geoip = self.tor_dir / "data" / "geoip"
        geoip6 = self.tor_dir / "data" / "geoip6"
        log_path = self.tor_dir / "tor.log"

        lines = [
            "SocksPort 127.0.0.1:9050",
            "ControlPort 127.0.0.1:9051",
            "CookieAuthentication 1",
            f"DataDirectory {self.tor_runtime_dir}",
            f"Log notice file {log_path}",
        ]
        if geoip.exists():
            lines.append(f"GeoIPFile {geoip}")
        if geoip6.exists():
            lines.append(f"GeoIPv6File {geoip6}")
        torrc_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        if log_path.exists():
            try:
                log_path.unlink()
            except OSError:
                pass

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self._tor_proc = subprocess.Popen(
            [str(self.tor_exe), "-f", str(torrc_path)],
            cwd=str(self.tor_exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

        # Wait up to 45s for Tor to reach Bootstrapped 100%
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            if self._tor_proc.poll() is not None:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-400:] if log_path.exists() else ""
                raise RuntimeError(f"Tor exited prematurely. {tail}")
            if log_path.exists():
                txt = log_path.read_text(encoding="utf-8", errors="replace")
                if "Bootstrapped 100%" in txt and _is_tcp_open("127.0.0.1", 9050):
                    return
            await asyncio.sleep(0.5)

        if not _is_tcp_open("127.0.0.1", 9050):
            raise RuntimeError("Timed out waiting for built-in Tor to bootstrap.")

    async def stop_builtin_tor(self) -> None:
        self._tor_check_cache = None
        await asyncio.to_thread(self._cleanup_tor_sync)

    async def new_tor_identity(self) -> None:
        """Signals Tor ControlPort (NEWNYM) to build a fresh circuit and switch Exit IP."""
        cookie_path = self.tor_runtime_dir / "control_auth_cookie"
        if not cookie_path.exists() or not _is_tcp_open("127.0.0.1", 9051):
            raise RuntimeError("Built-in Tor ControlPort is not active. Connect Built-in Tor first.")

        def _signal() -> None:
            cookie_hex = cookie_path.read_bytes().hex()
            with socket.create_connection(("127.0.0.1", 9051), timeout=5.0) as sock:
                sock.sendall(f"AUTHENTICATE {cookie_hex}\r\n".encode("ascii"))
                resp1 = sock.recv(512).decode("ascii", errors="replace")
                if not resp1.startswith("250"):
                    raise RuntimeError(f"Tor ControlPort auth failed: {resp1.strip()}")
                sock.sendall(b"SIGNAL NEWNYM\r\nQUIT\r\n")
                resp2 = sock.recv(512).decode("ascii", errors="replace")
                if not resp2.startswith("250"):
                    raise RuntimeError(f"Tor NEWNYM failed: {resp2.strip()}")

        await asyncio.to_thread(_signal)
        await asyncio.sleep(1.2)

    def resolve_proxy(self, settings: dict[str, Any]) -> tuple[str | None, str | None]:
        """Returns (proxy_url, error_message) for the active VPN mode."""
        mode = str(settings.get("vpn_mode") or "system").lower()
        if mode == "tor":
            if _is_tcp_open("127.0.0.1", 9050):
                return "socks5h://127.0.0.1:9050", None
            if _is_tcp_open("127.0.0.1", 9150):
                return "socks5h://127.0.0.1:9150", None
            return (
                None,
                "Tor SOCKS5 proxy not detected on 127.0.0.1:9050 (or 9150). Start Tor or Tor Browser to route via Tor.",
            )

        if mode == "proxy":
            raw = str(settings.get("vpn_proxy_url") or "").strip()
            if not raw:
                return None, "No VPN proxy URL configured. Enter a socks5:// or http:// proxy URL."
            parsed = urlparse(raw)
            if parsed.scheme not in {"http", "https", "socks5", "socks5h"} or not parsed.hostname:
                return (
                    None,
                    "Invalid proxy URL. Use socks5://host:port, socks5h://host:port, or http://host:port.",
                )
            return raw, None

        return None, None

    async def set_tailscale_exit_node(self, exit_node: str) -> dict[str, Any]:
        ts_bin = shutil.which("tailscale")
        if not ts_bin:
            raise RuntimeError("Tailscale CLI is not installed on this PC.")

        def _run() -> tuple[int, str, str]:
            proc = subprocess.run(
                [ts_bin, "set", f"--exit-node={exit_node.strip()}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            return proc.returncode, proc.stdout, proc.stderr

        code, out, err = await asyncio.to_thread(_run)
        if code != 0:
            raise RuntimeError((err or out or "Failed to update Tailscale exit node").strip())
        return await asyncio.to_thread(_get_tailscale_info)

    async def inspect_status(
        self, settings: dict[str, Any], *, lookup_exit_ip: bool = True
    ) -> dict[str, Any]:
        mode = str(settings.get("vpn_mode") or "system").lower()
        kill_switch = bool(settings.get("vpn_kill_switch", False))

        # Fast-path cache (20s TTL) so navigation & asset proxying don't spawn PowerShell/Tailscale every click!
        now_ts = time.monotonic()
        if not lookup_exit_ip and mode in {"tor", "proxy"}:
            adapters = self._sys_cache[1] if self._sys_cache else []
            ts_info = self._sys_cache[2] if self._sys_cache else {"installed": False, "running": False, "active_exit_node": None, "exit_nodes": []}
        elif not lookup_exit_ip and self._sys_cache and (now_ts - self._sys_cache[0]) < 20.0:
            adapters, ts_info = self._sys_cache[1], self._sys_cache[2]
        else:
            adapters, ts_info = await asyncio.gather(
                asyncio.to_thread(_detect_system_vpn_adapters),
                asyncio.to_thread(_get_tailscale_info),
            )
            self._sys_cache = (now_ts, adapters, ts_info)
        proxy_url, proxy_error = self.resolve_proxy(settings)

        vpn_active = False
        vpn_label = "Direct (No VPN Active)"
        if mode == "tor":
            if proxy_url:
                vpn_active = True
                vpn_label = f"Tor Onion Proxy ({proxy_url.split('//')[-1]})"
            else:
                vpn_label = "Tor Disconnected"
        elif mode == "proxy":
            if proxy_url:
                vpn_active = True
                parsed = urlparse(proxy_url)
                vpn_label = f"VPN Proxy ({parsed.scheme}://{parsed.hostname}:{parsed.port or ''})"
            else:
                vpn_label = "Proxy Not Configured"
        elif mode == "tailscale":
            if ts_info.get("active_exit_node"):
                vpn_active = True
                vpn_label = f"Tailscale Exit Node ({ts_info['active_exit_node']})"
            else:
                vpn_label = "Tailscale (No Exit Node Selected)"
        else:
            # System auto-detect mode
            if ts_info.get("active_exit_node"):
                vpn_active = True
                vpn_label = f"Tailscale Exit Node ({ts_info['active_exit_node']})"
            elif adapters:
                vpn_active = True
                vpn_label = f"System VPN ({adapters[0]})"

        exit_ip = ""
        country = ""
        city = ""
        org = ""
        ip_error: str | None = proxy_error

        if lookup_exit_ip and not (mode in {"tor", "proxy"} and not proxy_url):
            try:
                async with httpx.AsyncClient(
                    proxy=proxy_url,
                    timeout=10.0,
                    follow_redirects=True,
                ) as client:
                    resp = await client.get("https://ipwho.is/")
                    if resp.status_code == 200:
                        info = resp.json()
                        if info.get("success", True):
                            exit_ip = str(info.get("ip") or "")
                            country = str(info.get("country") or "")
                            city = str(info.get("city") or "")
                            conn = info.get("connection") or {}
                            org = str(conn.get("isp") or conn.get("org") or "")
                    if not exit_ip:
                        r2 = await client.get("https://api.ipify.org?format=json")
                        if r2.status_code == 200:
                            exit_ip = str(r2.json().get("ip") or "")
            except Exception as exc:
                ip_error = f"Tunnel check failed: {exc}"
                if mode in {"tor", "proxy"}:
                    vpn_active = False
                    vpn_label = "VPN Proxy Unreachable"

        return {
            "mode": mode,
            "vpn_active": vpn_active,
            "vpn_label": vpn_label,
            "kill_switch": kill_switch,
            "proxy_configured": bool(proxy_url),
            "proxy_display": (
                f"{urlparse(proxy_url).scheme}://{urlparse(proxy_url).hostname}:{urlparse(proxy_url).port}"
                if proxy_url
                else ""
            ),
            "system_vpn_adapters": adapters,
            "tailscale": ts_info,
            "tor_installed": self.is_tor_installed(),
            "tor_running": self.is_tor_running(),
            "exit_ip": exit_ip,
            "country": country,
            "city": city,
            "org": org,
            "error": ip_error,
        }

    async def assert_allowed(self, settings: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        """
        Enforces VPN Kill-Switch & proxy validity before any Private Browser request.
        If `vpn_mode == "tor"` and built-in Tor is installed but not yet running after a restart,
        auto-starts it seamlessly so browsing never fails with a stale Tor state.
        Returns (effective_proxy_url, status_snapshot).
        """
        mode_cfg = str(settings.get("vpn_mode") or "system").lower()
        if mode_cfg == "tor" and self.is_tor_installed() and not self.is_tor_running():
            await self.start_builtin_tor()

        status = await self.inspect_status(settings, lookup_exit_ip=False)
        mode = status["mode"]
        proxy_url, proxy_err = self.resolve_proxy(settings)

        if mode in {"tor", "proxy"} and proxy_err:
            raise VPNKillSwitchBlockedError(proxy_err)

        if status["kill_switch"] and not status["vpn_active"]:
            raise VPNKillSwitchBlockedError(
                "VPN Kill-Switch blocked this request because no active VPN tunnel or proxy is "
                "connected. Connect a System VPN (WireGuard/Mullvad/Proton), select a Tailscale "
                "Exit Node, configure a SOCKS5/HTTP VPN proxy, start Tor, or turn off Kill-Switch."
            )

        return proxy_url, status
