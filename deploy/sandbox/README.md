# AgentOS sandbox image for local minikube

The [Containerfile](Containerfile) builds the general Ubuntu 24.04 ARM64 image used by OpenSandbox on the local Podman node. It includes LibreOffice with Impress, Noto CJK fonts, fontconfig, Poppler, Python with a writable virtual environment, uv, Node.js, npm and Git. The [PPTX Skill](../../examples/pptx/SKILL.md) owns its Python dependency. Neither the Skill nor its inputs are baked into the image.

## Build and load

Run from the repository root in Bash or Zsh. The example targets the existing single-node minikube profile. It needs the public TLS certificate matching the internal `osb-packages` HTTPS endpoint. Supply only this certificate in the isolated context. The image contains the public certificate and the current Service IP. Rebuild when either changes. The local certificate used on 2026-12-24 expires on 2027-03-22.

```sh
set -eo pipefail
image=localhost/agentos-sandbox:ubuntu24-squid-office-20261224
context=$(mktemp -d)
ip=$(kubectl --context=minikube -n opensandbox-proxy get service osb-packages -o jsonpath='{.spec.clusterIP}')
kubectl --context=minikube -n opensandbox-proxy get secret osb-packages \
  -o jsonpath='{.data.tls\.crt}' | openssl base64 -d -A > "$context/cache.crt"
openssl x509 -in "$context/cache.crt" -noout -checkend 0
openssl x509 -in "$context/cache.crt" -noout -checkip "$ip" | grep -F 'does match certificate'
podman build --platform linux/arm64 --pull=missing --build-arg CACHE_IP="$ip" \
  -f deploy/sandbox/Containerfile -t "$image" "$context"
podman run --rm --network none "$image" libreoffice --version
podman save "$image" | podman exec -i minikube ctr -n k8s.io images import --no-unpack -
podman exec minikube crictl images | grep agentos-sandbox
```

The build downloads signed Ubuntu packages over HTTPS. The running image uses the internal Squid package endpoint for apt and pip on port 3141 and npm on 3143. Choose the image above on the gVisor service and set the authorized OpenSandbox creation metadata `{"osb-packages":"squid"}`. A general egress proxy is unnecessary for this check.

## Exercise the PPTX Skill

Use a fresh sandbox with 2 CPUs and 2 GiB memory. Stage `examples/pptx/` at `/skills/main/pptx/` and [check-pptx.sh](check-pptx.sh) at `/tmp/check-pptx.sh` using OpenSandbox file transfer. Run inside that sandbox.

```sh
python -m pip install -r /skills/main/pptx/requirements.txt
sh /tmp/check-pptx.sh /skills/main/pptx
```

The check creates a Chinese deck with native text and a chart, renders a PDF and three PNGs, checks Microsoft YaHei references in slide text and chart labels, embedded Noto Sans CJK SC subsets in the PDF and editable chart values, and tests rejection of overwrite, bad page count, out-of-bounds content, truncated ZIP and missing text. Inspect the images in the printed temporary directory before destroying the sandbox. The standalone check above uses the SDK. To exercise the product path, preview and publish the Skill ZIP in AgentOS, bind that version to an Agent with an authorized sandbox, then run the [PPTX case](../../testcases/add-sandbox-workspaces.md) through the Worker. Verify both thread downloads.
