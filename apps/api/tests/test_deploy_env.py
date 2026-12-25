"""The settings of a deploy: infrastructure/prod/scripts/render_env.py."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / "infrastructure/prod/scripts/render_env.py"
spec = importlib.util.spec_from_file_location("render_env", SCRIPT)
render_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render_env)

GOOD = {
    "PROD_VM_HOST": "20.1.2.3",
    "PROD_WORKER_HOSTS": "10.0.1.11, 10.0.1.12",
    "PROD_SSH_USER": "azureuser",
    "PROD_SSH_PRIVATE_KEY": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
    "PROD_SSH_KNOWN_HOSTS": "20.1.2.3 ssh-ed25519 AAAA\n10.0.1.11 ssh-ed25519 BBBB",
    "POSTGRES_PASSWORD": "a1" * 24,
    "LITEBRICKS_SECRET_KEY": "A" * 43 + "=",
    "DOMAIN": "lake.westeurope.cloudapp.azure.com",
    "ACME_EMAIL": "ops@lake.dev",
    "LITEBRICKS_STORAGE_URI": "az://litebricks",
    "AZURE_STORAGE_ACCOUNT_NAME": "lake123",
    # as github-placeholders.sh leaves them
    "GOOGLE_CLIENT_ID": "placeholder",
    "GOOGLE_CLIENT_SECRET": "placeholder",
    "LITEBRICKS_ADMIN_EMAIL": "admin@example.com",
    "LITEBRICKS_ALLOWED_EMAILS": "admin@example.com",
}


def env(files, role):
    pairs = (line.split("=", 1) for line in files[f"{role}.env"].splitlines() if not line.startswith("#"))
    return {k: v.strip("'") for k, v in pairs}


def render(tmp_path, **changed):
    return render_env.render({**GOOD, **changed}, tmp_path, "litebricks:abc")


def test_without_google_people_use_the_admin_token(tmp_path):
    files = render(tmp_path)
    master, worker = env(files, "master"), env(files, "worker")
    assert master["LITEBRICKS_AUTH_MODE"] == "token"
    assert master["GOOGLE_CLIENT_ID"] == master["LITEBRICKS_ADMIN_EMAIL"] == ""
    assert master["LB_DOMAIN"] == GOOD["DOMAIN"] and master["LB_IMAGE"] == worker["LB_IMAGE"] == "litebricks:abc"
    assert worker["POSTGRES_PASSWORD"] == GOOD["POSTGRES_PASSWORD"]
    assert not {"LB_VM", "LB_PRIVATE_IP", "LB_MASTER_IP", "DOCKER_GID"} & {*master, *worker}  # added on the VM
    assert not {"GOOGLE_CLIENT_SECRET", "PROD_SSH_PRIVATE_KEY"} & {*worker}
    assert files["vms"].split() == ["master", "worker-1", "worker-2"]
    assert files["ssh_config"].count("ProxyJump master") == 2


def test_google_when_its_client_is_there(tmp_path):
    google = {"GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET": "pw"}
    with pytest.raises(ValueError, match="LITEBRICKS_ADMIN_EMAIL"):
        render(tmp_path, **google)
    master = env(render(tmp_path, **google, LITEBRICKS_ADMIN_EMAIL="me@lake.dev"), "master")
    assert master["LITEBRICKS_AUTH_MODE"] == "google" and master["LITEBRICKS_ADMIN_EMAIL"] == "me@lake.dev"
    with pytest.raises(ValueError, match="GOOGLE_CLIENT_SECRET"):
        render(tmp_path, GOOGLE_CLIENT_ID="id", LITEBRICKS_ADMIN_EMAIL="me@lake.dev")


def test_sizes_can_be_github_variables(tmp_path):
    worker = env(render(tmp_path, LB_ETL_CPUS="1", LB_HEAVY_MEM="20g"), "worker")
    assert (worker["LB_ETL_CPUS"], worker["LB_HEAVY_MEM"], worker["LB_ETL_MEM"]) == ("1", "20g", "4g")


@pytest.mark.parametrize("nothing", ["none", "placeholder.invalid", ""])
def test_no_workers(tmp_path, nothing):
    assert render(tmp_path, PROD_WORKER_HOSTS=nothing)["vms"] == "master\n"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PROD_VM_HOST", "placeholder.invalid"),
        ("PROD_VM_HOST", "-oProxyCommand=x"),
        ("PROD_WORKER_HOSTS", "10.0.0.1 10.0.0.2"),
        ("PROD_WORKER_HOSTS", "10.0.0.1,10.0.0.1"),
        ("PROD_SSH_USER", "a b"),
        ("PROD_SSH_PORT", "22; x"),
        ("PROD_SSH_PRIVATE_KEY", "ssh-ed25519 AAAA"),
        ("PROD_SSH_KNOWN_HOSTS", "placeholder"),
        ("POSTGRES_PASSWORD", "with/slash-and-more-characters"),
        ("LITEBRICKS_SECRET_KEY", "short"),
        ("DOMAIN", "https://lake.dev"),
        ("DOMAIN", "litebricks.example.com"),
        ("LITEBRICKS_STORAGE_URI", "/data"),
        ("AZURE_STORAGE_ACCOUNT_NAME", "placeholder"),
        ("LB_ETL_MEM", "4g'\nX=1"),
    ],
)
def test_wrong_values_are_named_and_not_shown(tmp_path, name, value):
    with pytest.raises(ValueError, match=name) as e:
        render(tmp_path, **{name: value})
    assert len(str(e.value).splitlines()) == 1
    assert "placeholder" in value or value not in str(e.value)


def test_the_storage_container_has_a_default(tmp_path):
    files = render(tmp_path, LITEBRICKS_STORAGE_URI="")
    assert env(files, "master")["LITEBRICKS_STORAGE_URI"] == "az://litebricks"
    assert env(files, "worker")["LITEBRICKS_STORAGE_URI"] == "az://litebricks"
