"""The AWS deployment, checked by synthesising the CDK stacks (no AWS account or Docker needed)."""

import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT

os.environ.setdefault("JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION", "1")
cdk = pytest.importorskip("aws_cdk")
from aws_cdk.assertions import Match, Template  # noqa: E402

sys.path.insert(0, str(ROOT / "infra"))
from stacks import PlatformOptions, PlatformStack, RegionOptions, RegionStack  # noqa: E402
from staging import StagingError, router_config, stage_image  # noqa: E402

from tsroutes.platform.project import load_project  # noqa: E402

SERVER_SERVICES = {"ECS", "EC2", "ElasticLoadBalancingV2", "ElasticLoadBalancing", "AutoScaling", "RDS", "EFS", "ElastiCache", "EKS"}
PROJECT = load_project(ROOT)


def services(template: Template) -> set[str]:
    return {resource["Type"].split("::")[1] for resource in template.to_json()["Resources"].values()}


# ------------------------------------------------------------------ region stack

@pytest.fixture(scope="module")
def image_dir():
    if not (ROOT / "data" / "ad" / "tiles.tar").exists():
        pytest.skip("Region 'ad' is not built.")
    return stage_image("ad")


def region(image_dir, **overrides) -> Template:
    options = RegionOptions(region_id="ad", image_dir=image_dir, prefix="tsroutes", **overrides)
    stack = RegionStack(cdk.App(), "tsroutes-ad", options, synthesizer=cdk.DefaultStackSynthesizer(docker_tag_prefix="tsroutes-ad-"))
    return Template.from_stack(stack)


def test_staged_image_contains_exactly_what_the_function_needs(image_dir):
    files = sorted(str(path.relative_to(image_dir)) for path in image_dir.rglob("*") if path.is_file())
    assert {"Dockerfile", "requirements.txt", "data/tiles.tar", "data/places.sqlite", "data/manifest.json", "data/region.json", "tsroutes/lambda_handler.py"} <= set(files)
    assert not any(name.endswith((".pbf", ".pyc")) or "places_build" in name for name in files)
    assert json.loads((image_dir / "data" / "region.json").read_text())["id"] == "ad"


def test_staging_explains_a_missing_region():
    with pytest.raises(StagingError, match="does not exist"):
        stage_image("zz")


def test_region_stack_is_private_and_has_no_servers(image_dir):
    template = region(image_dir)
    assert services(template) == {"Lambda", "DynamoDB", "IAM", "Logs", "Events"}, "no API Gateway here: a region is reached only through the front door"
    assert not services(template) & SERVER_SERVICES


def test_region_function_is_a_lambda_image(image_dir):
    template = region(image_dir, memory_mb=3008, transit_url="https://transit.example", weather="open-meteo")
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "FunctionName": "tsroutes-ad",
            "PackageType": "Image",
            "MemorySize": 3008,
            "Timeout": 29,
            "Environment": {"Variables": Match.object_like({"TSROUTES_HANDLE_SECRET": {"Ref": "HandleSecret"}, "TSROUTES_TRANSIT_URL": "https://transit.example", "TSROUTES_WEATHER": "open-meteo"})},
        },
    )
    template.has_parameter("HandleSecret", {"NoEcho": True, "MinLength": 16})
    code = next(iter(template.find_resources("AWS::Lambda::Function").values()))["Properties"]["Code"]
    assert ":tsroutes-ad-" in json.dumps(code), "image tags carry the stack name so old images can be pruned"


def test_region_table_and_keep_warm(image_dir):
    template = region(image_dir)
    template.has_resource_properties("AWS::DynamoDB::Table", {"BillingMode": "PAY_PER_REQUEST", "TimeToLiveSpecification": {"AttributeName": "exp", "Enabled": True}})
    template.has_resource_properties("AWS::Events::Rule", {"ScheduleExpression": "rate(5 minutes)", "Targets": [Match.object_like({"Input": '{"warm":true}'})]})
    region(image_dir, keep_warm=False).resource_count_is("AWS::Events::Rule", 0)


def test_keep_warm_may_invoke_only_its_own_function(image_dir):
    def invoke_statements(template):
        found = []
        for policy in template.find_resources("AWS::IAM::Policy").values():
            for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
                if statement["Action"] == "lambda:InvokeFunction":
                    found.append(json.dumps(statement["Resource"]))
        return found

    statements = invoke_statements(region(image_dir))
    assert len(statements) == 1 and ":function:tsroutes-ad" in statements[0] and "*" not in statements[0]
    assert invoke_statements(region(image_dir, keep_warm=False)) == []



def test_region_reserved_concurrency_is_optional(image_dir):
    function = next(iter(region(image_dir).find_resources("AWS::Lambda::Function").values()))
    assert "ReservedConcurrentExecutions" not in function["Properties"], "nothing is reserved unless asked"
    region(image_dir, reserved_concurrency=5).has_resource_properties("AWS::Lambda::Function", {"FunctionName": "tsroutes-ad", "ReservedConcurrentExecutions": 5})

