"""Narrow, lifecycle-managed PowerLink destination redirection for the HA add-on."""

from __future__ import annotations

from collections.abc import Callable
import ipaddress
import logging
import os
import shutil
import subprocess

from .const import LOGGER_NAME

_LOGGER = logging.getLogger(LOGGER_NAME)
CHAIN = "VISONIC_POWERLINK"
HA_INTEGRATION_PORTS = frozenset({5002, 8082})


def interception_ports(config) -> tuple[int, ...]:
    """Return unique configured panel-facing TCP ports, excluding HA listeners."""
    candidates = (
        config.MESSAGE_PORT,
        config.WEBSERVER_PORT,
        config.WEBSERVER_ALT_PORT,
    )
    ports = []
    for value in candidates:
        port = int(value)
        if port == 0 or port in HA_INTEGRATION_PORTS or port in ports:
            continue
        if not 1 <= port <= 65535:
            raise ValueError(f"Invalid PowerLink interception port: {port}")
        ports.append(port)
    return tuple(ports)


class PowerLinkNat:
    """Manage only this add-on's dedicated IPv4 nat chain."""

    def __init__(
        self,
        config,
        *,
        enabled: bool,
        target_ip: str,
        panel_ip: str,
        runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
    ):
        """Build the rule manager from effective proxy ports and add-on options."""
        self.ports = interception_ports(config)
        self.enabled = enabled
        self.target_ip = str(ipaddress.IPv4Address(target_ip)) if enabled else target_ip
        self.panel_ip = str(ipaddress.IPv4Address(panel_ip)) if enabled else panel_ip
        self.runner = runner
        self.which = which
        self.installed = False

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        result = self.runner(
            ["iptables", "-w", "-t", "nat", *args],
            check=False,
            capture_output=True,
            text=True,
        )
        if check and result.returncode:
            detail = (result.stderr or result.stdout or "").strip()
            raise RuntimeError(f"iptables {' '.join(args)} failed: {detail}")
        return result

    def _chain_exists(self) -> bool:
        return self._run("-S", CHAIN, check=False).returncode == 0

    def _remove_jumps(self) -> None:
        jump = ("-C", "PREROUTING", "-j", CHAIN)
        delete = ("-D", "PREROUTING", "-j", CHAIN)
        while self._run(*jump, check=False).returncode == 0:
            self._run(*delete)

    def cleanup(self) -> None:
        """Remove any stale chain and jumps, including after an unclean stop."""
        if not self.which("iptables"):
            return
        self._remove_jumps()
        if self._chain_exists():
            self._run("-F", CHAIN)
            self._run("-X", CHAIN)
        self.installed = False

    def install(self) -> None:
        """Replace stale rules and install one exact-match PREROUTING redirect."""
        if not self.enabled:
            self.cleanup()
            _LOGGER.info("PowerLink interception is disabled; stale rules removed")
            return
        if not self.ports:
            raise ValueError("PowerLink interception has no eligible TCP ports")
        if not self.which("iptables"):
            raise RuntimeError("iptables is required for PowerLink interception")

        self.cleanup()
        try:
            self._run("-N", CHAIN)
            for port in self.ports:
                self._run(
                    "-A",
                    CHAIN,
                    "-s",
                    self.panel_ip,
                    "-d",
                    self.target_ip,
                    "-p",
                    "tcp",
                    "--dport",
                    str(port),
                    "-j",
                    "REDIRECT",
                    "--to-ports",
                    str(port),
                )
            self._run("-I", "PREROUTING", "1", "-j", CHAIN)
        except Exception:
            self.cleanup()
            raise
        self.installed = True
        _LOGGER.info(
            "PowerLink interception active: panel %s -> %s TCP %s",
            self.panel_ip,
            self.target_ip,
            ", ".join(map(str, self.ports)),
        )

    def stop(self) -> None:
        """Remove the add-on-owned rules during graceful shutdown."""
        self.cleanup()
        if self.enabled:
            _LOGGER.info("PowerLink interception rules removed")


def from_environment(config, *, is_addon: bool) -> PowerLinkNat | None:
    """Create the lifecycle manager from add-on environment and effective proxy config."""
    enabled = os.environ.get("POWERLINK_INTERCEPTION", "false").casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if enabled and not is_addon:
        raise RuntimeError("PowerLink interception is supported only in the HA add-on")
    if not is_addon:
        return None
    return PowerLinkNat(
        config,
        enabled=enabled,
        target_ip=os.environ.get("POWERLINK_TARGET_IP", "80.24.100.224"),
        panel_ip=os.environ.get("POWERLINK_PANEL_IP", "192.168.1.32"),
    )
