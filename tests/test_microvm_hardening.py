"""Regression guards for the microVM hardening fixes.

Three contracts that had no test before:

1. the jailer launch names the jailer's real flags (``--exec-file``);
2. an argv that cannot survive the space-delimited boot cmdline is refused
   instead of silently split;
3. concurrent VM runs do not write one shared, writable rootfs image.

Kept in a dedicated module so ``tests/test_microvm_sandbox.py`` (an untyped
legacy file) stays out of the strict-mypy edit set.
"""

from __future__ import annotations

import asyncio

import pytest

from beagle.core.sandbox import MicroVMSandbox, _build_launch_cmd


class TestJailerArgv:
    """The hardened launch path must name the jailer's real flags."""

    def test_jailer_argv_uses_exec_file(self) -> None:
        cmd = _build_launch_cmd(
            vm_id="vm1",
            socket_path="/tmp/s.sock",
            config_path="/tmp/c.json",
            fc_binary="/usr/bin/firecracker",
            jailer_available=True,
            jailer_uid=1000,
            jailer_gid=1000,
        )
        assert cmd[0] == "jailer"
        assert "--exec-file" in cmd, "jailer takes --exec-file; --exec-binary is rejected"
        assert "--exec-binary" not in cmd
        assert cmd[cmd.index("--exec-file") + 1] == "/usr/bin/firecracker"
        # Firecracker's own arguments must follow the bare separator.
        separator = cmd.index("--")
        assert cmd[separator + 1] == "--api-sock"
        assert cmd[separator + 2] == "/tmp/s.sock"
        assert cmd.count("--api-sock") == 1

    def test_direct_argv_without_jailer(self) -> None:
        cmd = _build_launch_cmd(
            vm_id="vm1",
            socket_path="/tmp/s.sock",
            config_path="/tmp/c.json",
            fc_binary="/usr/bin/firecracker",
            jailer_available=False,
            jailer_uid=1000,
            jailer_gid=1000,
        )
        assert cmd == [
            "/usr/bin/firecracker",
            "--api-sock",
            "/tmp/s.sock",
            "--config-file",
            "/tmp/c.json",
        ]


class TestCommandEncoding:
    """The guest cmdline is one space-delimited string; refuse the unfittable."""

    def test_rejects_argument_with_whitespace(self) -> None:
        sandbox = MicroVMSandbox()
        with pytest.raises(ValueError, match="not representable"):
            sandbox._create_vm_config("vm", ["sh", "-c", "echo hi"])

    def test_rejects_empty_argument(self) -> None:
        sandbox = MicroVMSandbox()
        with pytest.raises(ValueError, match="empty argument"):
            sandbox._create_vm_config("vm", ["echo", ""])

    def test_rejects_control_character(self) -> None:
        sandbox = MicroVMSandbox()
        with pytest.raises(ValueError, match="not representable"):
            sandbox._create_vm_config("vm", ["echo", "a\x00b"])

    def test_accepts_plain_argv(self) -> None:
        sandbox = MicroVMSandbox()
        config = sandbox._create_vm_config("vm", ["echo", "hello"])
        boot_args = config["boot-source"]["boot_args"]
        assert isinstance(boot_args, str)
        assert boot_args.endswith("beagle.cmd=echo hello")


class TestSharedRootfsSerialisation:
    """One writable rootfs image admits one VM at a time."""

    def test_concurrent_runs_do_not_overlap(self) -> None:
        sandbox = MicroVMSandbox()
        active = 0
        peak = 0

        async def fake_run(
            _command: list[str], _input_data: bytes | None = None
        ) -> tuple[bytes, bytes, int]:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return (b"", b"", 0)

        # Bypass the bound-method binding: the instance attribute is looked up
        # first, so a plain two-argument callable stands in for the method.
        sandbox.__dict__["_run_in_microvm_unlocked"] = fake_run

        async def main() -> None:
            await asyncio.gather(
                sandbox._run_in_microvm(["a"]),
                sandbox._run_in_microvm(["b"]),
                sandbox._run_in_microvm(["c"]),
            )

        asyncio.run(main())
        assert peak == 1, f"{peak} VMs ran concurrently against one writable rootfs"