# ------------------------------------------------------------------ platform stack

def platform(**overrides) -> Template:
    regions = {"ad": {"function": "tsroutes-ad", "bbox": [1.4, 42.4, 1.8, 42.7]}, "ie": {"function": "tsroutes-ie", "bbox": [-11.0, 51.0, -5.0, 56.0]}}
    options = PlatformOptions(
        prefix=PROJECT.slug,
        project_name=PROJECT.name,
        regions=regions,
        plans=PROJECT.plans,
        prices=PROJECT.prices,
        login_parameter=PROJECT.login_parameter,
        source_dir=ROOT / "src",
        **overrides,
    )
    return Template.from_stack(PlatformStack(cdk.App(), "tsroutes-platform", options))


def test_platform_has_no_servers_and_everything_is_prefixed():
    template = platform()
    assert not services(template) & SERVER_SERVICES
    assert services(template) == {"ApiGateway", "Lambda", "DynamoDB", "IAM", "Logs", "Events"}
    names = [resource["Properties"]["FunctionName"] for resource in template.find_resources("AWS::Lambda::Function").values()]
    assert sorted(names) == ["tsroutes-admin", "tsroutes-front"]
    template.has_resource_properties("AWS::DynamoDB::Table", {"TableName": "tsroutes-platform", "BillingMode": "PAY_PER_REQUEST", "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}]})
    template.has_resource_properties("AWS::ApiGateway::RestApi", {"Name": "tsroutes"})
    assert template.to_json()["Outputs"]["LoginParameter"]["Value"] == "/tsroutes/console-login"


def test_client_traffic_needs_an_api_key_but_the_console_does_not():
    template = platform().to_json()
    resources = template["Resources"]
    paths = {}
    for logical_id, resource in resources.items():
        if resource["Type"] == "AWS::ApiGateway::Resource":
            parent = resource["Properties"]["ParentId"]
            parent_part = resources[parent["Ref"]]["Properties"]["PathPart"] if "Ref" in parent else ""
            paths[logical_id] = f"{parent_part}/{resource['Properties']['PathPart']}".lstrip("/")
    methods = {paths[m["Properties"]["ResourceId"]["Ref"]]: m["Properties"] for m in resources.values() if m["Type"] == "AWS::ApiGateway::Method"}
    assert set(methods) == {"v1/{proxy+}", "admin", "admin/{proxy+}"}
    assert methods["v1/{proxy+}"]["ApiKeyRequired"] is True
    assert not methods["admin"].get("ApiKeyRequired") and not methods["admin/{proxy+}"].get("ApiKeyRequired")
    assert "FrontDoor" in json.dumps(methods["v1/{proxy+}"]["Integration"]) and "Admin" in json.dumps(methods["admin/{proxy+}"]["Integration"])


def test_one_usage_plan_per_plan_with_quota_and_rate():
    template = platform()
    plans = {plan["Properties"]["UsagePlanName"]: plan["Properties"] for plan in template.find_resources("AWS::ApiGateway::UsagePlan").values()}
    assert set(plans) == {"tsroutes-starter", "tsroutes-standard", "tsroutes-pro"}
    assert plans["tsroutes-starter"]["Quota"] == {"Limit": 1000, "Period": "DAY"} and plans["tsroutes-starter"]["Throttle"] == {"RateLimit": 2, "BurstLimit": 5}
    assert plans["tsroutes-pro"]["Quota"]["Limit"] == 100000
    assert all(len(plan["ApiStages"]) == 1 for plan in plans.values())
    template.resource_count_is("AWS::ApiGateway::ApiKey", 0)  # keys are created per client from the console, not at deploy time
    stage = next(iter(template.find_resources("AWS::ApiGateway::Stage").values()))["Properties"]
    admin_limits = [setting for setting in stage["MethodSettings"] if setting["ResourcePath"].startswith("/~1admin")]  # "~1" is how CloudFormation writes "/"
    assert len(admin_limits) == 2 and all(setting["ThrottlingRateLimit"] == 5 for setting in admin_limits), "sign-in attempts are rate limited at the gateway"


def test_gateway_errors_use_the_api_error_shape():
    responses = platform().find_resources("AWS::ApiGateway::GatewayResponse")
    bodies = [json.loads(response["Properties"]["ResponseTemplates"]["application/json"]) for response in responses.values()]
    assert {body["error"]["code"] for body in bodies} == {"FORBIDDEN", "NOT_FOUND", "RATE_LIMITED", "UPSTREAM_TIMEOUT"}
    assert all(body["ok"] is False for body in bodies)


def test_functions_have_only_the_permissions_they_need():
    template = platform().to_json()["Resources"]
    functions = {resource["Properties"]["FunctionName"]: resource["Properties"] for resource in template.values() if resource["Type"] == "AWS::Lambda::Function"}
    front, admin = functions["tsroutes-front"], functions["tsroutes-admin"]
    assert front["Handler"] == "tsroutes.platform.front.handler" and admin["Handler"] == "tsroutes.platform.admin.handler"
    assert json.loads(front["Environment"]["Variables"]["TSROUTES_REGIONS"])["ie"]["function"] == "tsroutes-ie"
    admin_env = admin["Environment"]["Variables"]
    assert admin_env["TSROUTES_LOGIN_PARAMETER"] == "/tsroutes/console-login" and admin_env["TSROUTES_PREFIX"] == "tsroutes"
    assert json.loads(admin_env["TSROUTES_PLANS"])["standard"] == {"requests_per_day": 10000, "requests_per_second": 5, "burst": 20}
    assert "password" not in json.dumps(functions).lower(), "the console login is never in the template; it is read from Parameter Store"

    policies = {policy["Properties"]["Roles"][0]["Ref"]: json.dumps(policy["Properties"]["PolicyDocument"]) for policy in template.values() if policy["Type"] == "AWS::IAM::Policy"}
    front_policy = next(text for role, text in policies.items() if role.startswith("FrontDoor"))
    admin_policy = next(text for role, text in policies.items() if role.startswith("Admin"))
    assert ":function:tsroutes-ad" in front_policy and ":function:tsroutes-ie" in front_policy and ":function:*" not in front_policy
    assert "dynamodb:UpdateItem" in front_policy and "dynamodb:Scan" not in front_policy and "apigateway" not in front_policy and "ssm:" not in front_policy
    assert "ssm:GetParameter" in admin_policy and ":parameter/tsroutes/console-login" in admin_policy
    assert "/apikeys" in admin_policy and "/usageplans/*/keys" in admin_policy and "/restapis" not in admin_policy


def test_scheduled_jobs():
    rules = {rule["Properties"]["ScheduleExpression"]: rule["Properties"]["Targets"][0]["Input"] for rule in platform().find_resources("AWS::Events::Rule").values()}
    assert rules == {"rate(1 hour)": '{"action":"sweep"}', "rate(5 minutes)": '{"warm":true}'}
    assert len(platform(keep_warm=False).find_resources("AWS::Events::Rule")) == 1


def test_custom_domain_is_added_only_when_the_dns_zone_is_known():
    plain = platform()
    plain.resource_count_is("AWS::ApiGateway::DomainName", 0)
    assert "execute-api" in json.dumps(plain.to_json()["Outputs"]["ApiUrl"]["Value"])

    template = platform(hostname="routes.tourstruct.net", domain="tourstruct.net", hosted_zone_id="Z0123456789ABCDEFGHIJ")
    template.has_resource_properties("AWS::CertificateManager::Certificate", {"DomainName": "routes.tourstruct.net", "ValidationMethod": "DNS"})
    template.has_resource_properties("AWS::ApiGateway::DomainName", {"DomainName": "routes.tourstruct.net", "SecurityPolicy": "TLS_1_2", "EndpointConfiguration": {"Types": ["REGIONAL"]}})
    template.has_resource_properties("AWS::Route53::RecordSet", {"Name": "routes.tourstruct.net.", "Type": "A", "HostedZoneId": "Z0123456789ABCDEFGHIJ"})
    template.resource_count_is("AWS::ApiGateway::BasePathMapping", 1)
    outputs = template.to_json()["Outputs"]
    assert outputs["ApiUrl"]["Value"] == "https://routes.tourstruct.net" and outputs["ConsoleUrl"]["Value"] == "https://routes.tourstruct.net/admin"
    assert services(template) == {"ApiGateway", "Lambda", "DynamoDB", "IAM", "Logs", "Events", "CertificateManager", "Route53"}


def test_budget_alert_is_optional():
    platform().resource_count_is("AWS::Budgets::Budget", 0)
    platform(budget_email="me@example.org", budget_usd=3).has_resource_properties(
        "AWS::Budgets::Budget",
        {"Budget": Match.object_like({"BudgetName": "tsroutes-monthly", "BudgetLimit": {"Amount": 3, "Unit": "USD"}}), "NotificationsWithSubscribers": [Match.object_like({"Subscribers": [{"Address": "me@example.org", "SubscriptionType": "EMAIL"}]})]},
    )


def test_router_config_uses_the_project_prefix():
    if not (ROOT / "data" / "ad" / "manifest.json").exists():
        pytest.skip("Region 'ad' is not built.")
    assert router_config(["ad"], "acme")["ad"]["function"] == "acme-ad"
    with pytest.raises(StagingError, match="missing"):
        router_config(["zz"], "acme")


def test_platform_functions_need_no_heavy_packages():
    """The front door and the console are deployed as plain source; they must not import the engine or pydantic."""
    code = "import sys; sys.modules['valhalla'] = None; sys.modules['pydantic'] = None; sys.path.insert(0, 'src'); import tsroutes.platform.front, tsroutes.platform.admin"
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
