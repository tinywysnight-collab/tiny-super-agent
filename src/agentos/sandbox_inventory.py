"""Namespace-scoped storage controller for the operator deployment only."""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import os
import re
import ssl
import time
from contextlib import suppress
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException

from .sandbox_projects import operator_profile
from .store import Problem, Row

app = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def identity(vol: Row) -> dict[str, str]:
    namespace = os.environ["AGENTOS_SANDBOX_NAMESPACE"]
    if (
        vol.get("namespace") != namespace
        or not re.fullmatch("agentos-[0-9a-f]{32}", vol["name"])
        or not all(re.fullmatch("[0-9a-f]{32}", vol[k]) for k in ("project", "correlation"))
        or vol["purpose"] not in {"primary", "skills", "scratch", "baseline"}
        or not isinstance(vol["generation"], int)
        or vol["generation"] < 0
    ):
        raise Problem(403, "sandbox_identity_mismatch")
    return {
        "agentos-project": vol["project"],
        "agentos-purpose": vol["purpose"],
        "agentos-volume": vol["correlation"],
        "agentos-generation": str(vol["generation"]),
    }


async def attest(client: httpx.AsyncClient, data: Row) -> Row:
    image, ip, cert = operator_profile()
    if (image, ip, cert) != (data["image"], data["ip"], data["certificate"]):
        raise Problem(409, "sandbox_profile_changed")
    ns = os.environ["AGENTOS_SANDBOX_CACHE_NAMESPACE"]
    svc = (
        (await client.get(f"/api/v1/namespaces/{ns}/services/osb-packages"))
        .raise_for_status()
        .json()["spec"]
    )
    if svc["clusterIP"] != ip or {p["port"] for p in svc["ports"]} != {3141, 3143}:
        raise Problem(409, "sandbox_profile_changed")
    if data.get("network") == "approved_https":
        squid_resp = await client.get(f"/api/v1/namespaces/{ns}/services/osb-squid")
        if squid_resp.status_code == 404:
            raise Problem(409, "sandbox_profile_changed")
        squid_spec = squid_resp.raise_for_status().json().get("spec", {})
        if 3128 not in {p.get("port") for p in squid_spec.get("ports", []) if isinstance(p, dict)}:
            raise Problem(409, "sandbox_profile_changed")
    import hashlib

    pem = Path("/trust/cache.crt").read_text()
    if hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() != cert:
        raise Problem(409, "sandbox_profile_changed")
    context = ssl.create_default_context(cadata=pem)
    for port in (3141, 3143):
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(
                str(ipaddress.IPv4Address(ip)),
                port,
                ssl=context,
                server_hostname=ip,
                ssl_shutdown_timeout=0.5,
            ),
            timeout=3,
        )
        try:
            peer = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
            if hashlib.sha256(peer).hexdigest() != cert:
                raise Problem(409, "sandbox_profile_changed")
        finally:
            # A reset during TLS shutdown must not replace the peer verification result.
            with suppress(OSError):
                writer.close()
                await writer.wait_closed()
    return {"ok": True}


async def action(client: httpx.AsyncClient, op: str, vol: Row) -> Row:
    if op == "attest":
        return await attest(client, vol)
    labels = identity(vol)
    ns = vol["namespace"]
    collection = f"/api/v1/namespaces/{ns}/persistentvolumeclaims"
    path = collection + "/" + vol["name"]
    response = await client.get(path)
    if response.status_code == 404:
        if op == "delete":
            return {"uid": vol["uid"] or ""}
        if op != "create" or vol["uid"] is not None:
            raise Problem(404, "sandbox_volume_missing")
        response = await client.post(
            collection,
            json={
                "apiVersion": "v1",
                "kind": "PersistentVolumeClaim",
                "metadata": {"name": vol["name"], "labels": labels},
                "spec": {
                    "accessModes": ["ReadWriteOnce"],
                    "storageClassName": "standard",
                    "resources": {
                        "requests": {"storage": "5Gi" if vol["purpose"] == "primary" else "128Mi"}
                    },
                },
            },
        )
    info = response.raise_for_status().json()
    meta = info["metadata"]
    key = meta["uid"]
    if (
        not labels.items() <= meta.get("labels", {}).items()
        or (vol["uid"] and key != vol["uid"])
        or meta.get("deletionTimestamp")
        or info["spec"]["accessModes"] != ["ReadWriteOnce"]
    ):
        raise Problem(409, "sandbox_identity_mismatch")
    if op in ("delete", "detached"):
        for _ in range(24):
            pods = (
                (await client.get(f"/api/v1/namespaces/{ns}/pods"))
                .raise_for_status()
                .json()["items"]
            )
            if not any(
                v.get("persistentVolumeClaim", {}).get("claimName") == vol["name"]
                for pod in pods
                for v in pod["spec"].get("volumes", [])
            ):
                break
            await asyncio.sleep(0.35)
        else:
            raise Problem(409, "sandbox_attached")
        current = (await client.get(path)).raise_for_status().json()["metadata"]
        if current["uid"] != key or not labels.items() <= current.get("labels", {}).items():
            raise Problem(409, "sandbox_identity_mismatch")
    if op == "delete":
        (
            await client.request(
                "DELETE",
                path,
                json={"apiVersion": "v1", "kind": "DeleteOptions", "preconditions": {"uid": key}},
            )
        ).raise_for_status()
        for _ in range(12):
            check = await client.get(path)
            if check.status_code == 404:
                break
            if check.raise_for_status().json()["metadata"]["uid"] != key:
                raise Problem(409, "sandbox_identity_mismatch")
            await asyncio.sleep(0.2)
        else:
            raise Problem(409, "sandbox_cleanup_pending")
    return {"uid": key}


@app.post("/{op}")
async def request(op: str, data: Row, authorization: str = Header(default="")) -> Row:
    token = os.environ["AGENTOS_SANDBOX_INVENTORY_KEY"]
    if not token or not hmac.compare_digest(authorization, "Bearer " + token):
        raise HTTPException(403)
    if op not in {"create", "delete", "verify", "attest", "detached"}:
        raise HTTPException(404)
    ctx = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / "ca.crt"))
    async with httpx.AsyncClient(
        base_url="https://kubernetes.default.svc",
        verify=ctx,
        trust_env=False,
        headers={"Authorization": "Bearer " + (SERVICE_ACCOUNT / "token").read_text().strip()},
    ) as http:
        started = time.monotonic()
        try:
            return await action(http, op, data)
        except Problem as exc:
            raise HTTPException(exc.status, exc.code) from None
        except (httpx.HTTPError, KeyError, OSError, TypeError, ValueError) as exc:
            logging.getLogger(__name__).warning(
                "Inventory %s failure=%s elapsed_ms=%d",
                op,
                type(exc).__name__,
                (time.monotonic() - started) * 1000,
            )
            raise HTTPException(503) from None
