"""The shell scripts, run for real with stand-ins for aws, cdk, docker and the slow Python tools.

Each test runs in a throw-away copy of the project, so the real config and working tree are never touched.
The scripts are run with /bin/bash, which on macOS is the old 3.2 release, to keep them portable.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT

BASH = "/bin/bash"
SCRIPTS = sorted(path.name for path in (ROOT / "scripts").glob("*.sh") if path.name != "_common.sh")

AWS_STUB = r"""#!/bin/bash
echo "aws $*" >> "$STUB_LOG"
case "$*" in
  *"lambda invoke"*)
    for out; do :; done
    printf '{"statusCode":%s,"headers":{"x-tsroutes-metrics":"{\\"engine_ms\\":3}"},"body":"{\\"ok\\":true,\\"regions\\":[]}"}' "${STUB_INVOKE_STATUS:-200}" > "$out"
    echo '{"StatusCode": 200}' ;;
  "configure get region") echo "${STUB_REGION-eu-west-1}" ;;
  *"sts get-caller-identity"*) [ -n "${STUB_NO_LOGIN:-}" ] && exit 255; echo 111122223333 ;;
  *"describe-stacks --stack-name CDKToolkit"*) exit 0 ;;
  *"cloudformation list-stacks"*) echo "${STUB_STACKS:-}" ;;
  *"describe-stacks"*"StackStatus"*) [ -n "${STUB_PLATFORM:-}" ] && echo UPDATE_COMPLETE || exit 255 ;;
  *"describe-stacks"*"OutputKey=='ApiUrl'"*) [ -n "${STUB_PLATFORM:-}" ] && echo "https://api.example.test" || echo None ;;
  *"describe-stacks"*"OutputKey=='ConsoleUrl'"*) echo "https://api.example.test/admin" ;;
  *"describe-stacks"*"OutputKey=='AwsUrl'"*) echo "https://abc.execute-api.eu-west-1.amazonaws.com/prod" ;;
  *"lambda get-function --function-name"*"Code.ImageUri"*) echo "111122223333.dkr.ecr.eu-west-1.amazonaws.com/repo:tsroutes-ad-newhash" ;;
  *"lambda get-function --function-name tsroutes-zz"*) exit 254 ;;
  *"lambda get-function-configuration"*"TSROUTES_REGIONS"*) echo '{"ad":{"function":"tsroutes-ad","bbox":[1,2,3,4]},"ie":{"function":"tsroutes-ie","bbox":[1,2,3,4]}}' ;;
  *"lambda get-function-configuration"*) printf '2048\t2026-11-15T08:00:00.000+0000\n' ;;
  *"ecr list-images"*) printf 'tsroutes-ad-old1\ttsroutes-ad-old2\n' ;;
  *"route53 list-hosted-zones-by-name"*) echo "${STUB_ZONE:-None}" ;;
  *"apigateway get-api-keys"*"length(items)"*) echo 3 ;;
  *"apigateway get-api-keys"*) printf 'k1\tk2\n' ;;
  *"ssm get-parameter"*) [ -n "${STUB_NO_LOGIN_PARAM:-}" ] && exit 254; exit 0 ;;
esac
exit 0
"""

CDK_STUB = r"""#!/bin/bash
echo "cdk $*" | sed -E 's/HandleSecret=[a-f0-9]+/HandleSecret=<hidden>/' >> "$STUB_LOG"
[ "$1" = "--version" ] && echo "2.1145.0 (build test)"
prev=""
for arg in "$@"; do
  if [ "$prev" = "--outputs-file" ]; then
    echo '{"tsroutes-platform":{"ApiUrl":"https://api.example.test","ConsoleUrl":"https://api.example.test/admin","AwsUrl":"https://abc.execute-api.eu-west-1.amazonaws.com/prod"}}' > "$arg"
  fi
  prev="$arg"
done
exit 0
"""

DOCKER_STUB = r"""#!/bin/bash
[ -n "${STUB_DOCKER_DOWN:-}" ] && exit 1
exit 0
"""

PYTHON_STUB = r"""#!/bin/bash
# Stands in for the slow tools; everything else goes to the real interpreter.
case "$*" in
  "-m venv"*) echo "python $*" >> "$STUB_LOG"; mkdir -p .venv/bin; cp "$0" .venv/bin/python ;;
  "-m pip"*|"-m pytest"*) echo "python $*" >> "$STUB_LOG" ;;
  *scripts/console_login.py*) echo "python $*" >> "$STUB_LOG"; printf 'Console login created in Parameter Store: /tsroutes/console-login\n  Username: admin\n  Password: generated-pw\n' ;;
  *scripts/build_region.py*|*scripts/local_platform.py*|*scripts/smoke_test.py*) echo "python $*" >> "$STUB_LOG"; echo "[stand-in] $*" ;;
  *scripts/local_server.py*|*scripts/gen_api_reference.py*|*scripts/gen_openapi.py*) echo "python $*" >> "$STUB_LOG"; echo "[stand-in] $*" ;;
  *) exec "__REAL_PYTHON__" "$@" ;;
