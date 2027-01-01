import json
import os
import tempfile
from pathlib import Path

from skillevaluator.tier3.harbor.secure_docker_environment import (
    SkillEvaluatorSecureDockerEnvironment,
)


class IsolatedDockerEnvironment(SkillEvaluatorSecureDockerEnvironment):
    def __init__(self, *args, **kwargs):
        self._network = os.environ["EVAL_RUNNER_NETWORK"]
        self._network_dir = tempfile.TemporaryDirectory()
        self._network_file = Path(self._network_dir.name) / "network.json"
        # With raw sockets, root in the trial could still reach the host over the bridge's IPv6 link-local address.
        overrides = {
            "services": {"main": {"cap_drop": ["NET_RAW"]}},
            "networks": {"default": {"name": self._network, "external": True}},
        }
        self._network_file.write_text(json.dumps(overrides))
        super().__init__(*args, **kwargs)

    @property
    def _docker_compose_paths(self):
        # Compose lets the last file win, so ours decides what the default network is.
        return [*super()._docker_compose_paths, self._network_file]

    async def _inspect(self, kind: str, template: str, name: str):
        result = await self._run_trusted_docker_command([kind, "inspect", "--format", template, "--", name])
        if result.return_code != 0:
            raise RuntimeError(f"could not inspect Docker {kind} {name}")
        return json.loads(result.stdout)

    async def start(self, force_build: bool) -> None:
        if (self.environment_dir / "docker-compose.yaml").exists():
            raise RuntimeError("docker-isolated cannot run a task with its own docker-compose.yaml")
        # upload_dir empties /tests, so a step's own tests would delete the shared ones uploaded before them.
        if (self.environment_dir.parent / "steps").exists():
            raise RuntimeError("docker-isolated cannot run a multi-step task")
        net = await self._inspect("network", "{{json .}}", self._network)
        # --internal alone still lets the container reach the host through the network's gateway.
        if not (
            net.get("Name") == self._network
            and net.get("Driver") == "bridge"
            and net.get("Internal") is True
            and (net.get("Options") or {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated"
            and net.get("EnableIPv6") is False
        ):
            raise RuntimeError(
                f"network {self._network} is not isolated: it must be an internal bridge with "
                "gateway_mode_ipv4=isolated and no IPv6"
            )
        attached = sorted(container["Name"] for container in (net.get("Containers") or {}).values())
        proxy = self._network.removesuffix("isolated") + "proxy"
        if proxy not in attached:
            raise RuntimeError("the proxy is not running: run runner.py stop, then start a new phase")
        if attached != [proxy]:
            raise RuntimeError(
                f"only the proxy may be on the network when a trial starts, but found {attached}: another trial is "
                "running, or a killed run left it behind. runner.py stop removes leftovers; then start a new phase"
            )
        await super().start(force_build)
        try:
            containers = await self._raw_service_container_ids("main")
            if len(containers) != 1:
                raise RuntimeError("expected exactly one main container")
            attached = await self._inspect("container", "{{json .NetworkSettings.Networks}}", containers[0])
            if set(attached or {}) != {self._network}:
                raise RuntimeError(f"the main container is not attached to exactly {self._network}")
            # Another trial can join while this one builds its image.
            net = await self._inspect("network", "{{json .}}", self._network)
            others = [c["Name"] for i, c in (net.get("Containers") or {}).items() if not i.startswith(containers[0])]
            if others != [proxy]:
                raise RuntimeError(
                    f"only the proxy may share the network with this trial, but found {sorted(others)}: another trial "
                    "joined while this one was starting, or the proxy stopped"
                )
        except BaseException:
            await self.stop(delete=True)
            raise

    async def upload_dir(self, source_dir, target_dir):
        if str(target_dir).rstrip("/") == "/tests":
            result = await self._run_docker_compose_command(["restart", "-t", "0", "main"], check=False)
            if result.return_code != 0:
                raise RuntimeError("could not restart the main container before uploading the tests")
            # A file the agent left here, such as json.py, would be imported by the graders.
            clear = ["exec", "-T", "-u", "root", "main", "rm", "-rf", "/tests"]
            if (await self._run_docker_compose_command(clear, check=False)).return_code != 0:
                raise RuntimeError("could not clear /tests before uploading the tests")
        await super().upload_dir(source_dir, target_dir)
