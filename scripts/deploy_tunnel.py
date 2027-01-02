"""Release a reviewed cloudflared image and configuration alone (#270, #438)."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path
from typing import ClassVar, Literal, cast, final

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from scripts import tunnel_config
from scripts.deploy_validation import (
    HOST_VARS,
    PUBLIC_BASE,
    ROOT,
    DeployError,
    Host,
    IngressReady,
    get,
    main_head,
    run,
)

TEMPLATE = "infra/ansible/templates/minos-compose.yml.j2"
# The tunnel reconnects after --wait reports it healthy; probe a few times,
# paced, before calling public ingress failed.
PROBES = 5
PROBE_INTERVAL_S = 3.0
PIN = re.compile(r"docker\.io/cloudflare/cloudflared@sha256:[0-9a-f]{64}")


class TunnelPlan(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    image: str = Field(
        pattern=r"^docker\.io/cloudflare/cloudflared@sha256:[0-9a-f]{64}$"
    )
    version: str = Field(pattern=r"^20[0-9]{2}\.[0-9]{1,2}\.[0-9]{1,3}$")
    compose_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    public_status: bool
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    live_config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@final
class Arguments(argparse.Namespace):
    command: str = ""
    plan: Path | None = None
    revision: str | None = None
    image: str | None = None
    version: str | None = None
    public_status: bool | None = None


def program(config: bytes | None = None) -> bytes:
    # The remote host has only the standard library. Bundle the same checked-in
    # modules, retaining validation_host's structured refusal protocol and lock.
    common = (ROOT / "scripts/validation_host.py").read_text()
    tunnel = (ROOT / "scripts/tunnel_host.py").read_text()
    return f"""import sys, types