esac
"""


class Sandbox:
    def __init__(self, root: Path):
        self.root = root
        self.log = root / "calls.log"
        self.bin = root / "stub-bin"
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(root),
            "STUB_LOG": str(self.log),
            "PYTHON": str(self.bin / "python-stub"),
            "TSROUTES_STATE_DIR": str(root / "state"),
        }

    def run(self, script: str, *args: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        self.log.write_text("")
        target = self.root / script
        return subprocess.run([BASH, str(target), *args], cwd=self.root, env={**self.env, **env}, input=stdin, capture_output=True, text=True, timeout=120)

    def calls(self, prefix: str = "") -> list[str]:
        return [line for line in self.log.read_text().splitlines() if line.startswith(prefix)]

    def config(self) -> dict:
        return json.loads((self.root / "config" / "project.json").read_text())


@pytest.fixture
def sandbox(tmp_path) -> Sandbox:
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copy2(ROOT / "run.sh", tmp_path / "run.sh")
    (tmp_path / "src").symlink_to(ROOT / "src")
    for region in ("ad", "ie"):
        folder = tmp_path / "data" / region
        folder.mkdir(parents=True)
        for name in ("tiles.tar", "places.sqlite", "manifest.json"):
            (folder / name).write_text("{}")
    box = Sandbox(tmp_path)
    box.bin.mkdir()
    stubs = {"aws": AWS_STUB, "cdk": CDK_STUB, "docker": DOCKER_STUB, "node": "#!/bin/bash\necho v22.0.0\n", "python-stub": PYTHON_STUB.replace("__REAL_PYTHON__", sys.executable)}
    for name, text in stubs.items():
        path = box.bin / name
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return box


# ------------------------------------------------------------------ help and documentation

@pytest.mark.parametrize("name", SCRIPTS)
def test_every_script_explains_itself(sandbox, name):
    result = sandbox.run(f"scripts/{name}", "--help")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"{name}:"), "the header starts with the script's name and a one-line summary"
    assert "Parameters" in result.stdout and f"scripts/{name}" in result.stdout
    assert sandbox.calls() == [], "--help must not do anything"


def test_scripts_are_documented_and_reachable():
    guide = (ROOT / "docs" / "scripts.md").read_text()
    launcher = (ROOT / "run.sh").read_text()
    for name in SCRIPTS:
        assert f"`scripts/{name}`" in guide, f"{name} is missing from docs/scripts.md"
        command = name.removesuffix(".sh").replace("_", "-")
        assert f"\n  {command} " in launcher, f"{command} is missing from the ./run.sh list"
        assert os.access(ROOT / "scripts" / name, os.X_OK), f"{name} is not executable"


def _flags_in_header(name: str) -> set[str]:
    """The options listed under "Parameters:" in a script's header comment."""
    flags, inside = set(), False
    for line in (ROOT / "scripts" / name).read_text().splitlines():
        if not line.startswith("#"):
            if inside:
                break
            continue
        text = line[1:].strip()
        if text.startswith("Parameters") and text.endswith(":"):
            inside = True
        elif inside and not text:
            break
        elif inside:
            flags.update(re.findall(r"^(--[a-z][a-z-]*)", text))
    return flags


def _flags_in_guide(name: str) -> set[str]:
    """The options in the first column of the parameter table of a script's section in docs/scripts.md."""
    guide = (ROOT / "docs" / "scripts.md").read_text()
    section = re.split(r"\n#{2,3} |\n---\n", guide.split(f"\n### `scripts/{name}`\n", 1)[1])[0]
    return set(re.findall(r"^\| `(--[a-z][a-z-]*)", section, re.M))


@pytest.mark.parametrize("name", SCRIPTS)
def test_the_guide_lists_exactly_the_parameters_each_script_has(name):
    assert _flags_in_guide(name) == _flags_in_header(name)


@pytest.mark.parametrize("name", SCRIPTS)
def test_every_documented_parameter_is_accepted(sandbox, name):
    """The header must not promise an option the script then rejects as unknown."""
    source = (ROOT / "scripts" / name).read_text()
    code = source.split("want_help", 1)[1] if "want_help" in source else source
    for flag in _flags_in_header(name):
        assert flag in code or name in ("new_region.sh", "test.sh", "reset_password.sh"), f"{name} documents {flag} but never handles it"


def test_the_readme_shows_every_script():
    readme = (ROOT / "README.md").read_text()
    table = readme.split("## Every task is one script", 1)[1].split("\n## ", 1)[0]
    for name in SCRIPTS:
        assert f"`scripts/{name}" in table, f"{name} is missing from the README's list of scripts"


def test_launcher_lists_and_dispatches(sandbox):
    listing = sandbox.run("run.sh")
    assert listing.returncode == 0 and "deploy-all" in listing.stdout and "docs/scripts.md" in listing.stdout
    helped = sandbox.run("run.sh", "deploy-all", "--help")
    assert helped.returncode == 0 and helped.stdout.startswith("deploy_all.sh:")
    unknown = sandbox.run("run.sh", "make-coffee")
    assert unknown.returncode == 1 and "Unknown command" in unknown.stderr
    assert sandbox.run("run.sh", "_common").returncode == 1


# ------------------------------------------------------------------ first time

