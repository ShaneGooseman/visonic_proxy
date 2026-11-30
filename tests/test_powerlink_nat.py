"""PowerLink interception rule planning and lifecycle tests."""

# Existing test suites use unittest conventions rather than pytest assertions.
# ruff: noqa: D101,D102,D107,PT009,PT027

from types import SimpleNamespace
import unittest

from visonic_proxy.powerlink_nat import (
    PowerLinkNat,
    from_environment,
    interception_ports,
)


class FakeIptables:
    """Small stateful iptables substitute for lifecycle checks."""

    def __init__(self):
        self.chain_exists = False
        self.jumps = 0
        self.commands = []

    def run(self, command, **_kwargs):
        args = command[4:]
        self.commands.append(args)
        if args[:2] == ["-S", "VISONIC_POWERLINK"]:
            return self.result(0 if self.chain_exists else 1)
        if args[:2] == ["-C", "PREROUTING"]:
            return self.result(0 if self.jumps else 1)
        if args[:2] == ["-D", "PREROUTING"]:
            self.jumps -= 1
        elif args[:2] == ["-N", "VISONIC_POWERLINK"]:
            self.chain_exists = True
        elif args[:2] == ["-X", "VISONIC_POWERLINK"]:
            self.chain_exists = False
        elif args[:2] == ["-I", "PREROUTING"]:
            self.jumps += 1
        return self.result(0)

    @staticmethod
    def result(code):
        return SimpleNamespace(returncode=code, stdout="", stderr="")


class TestPowerLinkNat(unittest.TestCase):
    def setUp(self):
        self.config = SimpleNamespace(
            MESSAGE_PORT=5001,
            WEBSERVER_PORT=8443,
            WEBSERVER_ALT_PORT=8442,
        )

    def test_ports_follow_effective_config_and_exclude_ha_ports(self):
        config = SimpleNamespace(
            MESSAGE_PORT=5002,
            WEBSERVER_PORT=8443,
            WEBSERVER_ALT_PORT=8082,
        )
        self.assertEqual(interception_ports(config), (8443,))

    def test_ports_deduplicate_and_skip_disabled_alt_port(self):
        config = SimpleNamespace(
            MESSAGE_PORT=5101,
            WEBSERVER_PORT=5101,
            WEBSERVER_ALT_PORT=0,
        )
        self.assertEqual(interception_ports(config), (5101,))

    def test_install_uses_scoped_redirects_and_stop_removes_chain(self):
        iptables = FakeIptables()
        nat = PowerLinkNat(
            self.config,
            enabled=True,
            target_ip="80.24.100.224",
            panel_ip="192.168.1.32",
            runner=iptables.run,
            which=lambda _name: "iptables",
        )

        nat.install()

        redirects = [c for c in iptables.commands if "REDIRECT" in c]
        self.assertEqual(len(redirects), 3)
        self.assertTrue(all("-s" in c and "192.168.1.32" in c for c in redirects))
        self.assertTrue(all("-d" in c and "80.24.100.224" in c for c in redirects))
        self.assertEqual(iptables.jumps, 1)

        nat.stop()
        self.assertFalse(iptables.chain_exists)
        self.assertEqual(iptables.jumps, 0)

    def test_install_reconciles_existing_rules_without_duplicate_jump(self):
        iptables = FakeIptables()
        iptables.chain_exists = True
        iptables.jumps = 2
        nat = PowerLinkNat(
            self.config,
            enabled=True,
            target_ip="80.24.100.224",
            panel_ip="192.168.1.32",
            runner=iptables.run,
            which=lambda _name: "iptables",
        )

        nat.install()

        self.assertEqual(iptables.jumps, 1)
        self.assertEqual(sum("REDIRECT" in c for c in iptables.commands), 3)

    def test_disabled_install_cleans_stale_rules(self):
        iptables = FakeIptables()
        iptables.chain_exists = True
        iptables.jumps = 1
        nat = PowerLinkNat(
            self.config,
            enabled=False,
            target_ip="80.24.100.224",
            panel_ip="192.168.1.32",
            runner=iptables.run,
            which=lambda _name: "iptables",
        )

        nat.install()

        self.assertFalse(iptables.chain_exists)
        self.assertEqual(iptables.jumps, 0)
        self.assertFalse(any("REDIRECT" in c for c in iptables.commands))

    def test_rejects_invalid_ipv4_addresses(self):
        with self.assertRaises(ValueError):
            PowerLinkNat(
                self.config,
                enabled=True,
                target_ip="example.com",
                panel_ip="192.168.1.32",
            )

    def test_standalone_disabled_does_not_manage_host_firewall(self):
        self.assertIsNone(from_environment(self.config, is_addon=False))


if __name__ == "__main__":
    unittest.main()
