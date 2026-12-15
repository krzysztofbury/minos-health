"""Render the cloudflared configuration as site.yml's template task does (#438).

The tunnel release must install the same bytes the maintenance playbook would,
without Ansible on the release path. This renderer accepts only the constructs
``cloudflared-config.yml.j2`` uses, with Ansible's defaults (``trim_blocks``,
no ``lstrip_blocks``, trailing newline kept), and refuses anything else; CI
compares its output with Ansible's for both status-page settings.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import final

TEMPLATE = "infra/ansible/templates/cloudflared-config.yml.j2"
TUNNEL_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
SUBSTITUTION = "{{ cloudflared_tunnel_id }}"
OPEN = "{% if uptime_kuma_public_status_enabled | bool %}\n"
CLOSE = "{% endif %}\n"
MARKUP = ("{{", "}}", "{%", "%}", "{#", "#}")


class TemplateError(ValueError):
    pass


@final
class Arguments(argparse.Namespace):
    template: Path = Path(TEMPLATE)
    tunnel_id: str = ""
    public_status: bool = False


def render(template: str, tunnel_id: str, public_status: bool) -> bytes:
    if TUNNEL_ID.fullmatch(tunnel_id) is None:
        raise TemplateError("cloudflared_tunnel_id is invalid")
    output: list[str] = []
    inside = False
    for line in template.splitlines(keepends=True):
        if line == OPEN:
            if inside:
                raise TemplateError("nested conditional")
            inside = True
            continue
        if line == CLOSE:
            if not inside:
                raise TemplateError("unmatched endif")
            inside = False
            continue
        text = line.replace(SUBSTITUTION, tunnel_id)
        if any(token in text for token in MARKUP):
            raise TemplateError("unsupported template construct")
        if public_status or not inside:
            output.append(text)
    if inside:
        raise TemplateError("unterminated conditional")
    return "".join(output).encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--template", type=Path, default=Path(TEMPLATE))
    _ = parser.add_argument("--tunnel-id", required=True)
    _ = parser.add_argument(
        "--public-status", action=argparse.BooleanOptionalAction, required=True
    )
    arguments = Arguments()
    _ = parser.parse_args(namespace=arguments)
    _ = sys.stdout.buffer.write(
        render(
            arguments.template.read_text(),
            arguments.tunnel_id,
            arguments.public_status,
        )
    )


if __name__ == "__main__":
    main()