def test_setup_creates_the_environment_and_checks_it(sandbox):
    result = sandbox.run("scripts/setup.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert sandbox.calls("python") == ["python -m venv .venv", "python -m pip install --quiet --upgrade pip", "python -m pip install --quiet -e .[dev]"]
    assert "Everything needed is here." in result.stdout and "scripts/deploy_all.sh ad" in result.stdout
    assert sandbox.calls("aws") == [], "setup needs no AWS account"


def test_check_reports_what_is_missing(sandbox):
    good = sandbox.run("scripts/check.sh")
    assert good.returncode == 0, good.stdout
    assert "AWS login works: account 111122223333" in good.stdout and "Docker is running" in good.stdout and "Regions built: ad ie" in good.stdout
    assert "TourStruct Routes, prefix tsroutes, address routes.tourstruct.net" in good.stdout

    bad = sandbox.run("scripts/check.sh", STUB_DOCKER_DOWN="1", STUB_NO_LOGIN="1")
    assert bad.returncode == 1
    assert "Docker is installed but not running" in bad.stdout and "fix: run: aws configure" in bad.stdout and "2 thing(s) to fix" in bad.stdout

    local = sandbox.run("scripts/check.sh", "--local", STUB_DOCKER_DOWN="1", STUB_NO_LOGIN="1")
    assert local.returncode == 0 and "Docker" not in local.stdout, "--local ignores AWS and Docker"


def test_configure_with_parameters(sandbox):
    result = sandbox.run("scripts/configure.sh", "--name", "Acme Routes", "--slug", "acmeroutes", "--no-domain")
    assert result.returncode == 0, result.stderr
    config = sandbox.config()
    assert (config["name"], config["slug"], config["domain"], config["subdomain"]) == ("Acme Routes", "acmeroutes", "", "")
    assert set(config["plans"]) == {"starter", "standard", "pro"}, "plans are left alone"
    assert "the address AWS assigns" in result.stdout and "/acmeroutes/console-login" in result.stdout and "prefix changed" in result.stdout

    result = sandbox.run("scripts/configure.sh", "--domain", "Example.com")
    config = sandbox.config()
    assert (config["slug"], config["domain"], config["subdomain"]) == ("acmeroutes", "example.com", "routes")
    assert "https://routes.example.com" in result.stdout


def test_configure_rejects_a_bad_prefix_and_changes_nothing(sandbox):
    before = sandbox.config()
    result = sandbox.run("scripts/configure.sh", "--slug", "Bad Prefix!")
    assert result.returncode == 1 and "slug" in result.stderr and "Nothing was changed" in result.stderr
    assert sandbox.config() == before and not (sandbox.root / "config" / "project.json.bak").exists()


def test_configure_asks_questions_when_given_no_parameters(sandbox):
    result = sandbox.run("scripts/configure.sh", stdin="My Routes\nmyroutes\nnone\n")
    assert result.returncode == 0, result.stderr
    config = sandbox.config()
    assert (config["name"], config["slug"], config["domain"]) == ("My Routes", "myroutes", "")
    kept = sandbox.run("scripts/configure.sh", stdin="\n\n\n")
    assert kept.returncode == 0 and sandbox.config()["slug"] == "myroutes", "Enter keeps the current values"


# ------------------------------------------------------------------ on this computer

def test_build_wraps_the_map_builder(sandbox):
    assert sandbox.run("scripts/build.sh", "ad").returncode == 0
    assert sandbox.calls("python") == ["python scripts/build_region.py ad"]
    (sandbox.root / "data" / "ad" / "ad.osm.pbf").write_text("old")
    assert sandbox.run("scripts/build.sh", "ad", "--fresh").returncode == 0
    assert not (sandbox.root / "data" / "ad" / "ad.osm.pbf").exists(), "--fresh forces a new download"
    missing = sandbox.run("scripts/build.sh", "zz")
    assert missing.returncode == 1 and "config/regions/zz.json does not exist" in missing.stderr and "ad" in missing.stderr
    assert sandbox.run("scripts/build.sh").returncode == 1


def test_run_local_builds_missing_regions_first(sandbox):
    shutil.rmtree(sandbox.root / "data" / "ad")
    result = sandbox.run("scripts/run_local.sh", "ad", "ie", "--port", "9000")
    assert result.returncode == 0, result.stderr
    assert sandbox.calls("python") == ["python scripts/build_region.py ad", "python scripts/local_platform.py ad ie --port 9000"]


def test_test_script_passes_arguments_to_pytest(sandbox):
    assert sandbox.run("scripts/test.sh", "-k", "platform").returncode == 0
    assert sandbox.calls("python") == ["python -m pytest -k platform"]


# ------------------------------------------------------------------ in the AWS account

def test_deploy_region(sandbox):
    result = sandbox.run("scripts/deploy.sh", "ad", "--memory", "3008", "--aws-region", "ap-southeast-2")
    assert result.returncode == 0, result.stdout + result.stderr
    (deploy,) = sandbox.calls("cdk deploy")
    assert deploy.startswith("cdk deploy tsroutes-ad --app ") and "-c region=ad -c memory=3008" in deploy
    assert "--parameters tsroutes-ad:HandleSecret=<hidden> --require-approval never" in deploy
    secret = sandbox.root / "state" / "handle-secret-ad"
    assert len(secret.read_text().strip()) == 48 and stat.S_IMODE(secret.stat().st_mode) == 0o600
    deleted = [call for call in sandbox.calls("aws ecr batch-delete-image")]
    assert len(deleted) == 2 and "imageTag=tsroutes-ad-old1" in deleted[0], "older images are removed, the one in use is kept"
    assert "Region ap-southeast-2, project prefix tsroutes" in result.stdout and "scripts/deploy_platform.sh ad" in result.stdout

    first = secret.read_text()
    sandbox.run("scripts/deploy.sh", "ad")
    assert secret.read_text() == first, "the secret is reused on every deploy"


def test_deploy_region_stops_early_with_a_useful_message(sandbox):
    down = sandbox.run("scripts/deploy.sh", "ad", STUB_DOCKER_DOWN="1")
    assert down.returncode == 1 and "Docker is installed but not running" in down.stderr and sandbox.calls("cdk") == []
    shutil.rmtree(sandbox.root / "data" / "ie")
    unbuilt = sandbox.run("scripts/deploy.sh", "ie")
    assert unbuilt.returncode == 1 and "scripts/build.sh ie" in unbuilt.stderr and sandbox.calls("cdk deploy") == []
    nologin = sandbox.run("scripts/deploy.sh", "ad", STUB_NO_LOGIN="1")
    assert nologin.returncode == 1 and "aws configure" in nologin.stderr


def test_deploy_platform_with_and_without_a_domain(sandbox):
    result = sandbox.run("scripts/deploy_platform.sh", "ad", "ie", "--budget-email", "me@example.org", STUB_ZONE="/hostedzone/Z0123456789ABC")
    assert result.returncode == 0, result.stdout + result.stderr
    (deploy,) = sandbox.calls("cdk deploy")
    assert "cdk deploy tsroutes-platform" in deploy and "-c platform=ad,ie -c budgetEmail=me@example.org -c hostedZoneId=Z0123456789ABC -c subdomain=routes" in deploy
    assert "API for clients:  https://api.example.test" in result.stdout and "Password: generated-pw" in result.stdout
    assert "scripts/smoke_test.sh <the API key>" in result.stdout

    no_zone = sandbox.run("scripts/deploy_platform.sh", "ad")
    assert no_zone.returncode == 0 and "is not in Route 53 of this AWS account" in no_zone.stdout
    assert "hostedZoneId" not in sandbox.calls("cdk deploy")[0]

    skipped = sandbox.run("scripts/deploy_platform.sh", "ad", "--no-domain", STUB_ZONE="/hostedzone/Z0123456789ABC")
    assert "No custom domain" in skipped.stdout and sandbox.calls("aws route53") == []

    missing = sandbox.run("scripts/deploy_platform.sh", "zz")
    assert missing.returncode == 1 and "scripts/deploy.sh zz" in missing.stderr and sandbox.calls("cdk deploy") == []


def test_deploy_all_runs_every_step_in_order(sandbox):
    shutil.rmtree(sandbox.root / "data" / "ie")
    (sandbox.root / "data" / "ie").mkdir()
    # The stand-in builder does not create files, so pretend the build produced them once it is called.
    builder = sandbox.bin / "python-stub"
    builder.write_text(builder.read_text().replace('*scripts/build_region.py*|', '*scripts/build_region.py*) echo "python $*" >> "$STUB_LOG"; for f in tiles.tar places.sqlite manifest.json; do echo "{}" > "data/ie/$f"; done ;;\n  '))
    result = sandbox.run("scripts/deploy_all.sh", "ad", "ie", "--budget-email", "me@example.org", "--memory", "3008", "--no-keep-warm", "--no-domain", "--aws-region", "eu-west-1")
    assert result.returncode == 0, result.stdout + result.stderr
    steps = [line for line in sandbox.calls() if line.startswith(("python scripts/build_region.py", "cdk deploy"))]
    assert steps[0] == "python scripts/build_region.py ie", "only the region that was not built is built"
    assert "cdk deploy tsroutes-ad" in steps[1] and "-c memory=3008 -c keepWarm=false" in steps[1] and "budgetEmail" not in steps[1]
    assert "cdk deploy tsroutes-ie" in steps[2]
    assert "cdk deploy tsroutes-platform" in steps[3] and "-c platform=ad,ie" in steps[3] and "-c budgetEmail=me@example.org" in steps[3] and "-c keepWarm=false" in steps[3] and "memory" not in steps[3]
    assert len(steps) == 4 and "Everything needed is here." in result.stdout and "Password: generated-pw" in result.stdout


def test_deploy_all_stops_before_touching_aws_when_a_tool_is_missing(sandbox):
    result = sandbox.run("scripts/deploy_all.sh", "ad", STUB_DOCKER_DOWN="1")
    assert result.returncode == 1 and "1 thing(s) to fix" in result.stdout and sandbox.calls("cdk deploy") == []
    assert sandbox.run("scripts/deploy_all.sh").returncode == 1


def test_add_region_redeploys_the_public_side_with_all_regions(sandbox):
    result = sandbox.run("scripts/add_region.sh", "ie", STUB_STACKS="tsroutes-ad\ttsroutes-platform\tCDKToolkit")
    assert result.returncode == 0, result.stdout + result.stderr
    deploys = sandbox.calls("cdk deploy")
    assert "cdk deploy tsroutes-ie" in deploys[0] and "-c platform=ad,ie" in deploys[1] and len(deploys) == 2
    again = sandbox.run("scripts/add_region.sh", "ad", STUB_STACKS="tsroutes-ad\ttsroutes-ie\ttsroutes-platform")
    assert "-c platform=ad,ie" in sandbox.calls("cdk deploy")[1], "a region already present is not listed twice"
    assert sandbox.run("scripts/add_region.sh", "zz").returncode == 1


def steps_of(sandbox) -> list[str]:
    """The calls that matter for ordering: map builds, deploys, stack deletions and smoke tests."""
    wanted = ("python scripts/build_region.py", "cdk deploy", "aws cloudformation delete-stack", "python scripts/smoke_test.py")
    return [line for line in sandbox.calls() if line.startswith(wanted)]


def test_update_map_downloads_again_then_deploys(sandbox):
    (sandbox.root / "data" / "ad" / "ad.osm.pbf").write_text("old")
    assert sandbox.run("scripts/deploy.sh", "ad", "--memory", "3008", "--weather", "open-meteo").returncode == 0
    result = sandbox.run("scripts/update_map.sh", "ad")
    assert result.returncode == 0, result.stdout + result.stderr
    steps = steps_of(sandbox)
    assert steps[0] == "python scripts/build_region.py ad" and "cdk deploy tsroutes-ad" in steps[1] and len(steps) == 2
    assert "-c memory=3008 -c weather=open-meteo" in steps[1], "an update keeps the options the region was deployed with"
    assert not (sandbox.root / "data" / "ad" / "ad.osm.pbf").exists()

    several = sandbox.run("scripts/update_map.sh", "ad", "ie")
    assert several.returncode == 0, several.stderr
    steps = steps_of(sandbox)
    assert [step.split(" -")[0].split("--app")[0].strip() for step in steps] == ["python scripts/build_region.py ad", "cdk deploy tsroutes-ad", "python scripts/build_region.py ie", "cdk deploy tsroutes-ie"]

    everything = sandbox.run("scripts/update_map.sh", "--all", STUB_STACKS="tsroutes-ie\ttsroutes-platform\tother-project")
    assert everything.returncode == 0 and "Regions to update: ie" in everything.stdout
    assert len(sandbox.calls("cdk deploy")) == 1 and "cdk deploy tsroutes-ie" in sandbox.calls("cdk deploy")[0], "the public side is not touched"

    changed = sandbox.run("scripts/update_map.sh", "ad", "--memory", "4096")
    assert changed.returncode == 1 and "scripts/deploy.sh <region-id> --memory" in changed.stderr and sandbox.calls("cdk") == []
    assert sandbox.run("scripts/update_map.sh", "--all").returncode == 1, "nothing deployed"
    assert sandbox.run("scripts/update_map.sh", "zz").returncode == 1
    assert sandbox.run("scripts/update_map.sh").returncode == 1


def test_status_shows_what_is_deployed(sandbox):
    result = sandbox.run("scripts/status.sh", STUB_STACKS="tsroutes-ad\ttsroutes-ie\ttsroutes-platform", STUB_PLATFORM="1")
    assert result.returncode == 0, result.stderr
    for expected in ("TourStruct Routes: prefix tsroutes, AWS account 111122223333", "tsroutes-ad   memory and last deploy: 2048", "tsroutes-ie", "stack tsroutes-platform: UPDATE_COMPLETE", "API for clients:  https://api.example.test", "Serves regions:   ad ie", "stored at /tsroutes/console-login", "client API keys:  3"):
        assert expected in result.stdout, expected
    empty = sandbox.run("scripts/status.sh", STUB_NO_LOGIN_PARAM="1")
    assert "none deployed" in empty.stdout and "not deployed" in empty.stdout and "not created yet" in empty.stdout
    assert not [call for call in sandbox.calls("aws") if any(f" {verb}-" in call for verb in ("delete", "create", "update", "put"))], "status changes nothing"


def test_smoke_test_finds_the_address_or_takes_one(sandbox):
    looked_up = sandbox.run("scripts/smoke_test.sh", "KEY123", STUB_PLATFORM="1")
    assert looked_up.returncode == 0 and sandbox.calls("python") == ["python scripts/smoke_test.py https://api.example.test KEY123"]
    given = sandbox.run("scripts/smoke_test.sh", "http://127.0.0.1:8080", "KEY123")
    assert given.returncode == 0 and sandbox.calls("python") == ["python scripts/smoke_test.py http://127.0.0.1:8080 KEY123"] and sandbox.calls("aws") == []
    nothing = sandbox.run("scripts/smoke_test.sh", "KEY123")
    assert nothing.returncode == 1 and "No deployed API found" in nothing.stderr
    assert sandbox.run("scripts/smoke_test.sh").returncode == 1


def test_logs_and_reset_password(sandbox):
    assert sandbox.run("scripts/logs.sh", "front", "--since", "10m", "--follow").returncode == 0
    assert sandbox.calls("aws logs") == ["aws logs tail /aws/lambda/tsroutes-front --since 10m --follow"]
    assert sandbox.run("scripts/logs.sh", "ie").returncode == 0
    assert sandbox.calls("aws logs") == ["aws logs tail /aws/lambda/tsroutes-ie --since 1h"]
    assert sandbox.run("scripts/logs.sh").returncode == 1

    result = sandbox.run("scripts/reset_password.sh", "--username", "alice")
    assert result.returncode == 0 and sandbox.calls("python") == ["python scripts/console_login.py --reset --username alice"]


def test_destroy_one_part(sandbox):
    platform = sandbox.run("scripts/destroy.sh", "platform")
    assert platform.returncode == 0, platform.stderr
    calls = sandbox.calls("aws")
    assert [call for call in calls if "delete-api-key" in call] == ["aws apigateway delete-api-key --api-key k1", "aws apigateway delete-api-key --api-key k2"]
    assert "aws cloudformation delete-stack --stack-name tsroutes-platform" in calls and "Deleted 2 client API key(s)." in platform.stdout
    region = sandbox.run("scripts/destroy.sh", "ad")
    calls = sandbox.calls("aws")
    assert "aws cloudformation delete-stack --stack-name tsroutes-ad" in calls and not [call for call in calls if "delete-api-key" in call]
    assert "2 image(s)" in region.stdout
    assert sandbox.run("scripts/destroy.sh").returncode == 1


def test_destroy_all_needs_confirmation(sandbox):
    stacks = {"STUB_STACKS": "tsroutes-ad\ttsroutes-ie\ttsroutes-platform\tother-project-api\ttsroutes-something-else-entirely\tCDKToolkit", "STUB_PLATFORM": "1"}
    refused = sandbox.run("scripts/destroy_all.sh", stdin="yes\n", **stacks)
    assert refused.returncode == 1 and "Not confirmed. Nothing was deleted." in refused.stderr
    assert not [call for call in sandbox.calls("aws") if "delete" in call]

    confirmed = sandbox.run("scripts/destroy_all.sh", "--delete-login", stdin="tsroutes\n", **stacks)
    assert confirmed.returncode == 0, confirmed.stdout + confirmed.stderr
    deleted = [call.split("--stack-name ")[1] for call in sandbox.calls("aws cloudformation delete-stack")]
    assert deleted == ["tsroutes-platform", "tsroutes-ad", "tsroutes-ie"], "the public side goes first; other projects' stacks are never touched"
    assert "aws ssm delete-parameter --name /tsroutes/console-login" in sandbox.calls("aws")

    unattended = sandbox.run("scripts/destroy_all.sh", "--yes", **stacks)
    assert unattended.returncode == 0 and len(sandbox.calls("aws cloudformation delete-stack")) == 3
    assert "aws ssm delete-parameter --name /tsroutes/console-login" not in sandbox.calls("aws"), "the login is kept unless asked"

    nothing = sandbox.run("scripts/destroy_all.sh", "--yes")
    assert nothing.returncode == 0 and "nothing is deployed" in nothing.stdout


# ------------------------------------------------------------------ remembered options

def test_deploy_options_are_remembered_until_replaced(sandbox):
    saved = sandbox.root / "state" / "options-ad"
    assert sandbox.run("scripts/deploy.sh", "ad", "--memory", "3008", "--contact", "Me <me@example.org>").returncode == 0
    assert saved.read_text().splitlines() == ["--memory", "3008", "--contact", "Me <me@example.org>"]

    again = sandbox.run("scripts/deploy.sh", "ad", "--aws-region", "eu-west-1")
    assert "Using the options of the last deploy" in again.stdout
    assert "-c memory=3008 -c contact=Me <me@example.org> --parameters" in sandbox.calls("cdk deploy")[0], "values with spaces survive"

    assert sandbox.run("scripts/deploy.sh", "ad", "--no-keep-warm").returncode == 0
    deploy = sandbox.calls("cdk deploy")[0]
    assert "-c keepWarm=false" in deploy and "memory" not in deploy, "options that are given replace the remembered ones"

    reset = sandbox.run("scripts/deploy.sh", "ad", "--defaults")
    assert reset.returncode == 0 and "Defaults:" in reset.stdout and not saved.exists()
    assert "-c region=ad --parameters" in sandbox.calls("cdk deploy")[0]

    assert not (sandbox.root / "state" / "options-ie").exists(), "options are kept per region"
    incomplete = sandbox.run("scripts/deploy.sh", "ad", "--memory")
    assert incomplete.returncode == 1 and "--memory needs a value" in incomplete.stderr
    for reserved in ("front", "admin", "platform", "New-Zealand"):
        refused = sandbox.run("scripts/deploy.sh", reserved)
        assert refused.returncode == 1 and "cannot be a region id" in refused.stderr


def test_platform_options_survive_adding_a_region(sandbox):
    first = sandbox.run("scripts/deploy_platform.sh", "ad", "--budget-email", "me@example.org", "--no-domain")
    assert first.returncode == 0, first.stderr
    added = sandbox.run("scripts/add_region.sh", "ie", "--memory", "3008", STUB_STACKS="tsroutes-ad\ttsroutes-platform", STUB_ZONE="/hostedzone/Z0123456789ABC")
    assert added.returncode == 0, added.stdout + added.stderr
    region, platform = sandbox.calls("cdk deploy")
    assert "cdk deploy tsroutes-ie" in region and "-c memory=3008" in region
    assert "-c platform=ad,ie -c budgetEmail=me@example.org" in platform and "hostedZoneId" not in platform, "the budget alert and the domain choice are kept"
    assert (sandbox.root / "state" / "options-ie").read_text().split() == ["--memory", "3008"]


# ------------------------------------------------------------------ countries

GEOFABRIK = {"features": [
    {"properties": {"id": "new-zealand", "parent": "australia-oceania", "iso3166-1:alpha2": ["NZ"], "name": "New Zealand", "urls": {"pbf": "https://download.example.test/new-zealand-latest.osm.pbf"}}},
    {"properties": {"id": "georgia", "parent": "europe", "iso3166-1:alpha2": ["GE"], "name": "Georgia", "urls": {"pbf": "https://download.example.test/georgia-latest.osm.pbf"}}},
    {"properties": {"id": "us/georgia", "parent": "north-america", "iso3166-2": ["US-GA"], "name": "us/georgia", "urls": {"pbf": "https://download.example.test/us/georgia-latest.osm.pbf"}}},
    {"properties": {"id": "ireland-and-northern-ireland", "parent": "europe", "iso3166-1:alpha2": ["IE"], "name": "Ireland and Northern Ireland", "urls": {"pbf": "https://download.example.test/ireland-latest.osm.pbf"}}},
    {"properties": {"id": "britain-and-ireland", "parent": "europe", "name": "Britain and Ireland", "urls": {"pbf": "https://download.example.test/britain-and-ireland-latest.osm.pbf"}}},
    {"properties": {"id": "no-pbf", "name": "Has no map file", "urls": {}}},
]}


@pytest.fixture
def index(sandbox) -> dict:
    path = sandbox.root / "geofabrik-index.json"
    path.write_text(json.dumps(GEOFABRIK))
    return {"TSROUTES_GEOFABRIK_INDEX": str(path)}


def region_file(sandbox, region: str) -> dict:
    return json.loads((sandbox.root / "config" / "regions" / f"{region}.json").read_text())


def test_new_region_finds_the_map_download(sandbox, index):
    result = sandbox.run("scripts/new_region.sh", "nz", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "nzd", **index)
    assert result.returncode == 0, result.stdout + result.stderr
    made = region_file(sandbox, "nz")
    template = region_file(sandbox, "ad")
    assert set(made) == set(template), "a new region has the same settings as the ones that ship with the project"
    assert (made["id"], made["name"], made["countries"], made["currency"], made["default_timezone"], made["elevation"]) == ("nz", "New Zealand", ["NZ"], "NZD", "Pacific/Auckland", True)
    assert made["pbf_url"] == "https://download.example.test/new-zealand-latest.osm.pbf"
    assert made["tariffs"]["taxi"] is None and made["tariffs"]["fuel"]["petrol_per_litre"] is None, "prices are never invented"
    assert "scripts/add_region.sh nz" in result.stdout and "scripts/run_local.sh nz" in result.stdout
    assert sandbox.calls() == [], "nothing is built or deployed"

    twice = sandbox.run("scripts/new_region.sh", "nz", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "NZD", **index)
    assert twice.returncode == 1 and "already exists" in twice.stderr
    forced = sandbox.run("scripts/new_region.sh", "nz", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "NZD", "--no-elevation", "--name", "Aotearoa", "--force", **index)
    assert forced.returncode == 0 and region_file(sandbox, "nz")["elevation"] is False and region_file(sandbox, "nz")["name"] == "Aotearoa"

    # After that, the ordinary scripts accept the new region.
    built = sandbox.run("scripts/build.sh", "nz")
    assert built.returncode == 0 and sandbox.calls("python") == ["python scripts/build_region.py nz"]


def test_new_region_resolves_names_that_are_not_unique(sandbox, index):
    country = sandbox.run("scripts/new_region.sh", "ge", "--country", "Georgia", "--timezone", "Asia/Tbilisi", "--currency", "GEL", **index)
    assert country.returncode == 0, country.stderr
    assert region_file(sandbox, "ge")["countries"] == ["GE"], "the id 'georgia' is the country"
    state = sandbox.run("scripts/new_region.sh", "ga", "--country", "us/georgia", "--timezone", "America/New_York", "--currency", "USD", **index)
    assert state.returncode == 0, state.stderr
    made = region_file(sandbox, "ga")
    assert (made["name"], made["countries"]) == ("Georgia", ["US"]) and made["pbf_url"].endswith("/us/georgia-latest.osm.pbf")

    unclear = sandbox.run("scripts/new_region.sh", "xx", "--country", "ireland", "--timezone", "Europe/Dublin", "--currency", "EUR", **index)
    assert unclear.returncode == 1 and "matches 2 downloads" in unclear.stderr and "britain-and-ireland" in unclear.stdout
    assert not (sandbox.root / "config" / "regions" / "xx.json").exists()

    search = sandbox.run("scripts/new_region.sh", "--search", "georgia", **index)
    assert search.returncode == 0 and "2 download(s)" in search.stdout and "us/georgia" in search.stdout
    assert sandbox.run("scripts/new_region.sh", "--search", "atlantis", **index).returncode == 1


def test_new_region_with_your_own_map_file_and_by_questions(sandbox, index):
    own = sandbox.run("scripts/new_region.sh", "city", "--pbf-url", "https://maps.example.test/my-city.osm.pbf", "--name", "My City", "--countries", "nz", "--timezone", "Pacific/Auckland", "--currency", "NZD")
    assert own.returncode == 0, own.stderr
    assert region_file(sandbox, "city")["countries"] == ["NZ"] and region_file(sandbox, "city")["pbf_url"].endswith("my-city.osm.pbf")

    asked = sandbox.run("scripts/new_region.sh", "nz", stdin="New Zealand\nPacific/Auckland\nNZD\nno\n", **index)
    assert asked.returncode == 0, asked.stdout + asked.stderr
    made = region_file(sandbox, "nz")
    assert (made["name"], made["default_timezone"], made["currency"], made["elevation"]) == ("New Zealand", "Pacific/Auckland", "NZD", False)


@pytest.mark.parametrize("args, message", [
    (("front", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "used by the public side"),
    (("NZ", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "cannot be a region id"),
    (("nz", "--country", "New Zealand", "--timezone", "Mars/Phobos", "--currency", "NZD"), "is not a known timezone"),
    (("nz", "--country", "New Zealand", "--timezone", "Pacific/Auckland", "--currency", "dollars"), "is not a currency code"),
    (("nz", "--country", "New Zealand", "--timezone", "Pacific/Auckland"), "Missing: --currency"),
    (("nz", "--country", "Atlantis", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "No download"),
    (("nz", "--pbf-url", "ftp://example.test/x.zip", "--name", "X", "--countries", "NZ", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "ending in .osm.pbf"),
    (("nz", "--pbf-url", "https://example.test/x.osm.pbf", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "Missing: --name, --countries"),
    (("nz", "--timezone", "Pacific/Auckland", "--currency", "NZD"), "Give --country NAME"),
])
def test_new_region_refuses_bad_input(sandbox, index, args, message):
    regions = sandbox.root / "config" / "regions"
    before = sorted(path.name for path in regions.glob("*.json"))
    result = sandbox.run("scripts/new_region.sh", *args, **index)
    assert result.returncode == 1 and message in result.stderr, result.stderr
    assert sorted(path.name for path in regions.glob("*.json")) == before, "a refused region writes no file"


def test_list_regions(sandbox):
    (sandbox.root / "data" / "ad" / "manifest.json").write_text(json.dumps({"data_version": {"osm": "2026-11-14"}, "sizes_mb": {"tiles_tar": 3.2, "places_sqlite": 0.9}}))
    local = sandbox.run("scripts/list_regions.sh", "--local")
    assert local.returncode == 0, local.stderr
    rows = {line.split()[0]: line for line in local.stdout.splitlines() if line[:2] in ("ad", "au", "ie")}
    assert "yes    2026-11-14  4 MB" in rows["ad"] and rows["ad"].endswith("?")
    assert "Australia" in rows["au"] and " no " in rows["au"]
    assert sandbox.calls("aws") == [], "--local needs no AWS account"

    cloud = sandbox.run("scripts/list_regions.sh", STUB_STACKS="tsroutes-ie\ttsroutes-nz\ttsroutes-platform\tother-project-api")
    assert cloud.returncode == 0, cloud.stderr
    rows = {line.split()[0]: line for line in cloud.stdout.splitlines() if line[:2] in ("ad", "au", "ie", "nz")}
    assert rows["ie"].endswith("yes") and rows["ad"].endswith("no") and rows["nz"].endswith("yes")
    assert "no settings file on this computer" in rows["nz"], "a region deployed from another computer is still shown"
    assert not [call for call in sandbox.calls("aws") if any(f" {verb}-" in call for verb in ("delete", "create", "update", "put"))]


def test_remove_region_updates_the_public_side_first(sandbox):
    stacks = {"STUB_STACKS": "tsroutes-ad\ttsroutes-ie\ttsroutes-platform\tother-project", "STUB_PLATFORM": "1"}
    (sandbox.root / "state").mkdir()
    (sandbox.root / "state" / "options-ie").write_text("--memory\n3008\n")

    refused = sandbox.run("scripts/remove_region.sh", "ie", stdin="yes\n", **stacks)
    assert refused.returncode == 1 and "Not confirmed. Nothing was changed." in refused.stderr and steps_of(sandbox) == []

    result = sandbox.run("scripts/remove_region.sh", "ie", stdin="ie\n", **stacks)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = steps_of(sandbox)
    assert "cdk deploy tsroutes-platform" in steps[0] and "-c platform=ad " in steps[0]
    assert steps[1] == "aws cloudformation delete-stack --stack-name tsroutes-ie" and len(steps) == 2
    assert not [call for call in sandbox.calls("aws") if "delete-api-key" in call], "client keys are kept"
    assert not (sandbox.root / "state" / "options-ie").exists()
    assert (sandbox.root / "config" / "regions" / "ie.json").exists() and (sandbox.root / "data" / "ie").exists()

    last = sandbox.run("scripts/remove_region.sh", "ad", "--yes", STUB_STACKS="tsroutes-ad\ttsroutes-platform", STUB_PLATFORM="1")
    assert last.returncode == 1 and "scripts/destroy_all.sh" in last.stderr and steps_of(sandbox) == []
    absent = sandbox.run("scripts/remove_region.sh", "au", "--yes", **stacks)
    assert absent.returncode == 1 and "is not deployed" in absent.stderr
    assert sandbox.run("scripts/remove_region.sh", "platform", "--yes", **stacks).returncode == 1
    assert sandbox.run("scripts/remove_region.sh").returncode == 1


# ------------------------------------------------------------------ keeping it up to date

def test_update_code_redeploys_everything_without_new_maps(sandbox):
    stacks = {"STUB_STACKS": "tsroutes-ad\ttsroutes-ie\ttsroutes-platform\tother-project", "STUB_PLATFORM": "1"}
    assert sandbox.run("scripts/deploy.sh", "ie", "--memory", "3008").returncode == 0
    assert sandbox.run("scripts/deploy_platform.sh", "ad", "ie", "--budget-email", "me@example.org", "--no-domain").returncode == 0

    result = sandbox.run("scripts/update_code.sh", **stacks)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = steps_of(sandbox)
    assert len(steps) == 3 and not sandbox.calls("python scripts/build_region.py"), "no map is downloaded or rebuilt"
    assert "cdk deploy tsroutes-ad" in steps[0] and "memory" not in steps[0]
    assert "cdk deploy tsroutes-ie" in steps[1] and "-c memory=3008" in steps[1]
    assert "cdk deploy tsroutes-platform" in steps[2] and "-c platform=ad,ie -c budgetEmail=me@example.org" in steps[2]

    quick = sandbox.run("scripts/update_code.sh", "--only-platform", **stacks)
    assert quick.returncode == 0 and len(steps_of(sandbox)) == 1 and "cdk deploy tsroutes-platform" in steps_of(sandbox)[0]

    shutil.rmtree(sandbox.root / "data" / "ie")
    unbuilt = sandbox.run("scripts/update_code.sh", **stacks)
    assert unbuilt.returncode == 1 and "scripts/build.sh ie" in unbuilt.stderr and steps_of(sandbox) == [], "it stops before deploying anything"
    nothing = sandbox.run("scripts/update_code.sh")
    assert nothing.returncode == 1 and "scripts/deploy_all.sh" in nothing.stderr


def test_update_all_builds_every_map_before_deploying(sandbox):
    stacks = {"STUB_STACKS": "tsroutes-ad\ttsroutes-ie\ttsroutes-platform", "STUB_PLATFORM": "1"}
    for region in ("ad", "ie"):
        (sandbox.root / "data" / region / f"{region}.osm.pbf").write_text("old")
    result = sandbox.run("scripts/update_all.sh", "--smoke-test", "KEY123", "--aws-region", "eu-west-1", **stacks)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = [step.split(" --app")[0] for step in steps_of(sandbox)]
    assert steps == [
        "python scripts/build_region.py ad",
        "python scripts/build_region.py ie",
        "cdk deploy tsroutes-ad",
        "cdk deploy tsroutes-ie",
        "cdk deploy tsroutes-platform",
        "python scripts/smoke_test.py https://api.example.test KEY123",
    ]
    assert not (sandbox.root / "data" / "ad" / "ad.osm.pbf").exists() and not (sandbox.root / "data" / "ie" / "ie.osm.pbf").exists()
    assert "Everything is up to date: ad ie" in result.stdout

    plain = sandbox.run("scripts/update_all.sh", **stacks)
    assert plain.returncode == 0 and not sandbox.calls("python scripts/smoke_test.py")

    down = sandbox.run("scripts/update_all.sh", STUB_DOCKER_DOWN="1", **stacks)
    assert down.returncode == 1 and steps_of(sandbox) == [], "nothing is rebuilt or deployed when a tool is missing"
    assert sandbox.run("scripts/update_all.sh").returncode == 1, "nothing deployed"


def test_update_all_changes_nothing_on_aws_when_a_map_build_fails(sandbox):
    builder = sandbox.bin / "python-stub"
    builder.write_text(builder.read_text().replace('*scripts/build_region.py*|', '*scripts/build_region.py\\ ie*) echo "python $*" >> "$STUB_LOG"; echo "download failed" >&2; exit 1 ;;\n  *scripts/build_region.py*|'))
    result = sandbox.run("scripts/update_all.sh", STUB_STACKS="tsroutes-ad\ttsroutes-ie\ttsroutes-platform", STUB_PLATFORM="1")
    assert result.returncode == 1
    assert sandbox.calls("python scripts/build_region.py") == ["python scripts/build_region.py ad", "python scripts/build_region.py ie"]
    assert sandbox.calls("cdk deploy") == []


# ------------------------------------------------------------------ small ones

def test_gen_docs_and_run_local_without_keys(sandbox):
    assert sandbox.run("scripts/gen_docs.sh").returncode == 0
    assert sandbox.calls("python") == ["python scripts/gen_api_reference.py", "python scripts/gen_openapi.py"]
    assert sandbox.run("scripts/gen_docs.sh", "--fast").returncode == 1

    bare = sandbox.run("scripts/run_local.sh", "ad", "--no-keys", "--port", "9000")
    assert bare.returncode == 0 and sandbox.calls("python") == ["python scripts/local_server.py ad --port 9000"]
    two = sandbox.run("scripts/run_local.sh", "ad", "ie", "--no-keys")
    assert two.returncode == 1 and "one region" in two.stderr


def test_create_login_before_the_first_deploy(sandbox):
    chosen = sandbox.run("scripts/create_login.sh", "--username", "root", "--ask", "--aws-region", "ap-southeast-2")
    assert chosen.returncode == 0, chosen.stdout + chosen.stderr
    assert sandbox.calls("python") == ["python scripts/console_login.py --username root --ask"], "it never resets an existing login"
    assert "Region ap-southeast-2, parameter /tsroutes/console-login" in chosen.stdout and "scripts/deploy_all.sh" in chosen.stdout
    assert sandbox.calls("cdk") == [], "nothing is deployed"

    simple = sandbox.run("scripts/create_login.sh")
    assert simple.returncode == 0 and sandbox.calls("python") == ["python scripts/console_login.py"]

    assert sandbox.run("scripts/create_login.sh", "--reset").returncode == 1, "resetting is the job of reset_password.sh"
    nologin = sandbox.run("scripts/create_login.sh", STUB_NO_LOGIN="1")
    assert nologin.returncode == 1 and "aws configure" in nologin.stderr and sandbox.calls("python") == []


def test_check_says_whether_a_console_login_exists(sandbox):
    there = sandbox.run("scripts/check.sh")
    assert "Console login exists in Parameter Store: /tsroutes/console-login" in there.stdout
    absent = sandbox.run("scripts/check.sh", STUB_NO_LOGIN_PARAM="1")
    assert absent.returncode == 0, "a missing login is not a problem: the first deploy creates one"
    assert "scripts/create_login.sh" in absent.stdout


def test_a_pinned_account_stops_every_aws_script_on_another_account(sandbox):
    state = sandbox.root / "state"
    state.mkdir(exist_ok=True)
    (state / "aws-account").write_text("999988887777\n")
    result = sandbox.run("scripts/status.sh")
    assert result.returncode == 1 and "pinned to AWS account 999988887777" in result.stderr
    assert sandbox.run("scripts/deploy.sh", "ad").returncode == 1
    assert not sandbox.calls("cdk deploy"), "nothing is deployed to the wrong account"
    reset = sandbox.run("scripts/reset_password.sh")
    assert reset.returncode == 1 and not sandbox.calls("python")
    check = sandbox.run("scripts/check.sh")
    assert check.returncode == 1 and "pinned to 999988887777" in check.stdout

    (state / "aws-account").write_text("111122223333\n")
    assert sandbox.run("scripts/status.sh").returncode == 0


def test_invoke_calls_a_region_function_directly(sandbox):
    result = sandbox.run("scripts/invoke.sh", "ad", "POST", "/v1/routes", '{"mode":"car"}', "--aws-region", "ap-southeast-1")
    assert result.returncode == 0, result.stdout + result.stderr
    (call,) = sandbox.calls("aws lambda invoke")
    assert "--function-name tsroutes-ad" in call and "--cli-binary-format raw-in-base64-out" in call
    assert "Status 200" in result.stdout and '"ok": true' in result.stdout and "engine_ms" in result.stdout

    failed = sandbox.run("scripts/invoke.sh", "ad", STUB_INVOKE_STATUS="404")
    assert failed.returncode == 1 and "Status 404" in failed.stdout
    assert sandbox.run("scripts/invoke.sh", "ad", "POST", "/v1/routes", "{not json").returncode == 1
    assert sandbox.run("scripts/invoke.sh", "ad", "PUT", "/v1/routes").returncode == 1
    assert sandbox.run("scripts/invoke.sh", "ad", STUB_NO_LOGIN="1").returncode == 1


def test_deploy_reserved_concurrency_is_passed_on_and_remembered(sandbox):
    result = sandbox.run("scripts/deploy.sh", "ad", "--reserved-concurrency", "5")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "-c reservedConcurrency=5" in sandbox.calls("cdk deploy")[0]
    sandbox.run("scripts/deploy.sh", "ad")
    assert "-c reservedConcurrency=5" in sandbox.calls("cdk deploy")[0], "remembered for the next deploy"
    for bad in ("0", "five", "-3"):
        refused = sandbox.run("scripts/deploy.sh", "ad", "--reserved-concurrency", bad)
        assert refused.returncode == 1 and "whole number" in refused.stderr and sandbox.calls("cdk") == []
    assert "not an option of update_map.sh" in sandbox.run("scripts/update_map.sh", "ad", "--reserved-concurrency", "5").stderr
