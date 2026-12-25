#!/usr/bin/env python3
"""Turn the GitHub secrets and variables into the files a deploy needs, and check them first. Stdlib only.

  SECRETS_JSON='{...}' VARS_JSON='{...}' python3 render_env.py OUTPUT_FOLDER --image litebricks:abc

It writes master.env, worker.env, secret.key, id, known_hosts, ssh_config and vms (one name per line, the master first).
Every name in the .env.example files can be set as a secret or a variable; otherwise the value of the example is used.
What is different on each VM (its name, its address, the Docker group) is added there by release.sh.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

VMS = Path(__file__).resolve().parent.parent / "multi-vm"
ON_THE_VM = ("LB_VM", "LB_PRIVATE_IP", "LB_MASTER_IP", "DOCKER_GID", "LB_SECRET_KEY_PATH")
SIGN_IN = ("LITEBRICKS_ADMIN_EMAIL", "LITEBRICKS_ALLOWED_EMAILS", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")
FAKE = re.compile(r"placeholder|change-me|\bexample\.com|^mylakehouseaccount$|^none$", re.IGNORECASE)
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")


class Inputs:
    def __init__(self, given: dict[str, str]):
        self.given = {k: str(v).strip() for k, v in given.items()}
        self.problems: list[str] = []

    def get(self, name: str) -> str:
        """The value, or "" when it is missing or still a placeholder."""
        value = self.given.get(name, "")
        return "" if FAKE.search(value) else value

    def need(self, name: str, pattern: str | re.Pattern, meaning: str) -> str:
        value = self.get(name)
        if not value:
            self.problems.append(f"{name} is not set, or still a placeholder: {meaning}")
        elif not re.fullmatch(pattern, value):
            self.problems.append(f"{name} is not valid: {meaning}")
        return value


def example(role: str) -> dict[str, str]:
    lines = (VMS / role / ".env.example").read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if re.match(r"[A-Z][A-Z0-9_]*=", line))
    return {k: re.sub(r"\s+#.*", "", v).strip() for k, v in pairs}


def check_storage(i: Inputs) -> None:
    if i.get("LITEBRICKS_STORAGE_URI"):  # otherwise az://litebricks, from the example
        i.need("LITEBRICKS_STORAGE_URI", r"az://[a-z0-9-]+(/\S*)?", "az://container, for example az://litebricks")
    if not i.get("AZURE_STORAGE_CONNECTION_STRING"):
        i.need("AZURE_STORAGE_ACCOUNT_NAME", r"[a-z0-9]{3,24}", "the name of the storage account")


def sign_in(i: Inputs) -> dict[str, str]:
    """Google when its client is there; until then the admin token."""
    if not i.get("GOOGLE_CLIENT_ID") and not i.get("GOOGLE_CLIENT_SECRET"):
        return {"LITEBRICKS_AUTH_MODE": "token", **dict.fromkeys(SIGN_IN, "")}
    i.need("GOOGLE_CLIENT_ID", r"\S+", "Google sign-in needs the ID and the secret")
    i.need("GOOGLE_CLIENT_SECRET", r"\S+", "Google sign-in needs the ID and the secret")
    i.need("LITEBRICKS_ADMIN_EMAIL", r"[^@\s]+@[^@\s]+", "with Google sign-in, the email address of the admin")
    return {"LITEBRICKS_AUTH_MODE": "google", **{k: i.get(k) for k in SIGN_IN}}


def hosts(i: Inputs) -> list[str]:
    master = i.need("PROD_VM_HOST", HOST, "the public address of the master VM")
    workers = [w.strip() for w in i.get("PROD_WORKER_HOSTS").split(",") if w.strip()]
    for w in workers:
        if not HOST.fullmatch(w):
            i.problems.append("PROD_WORKER_HOSTS is not valid: private addresses with commas between them")
    if len(set(workers)) != len(workers):
        i.problems.append("PROD_WORKER_HOSTS has the same address twice")
    if not workers:
        print("::warning::No worker VMs (PROD_WORKER_HOSTS): jobs will wait in the queue", file=sys.stderr)
    return [master, *workers]


def ssh_config(folder: Path, addresses: list[str], user: str, port: str) -> str:
    """The workers have no public address: the way to them is through the master."""
    out = []
    for n, address in enumerate(addresses):
        out += [f"Host {vm_name(n)}", f"  HostName {address}", *(["  ProxyJump master"] if n else [])]
    common = {
        "User": user,
        "Port": port,
        "IdentityFile": folder / "id",
        "UserKnownHostsFile": folder / "known_hosts",
        "IdentitiesOnly": "yes",
        "BatchMode": "yes",
        "StrictHostKeyChecking": "yes",
        "ConnectTimeout": 20,
        "ServerAliveInterval": 15,
    }
    return "\n".join([*out, "Host *", *(f"  {k} {v}" for k, v in common.items())]) + "\n"


def vm_name(n: int) -> str:
    return f"worker-{n}" if n else "master"


def env_file(role: str, i: Inputs, fixed: dict[str, str]) -> str:
    out = ["# Written by the deploy from the GitHub secrets and variables. Change them there, not here."]
    for name, default in example(role).items():
        if name in ON_THE_VM:
            continue
        value = fixed.get(name, i.get(name) or ("" if FAKE.search(default) else default))
        if re.search(r"['\r\n]", value):
            i.problems.append(f"{name} may not hold a quote or a line break")
        out.append(f"{name}='{value}'")
    return "\n".join(out) + "\n"


def render(given: dict[str, str], folder: Path, image: str) -> dict[str, str]:
    i = Inputs(given)
    addresses = hosts(i)
    user = i.need("PROD_SSH_USER", r"[a-z_][a-z0-9_-]*", "the user on the VMs")
    port = i.get("PROD_SSH_PORT") or "22"
    if not port.isdecimal():
        i.problems.append("PROD_SSH_PORT is not a number")
    private = i.need("PROD_SSH_PRIVATE_KEY", r"(?s)-----BEGIN .*PRIVATE KEY-----.*", "the private key, not the .pub")
    known = i.need("PROD_SSH_KNOWN_HOSTS", r"(?s).*\S+ \S+ \S+.*", "the host keys of every VM, from ssh-keyscan")
    i.need("POSTGRES_PASSWORD", r"[A-Za-z0-9]{16,}", "at least 16 letters and digits, nothing else")
    meaning = "32 random bytes in base64, made by github-secrets.sh --new-keys"
    secret_key = i.need("LITEBRICKS_SECRET_KEY", r"[A-Za-z0-9_-]{43}=", meaning)
    fixed = {"LB_IMAGE": image, **sign_in(i)}
    fixed["LB_DOMAIN"] = i.need("DOMAIN", HOST, "the name people type, without https://")
    i.need("ACME_EMAIL", r"[^@\s]+@[^@\s]+", "an email address for the HTTPS certificate")
    check_storage(i)
    files = {
        "secret.key": secret_key + "\n",
        "master.env": env_file("master", i, fixed),
        "worker.env": env_file("worker", i, fixed),
        "id": private.replace("\r\n", "\n") + "\n",
        "known_hosts": known.replace("\r\n", "\n") + "\n",
        "ssh_config": ssh_config(folder, addresses, user, port),
        "vms": "".join(f"{vm_name(n)}\n" for n in range(len(addresses))),
    }
    if i.problems:
        raise ValueError("\n".join(dict.fromkeys(i.problems)))
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--image", required=True)
    a = ap.parse_args()
    given = {**json.loads(os.environ["VARS_JSON"] or "{}"), **json.loads(os.environ["SECRETS_JSON"] or "{}")}
    try:
        files = render(given, a.folder.resolve(), a.image)
    except ValueError as e:
        for line in str(e).splitlines():
            print(f"::error::{line}", file=sys.stderr)
        return 1
    a.folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        fd = os.open(a.folder / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    mode = "Google" if "AUTH_MODE='google'" in files["master.env"] else "the admin token (no Google client yet)"
    print(f"Settings are complete. VMs: {', '.join(files['vms'].split())}. Sign-in: {mode}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
