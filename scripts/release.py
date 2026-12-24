"""Build a checked, offline-loadable release from an allowlisted source snapshot."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksums(folder, files):
    (folder / "SHA256SUMS").write_text("".join(f"{sha(f)}  {f.name}\n" for f in files))


def verify(folder):
    for line in (folder / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        if Path(name).name != name or sha(folder / name) != digest:
            raise ValueError("Release checksum mismatch")


def check_node(manifest, arch, images):
    if manifest["platform"] != "linux/" + arch:
        raise ValueError("Wrong node architecture")
    image_id = images.get(manifest["image"], "").removeprefix("sha256:")
    if not image_id or image_id != manifest["imageID"].removeprefix("sha256:"):
        raise ValueError("Node image missing or configuration ID mismatch")


def node_manifest(path):
    verify(path.parent)
    manifest = json.loads(path.read_text())
    nodes = json.loads(run("kubectl", "--context", "minikube", "get", "nodes", "-o", "json"))[
        "items"
    ]
    if not nodes:
        raise ValueError("No minikube nodes")
    for node in nodes:
        listing = json.loads(
            run(
                "minikube",
                "-p",
                "minikube",
                "ssh",
                "-n",
                node["metadata"]["name"],
                "--",
                "sudo crictl images -o json",
            )
        )
        images = {tag: im["id"] for im in listing["images"] for tag in im["repoTags"]}
        check_node(manifest, node["status"]["nodeInfo"]["architecture"], images)
    return manifest


def snapshot(dest):
    allowed = [
        "Dockerfile",
        ".dockerignore",
        "uv.lock",
        "pyproject.toml",
        "src/agentos",
        "deploy/helm/agentos",
        "scripts/build-release.sh",
        "scripts/release.py",
    ]
    files = run(
        "git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *allowed
    ).splitlines()
    digester = hashlib.sha256()
    for file in sorted(set(files)):
        p = Path(file)
        if (
            p.is_symlink()
            or not p.is_file()
            or any(x.startswith(".") and x != ".dockerignore" for x in p.parts)
        ):
            raise ValueError(f"Unexpected build input {file}")
        if file.startswith("src/") and p.suffix not in {
            ".py",
            ".js",
            ".css",
            ".html",
            ".svg",
            ".sql",
            ".json",
            ".woff2",
            ".txt",
            ".ts",
            ".ico",
            ".png",
        }:
            raise ValueError(f"Unexpected application file {file}")
        (dest / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest / file)
        digester.update(f"{sha(dest / file)}  {file}\n".encode())
    return digester.hexdigest()


def inspect_layers(path):
    with tarfile.open(path) as archive:
        manifest = json.load(archive.extractfile("manifest.json"))[0]
        for layer in manifest["Layers"]:
            with tarfile.open(fileobj=archive.extractfile(layer), mode="r|*") as contents:
                for entry in contents:
                    if {".secrets", ".env", ".git", ".worktrees", "prototype"} & set(
                        Path(entry.name).parts
                    ):
                        raise ValueError("Excluded file present in image")
                    if entry.isfile() and b"IMAGE-EXCLUDE-81" in contents.extractfile(entry).read():
                        raise ValueError("Exclusion marker present in image")


def build(args, src):
    revision = run("git", "rev-parse", "--verify", args.revision + "^{commit}")
    if revision != run("git", "rev-parse", "HEAD"):
        raise ValueError("Check out the requested revision first")
    if not args.snapshot and run(
        "git",
        "status",
        "--porcelain",
        "--",
        "src",
        "deploy/helm",
        "scripts",
        "Dockerfile",
        ".dockerignore",
        "pyproject.toml",
        "uv.lock",
    ):
        raise ValueError("Uncommitted build inputs. Use --snapshot for a local trial only.")
    if not re.fullmatch(r"[\w./-]+:[\w.-]+", args.image) or args.image.endswith(":latest"):
        raise ValueError("Use a unique build tag")
    out = args.output_dir
    if out.exists() and any(
        (out / f).exists() for f in ["release.json", "agentos-image.tar", "SHA256SUMS"]
    ):
        raise ValueError("Choose a new output directory")
    out.mkdir(parents=True, exist_ok=True)
    source = snapshot(src)
    if args.snapshot:
        revision += "+sha256." + source
    base = re.search(r"PYTHON_IMAGE=(\S+)", (src / "Dockerfile").read_text())[1]
    subprocess.run(
        [
            "podman",
            "build",
            "--layers",
            "--pull=missing",
            "--platform",
            args.platform,
            "--label",
            "org.opencontainers.image.revision=" + revision,
            "--label",
            "io.agentos.build=" + args.image,
            "-t",
            args.image,
            str(src),
        ],
        check=True,
    )
    info = json.loads(run("podman", "image", "inspect", args.image))[0]
    if f"{info['Os']}/{info['Architecture']}" != args.platform:
        raise ValueError("Builder returned wrong platform")
    for command in ("init", "serve", "worker"):
        help_text = run("podman", "run", "--rm", "--network=none", args.image, command, "--help")
        if command == "init" and "--migrate-generation-2" not in help_text:
            raise ValueError("Missing offline migration command")
    contract = json.loads(
        run(
            "podman",
            "run",
            "--rm",
            "--network=none",
            "--entrypoint",
            "python",
            args.image,
            "-c",
            """import json,os,sqlite3,subprocess,sys
from pathlib import Path
from agentos import deployment as d
assert os.getuid()==10001
p=Path(d.__file__).parent
assert all((p/f).is_file() for f in ('static/index.html','schema.sql','sandbox.sql','sandbox_io.py','plugin_host.py'))
subprocess.run([sys.executable,'-I','-m','venv','/tmp/example'],check=True)
subprocess.run(['/tmp/example/bin/python','-m','pip','--version'],check=True,stdout=subprocess.DEVNULL)
print(json.dumps([d.GENERATION,d.SUPPORTED_GENERATIONS]))""",
        )
    )
    chart = src / "deploy/helm/agentos"
    metadata = (chart / "Chart.yaml").read_text()
    for key, value in zip(("schema-generation", "supported-generations"), contract, strict=True):
        if f'agentos.io/{key}: "{json.dumps(value)}"' not in metadata:
            raise ValueError("Chart and image schema generation disagree")
    run("helm", "package", str(chart), "--version", args.chart_version, "--destination", str(out))
    package = out / f"agentos-{args.chart_version}.tgz"
    tar = out / "agentos-image.tar"
    run("podman", "save", "--format", "docker-archive", "-o", str(tar), args.image)
    inspect_layers(tar)
    manifest = out / "release.json"
    manifest.write_text(
        json.dumps(
            {
                "revision": revision,
                "platform": args.platform,
                "image": args.image,
                "imageID": info["Id"],
                "baseDigest": run("podman", "image", "inspect", base, "--format", "{{.Digest}}"),
                "builder": run("podman", "--version"),
                "chartVersion": args.chart_version,
                "schemaGeneration": contract[0],
                "supportedSchemaGenerations": contract[1],
            },
            indent=2,
        )
        + "\n"
    )
    checksums(out, [manifest, tar, package])
    verify(out)
    print(manifest.read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True)
    parser.add_argument("--platform", choices=["linux/arm64", "linux/amd64"], required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--chart-version", required=True)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("dist/kubernetes"))
    with tempfile.TemporaryDirectory() as temp:
        build(parser.parse_args(), Path(temp))
