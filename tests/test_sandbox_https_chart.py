"""The optional GitHub tunnel must not widen the existing package route."""

import subprocess

import pytest
import yaml


def render(*flags, invalid=False):
    result = subprocess.run(
        [
            "helm",
            "template",
            "support",
            "deploy/sandbox/support",
            "-n",
            "packages",
            "--set",
            "boxes=boxes,workers=workers,system=control,enabled=true",
            "--set-string",
            "inventoryImage=inventory,cacheIP=10.96.1.1",
            "--set-string",
            "image=box@sha256:" + "a" * 64 + ",certificate=" + "b" * 64,
            *flags,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if invalid:
        assert result.returncode and invalid in result.stderr
        return
    assert result.returncode == 0, result.stderr
    return {
        (doc["kind"], doc["metadata"]["name"]): doc
        for doc in yaml.safe_load_all(result.stdout)
        if doc
    }


def test_default_external_and_managed_https_routes():
    base = render()
    pin = "githubProxyIP=140.82.113.4"
    assert render("--set-string", pin) == base
    render("--set-string", pin + ",httpsProxy=false", invalid="httpsProxy must be a boolean")
    assert ("NetworkPolicy", "agentos-approved-https") not in base
    assert not any(name == "osb-squid" for _, name in base)
    external = render("--set", "httpsProxy=true")
    assert external.keys() - base.keys() == {("NetworkPolicy", "agentos-approved-https")}
    docs = render("--set", "httpsProxy=true", "--set-string", pin)
    assert all(docs[key] == value for key, value in base.items())
    service = docs["Service", "osb-squid"]["spec"]
    assert service.get("type", "ClusterIP") == "ClusterIP"
    assert service["ports"] == [{"port": 3128}]
    pod = docs["Deployment", "osb-squid"]["spec"]["template"]
    proxy = {"app.kubernetes.io/name": "osb-squid"}
    assert service["selector"] == pod["metadata"]["labels"] == proxy
    assert pod["spec"]["securityContext"]["runAsNonRoot"]
    assert not pod["spec"]["automountServiceAccountToken"]
    assert all("persistentVolumeClaim" not in v for v in pod["spec"]["volumes"])
    clients = {"agentos-network": "approved_https", "agentos-role": "execute"}
    route = docs["NetworkPolicy", "agentos-approved-https"]["spec"]
    policy = docs["NetworkPolicy", "osb-squid"]["spec"]
    assert route["podSelector"]["matchLabels"] == clients
    assert policy["podSelector"]["matchLabels"] == proxy
    for rule, direction, namespace, labels in [
        (route["egress"], "to", "packages", proxy),
        (policy["ingress"], "from", "boxes", clients),
    ]:
        peer = {
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": namespace}},
            "podSelector": {"matchLabels": labels},
        }
        assert rule == [{direction: [peer], "ports": [{"port": 3128}]}]
    assert policy["egress"] == [
        {"to": [{"ipBlock": {"cidr": "140.82.113.4/32"}}], "ports": [{"port": 443}]}
    ]
    data = docs["ConfigMap", "osb-squid"]["data"]
    assert data["hosts"].strip() == "140.82.113.4 github.com"
    lines = data["squid.conf"].splitlines()
    assert "hosts_file /etc/agentos/hosts" in lines
    assert "acl approved dstdomain -n github.com" in lines
    assert "acl tunnel method CONNECT" in lines
    assert "acl tls_port port 443" in lines
    assert [line for line in lines if line.startswith("http_access ")] == [
        "http_access allow tunnel tls_port approved",
        "http_access deny all",
    ]
    rotated = render("--set", "httpsProxy=true,githubProxyIP=140.82.113.5")
    assert rotated["Deployment", "osb-squid"]["spec"]["template"] != pod


@pytest.mark.parametrize(
    "ip",
    ["github.com", "10.0.0.1", "127.0.0.1", "169.254.1.1", "198.18.0.1", "1.2.3.256", "::1"],
)
def test_invalid_github_proxy_pin(ip):
    render("--set", "httpsProxy=true", "--set-string", f"githubProxyIP={ip}", invalid="githubProxyIP")
