"""Live smoke test in a configured Worker. Use two new, volume-free gVisor sessions."""

import asyncio
import ipaddress
import shlex
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from agentos.sandbox_engine import terminate
from agentos.sandbox_projects import operator_profile
from agentos.sandbox_provider import OpenSandbox, endpoint

CLONE = """
set -eu
test -n "$HTTPS_PROXY"
test "$HTTPS_PROXY" = "$https_proxy"
cd "$(mktemp -d)"
GIT_TERMINAL_PROMPT=0 git -c http.version=HTTP/1.1 clone --depth 1 https://github.com/octocat/Hello-World.git checkout
cd checkout
git rev-parse HEAD
git fsck --no-dangling
test -s README
echo 'README present, git fsck passed'
"""

DENIED = """
set -eu
for site in example.com api.github.com github.com:8443 1.1.1.1; do
    status=$(curl -s -o /dev/null -w '%{http_connect}' --max-time 8 "https://$site/" || true)
    echo "$site CONNECT $status"
    test "$status" = 403
done
"""

DIRECT = """
rc=0
res=$(curl --noproxy '*' --connect-timeout 4 --max-time 6 -s -o /dev/null \
    -w '%{remote_ip}/%{http_code}' https://1.1.1.1/) || rc=$?
echo "Direct connection exit $rc, peer/status $res"
test "$res" = "/000" || exit 1
test "$rc" = 28 || test "$rc" = 7
"""


async def probe(mode: str, commands: list[str]) -> None:
    provider = OpenSandbox()
    image, ip, cert = operator_profile()
    plan = {
        "project": uuid4().hex,
        "correlation": uuid4().hex,
        "generation": 1,
        "volumes": [],
        "network": mode,
        "image": image,
        "ip": ip,
        "certificate": cert,
    }
    print(mode, "project", plan["project"], flush=True)
    try:
        plan["provider_id"] = await provider.start(plan)
        for command in commands:
            start = monotonic()
            result = await provider.command(plan, command, "/tmp", 90, False)
            print(mode, round(monotonic() - start, 2), "s", result["stdout"].strip(), flush=True)
            if result["exit_code"] != 0 or result["truncated"]:
                raise RuntimeError(f"{mode} check failed: {result['stderr'][:240]}")
    finally:
        await terminate(provider, plan)
        print(mode, "terminated", flush=True)


async def main() -> None:
    proxy = endpoint("HTTPS_PROXY")
    parsed = urlsplit(proxy)
    if parsed.scheme != "http" or parsed.port != 3128 or not parsed.hostname:
        raise ValueError("Expected the numeric sandbox CONNECT service on port 3128")
    ipaddress.IPv4Address(parsed.hostname)
    _, cache, _ = operator_profile()
    package_check = f"""
set -eu
test -z "${{HTTPS_PROXY:-}}${{https_proxy:-}}"
status=$(curl -fsS --max-time 30 --cacert /opt/agentos/package-roots.pem -o /dev/null \
    -w '%{{http_code}}' https://{cache}:3141/pypi/simple/requests/)
echo "Package index $status"
test "$status" = 200
rc=0
res=$(curl -s -o /dev/null --noproxy '' --proxy {shlex.quote(proxy)} --connect-timeout 4 --max-time 6 \
    -w '%{{remote_ip}}/%{{http_connect}}' https://github.com/) || rc=$?
echo "Explicit proxy connection exit $rc, peer/CONNECT $res"
test "$res" = "/000"
test "$rc" = 28 || test "$rc" = 7
"""
    await probe("approved_https", [CLONE, DENIED, DIRECT])
    await probe("packages", [package_check])


if __name__ == "__main__":
    asyncio.run(main())