package = types.ModuleType('scripts')
sys.modules['scripts'] = package
common = types.ModuleType('scripts.validation_host')
sys.modules[common.__name__] = common
setattr(package, 'validation_host', common)
exec(compile({common!r}, 'validation_host.py', 'exec'), common.__dict__)
tunnel = types.ModuleType('scripts.tunnel_host')
exec(compile({tunnel!r}, 'tunnel_host.py', 'exec'), tunnel.__dict__)
tunnel.CANDIDATE = {config!r}
common.READ_ONLY = {{**common.READ_ONLY, 'tunnel-inspect': tunnel.inspect, 'tunnel-metrics': tunnel.metrics}}
common.MUTATING = {{'stage': tunnel.stage, 'activate': tunnel.activate, 'rollback': tunnel.rollback}}
sys.exit(common.main(sys.argv))
""".encode()


def remote_main() -> str:
    # Why: another branch's name need not be UTF-8, and it must not stop the release.
    listed = run(["git", "ls-remote", "origin", "refs/heads/main"], errors="replace")
    return main_head(listed)


def template(revision: str, path: str = TEMPLATE) -> str:
    _ = run(["git", "fetch", "--quiet", "origin", "refs/heads/main"])
    return run(["git", "show", f"{revision}:{path}"])


def pinned(revision: str, pin: re.Pattern[str] = PIN, path: str = TEMPLATE) -> str:
    found: set[str] = set(pin.findall(template(revision, path)))
    if len(found) != 1:
        raise DeployError(f"{path} does not pin exactly one image")
    return found.pop()


def configuration(revision: str, public_status: bool) -> bytes:
    """The file site.yml would install, from the template on ``revision``."""
    values = cast(dict[str, object], yaml.safe_load(HOST_VARS.read_text()))
    try:
        return tunnel_config.render(
            template(revision, tunnel_config.TEMPLATE),
            str(values.get("cloudflared_tunnel_id")),
            public_status,
        )
    except tunnel_config.TemplateError as error:
        raise DeployError(f"cloudflared configuration: {error}") from None


def reviewed(revision: str, line: str, path: str = TEMPLATE) -> None:
    """The digest is the pin reviewed into ``path`` on remote main.

    Shared with the Uptime Kuma release (#274), whose pin lives in site.yml.
    """
    if remote_main() != revision:
        raise DeployError("release revision is not current remote main")
    if line not in template(revision, path):
        raise DeployError("image digest is not the pin on remote main")
    checks = cast(
        list[dict[str, object]],
        json.loads(
            run(
                [
                    "gh",
                    "run",
                    "list",
                    "--workflow",
                    "ci.yml",
                    "--branch",
                    "main",
                    "--commit",
                    revision,
                    "--json",
                    "conclusion,event",
                    "--limit",
                    "20",
                ]
            )
        ),
    )
    passed = (
        {"conclusion": "success", "event": "push"},
        {"conclusion": "success", "event": "workflow_dispatch"},
    )
    if not any(check in passed for check in checks):
        raise DeployError("main CI has not passed for the release revision")


def ingress() -> dict[str, object]:
    """Container health is local; the tunnel is only proven by the public route."""
    status = 0
    for attempt in range(PROBES):
        if attempt:
            time.sleep(PROBE_INTERVAL_S)
        try:
            status, body = get(PUBLIC_BASE + "/readyz")
            if status == 200:
                _ = IngressReady.model_validate_json(body)
                return {"public_ingress": "healthy", "readyz_status": status}
        except OSError, ValueError:
            status = 0
    raise DeployError(
        "tunnel container is healthy but public readiness failed; see the host"
        + " receipt, re-probe, or roll back",
        {"public_ingress": "failed", "readyz_status": status},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument(
        "command", choices=("plan", "stage", "activate", "rollback", "metrics")
    )
    _ = parser.add_argument("--plan", type=Path)
    _ = parser.add_argument("--revision")
    _ = parser.add_argument("--image")
    _ = parser.add_argument("--version")
    _ = parser.add_argument(
        "--public-status",
        action=argparse.BooleanOptionalAction,
        help="uptime_kuma_public_status_enabled as site.yml last applied it",
    )
    arguments = Arguments()
    _ = parser.parse_args(namespace=arguments)
    command = cast(
        Literal["plan", "stage", "activate", "rollback", "metrics"], arguments.command
    )
    try:
        if command != "metrics" and arguments.plan is None:
            raise DeployError(f"{command} needs --plan")
        host = Host()
        if command == "metrics":
            print(json.dumps(host.call("tunnel-metrics", {}, program=program())))
            return
        assert arguments.plan is not None
        path = arguments.plan
        if command == "plan":
            revision = arguments.revision or remote_main()
            if arguments.public_status is None:
                raise DeployError("plan needs --public-status or --no-public-status")
            facts = host.call("tunnel-inspect", {}, program=program())
            plan = TunnelPlan.model_validate(
                {
                    "revision": revision,
                    "image": arguments.image or pinned(revision),
                    "version": arguments.version,
                    "compose_sha256": facts["compose_sha256"],
                    "public_status": arguments.public_status,
                    "config_sha256": hashlib.sha256(
                        configuration(revision, arguments.public_status)
                    ).hexdigest(),
                    "live_config_sha256": facts["live_config_sha256"],
                }
            )
            reviewed(plan.revision, f"    image: {plan.image}\n")
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("x") as target:
                _ = target.write(plan.model_dump_json(indent=2) + "\n")
            print(
                json.dumps(
                    {
                        "event": "tunnel_planned",
                        **plan.model_dump(),
                        "config_changes": plan.config_sha256 != plan.live_config_sha256,
                        "image_changes": plan.image != facts["image"],
                    }
                )
            )
            return
        plan = TunnelPlan.model_validate_json(path.read_bytes())
        candidate = None
        if command != "rollback":
            reviewed(plan.revision, f"    image: {plan.image}\n")
        if command == "stage":
            candidate = configuration(plan.revision, plan.public_status)
            if hashlib.sha256(candidate).hexdigest() != plan.config_sha256:
                raise DeployError("rendered configuration differs from the plan")
        params = plan.model_dump(exclude={"revision", "public_status"})
        result = host.call(command, params, program=program(candidate))
        # Record the host transition before probing, so a failed probe never
        # hides what changed on the host.
        receipt = path.with_name(command + "-receipt.json")
        _ = receipt.write_text(json.dumps(result, indent=2) + "\n")
        if command != "stage":
            result = {**result, **ingress()}
            _ = receipt.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result))
    except (DeployError, ValidationError, OSError) as error:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(error)
                    if isinstance(error, DeployError)
                    else type(error).__name__,
                    "details": error.details if isinstance(error, DeployError) else {},
                }
            )
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
