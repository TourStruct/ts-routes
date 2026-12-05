"""AWS resources, written with the AWS CDK.

RegionStack    one region's routing function and its route table. Not reachable from the internet.
PlatformStack  the public API, client API keys and plans, usage metering, and the admin console.

Every resource name starts with the project prefix from config/project.json, so this project
can share an AWS account with others. There is no ECS, EC2, Fargate, load balancer or private
network anywhere in these stacks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from aws_cdk import ArnFormat, CfnOutput, CfnParameter, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as route53_targets
from constructs import Construct


def _error_body(code: str, message: str, retryable: bool, hint: str) -> str:
    return json.dumps({"ok": False, "error": {"code": code, "message": message, "retryable": retryable, "hint": hint, "details": {}}})


GATEWAY_ERRORS = [
    ("InvalidApiKey", apigw.ResponseType.INVALID_API_KEY, "403", _error_body("FORBIDDEN", "Missing, unknown or retired API key. Send your key in the x-api-key header.", False, "Check the x-api-key header, or ask for a new key.")),
    ("MissingToken", apigw.ResponseType.MISSING_AUTHENTICATION_TOKEN, "404", _error_body("NOT_FOUND", "No such endpoint.", False, "See GET /v1/coverage and the API reference.")),
    ("Throttled", apigw.ResponseType.THROTTLED, "429", _error_body("RATE_LIMITED", "Too many requests per second for this API key.", True, "Back off and retry.")),
    ("QuotaExceeded", apigw.ResponseType.QUOTA_EXCEEDED, "429", _error_body("RATE_LIMITED", "The daily request quota of this API key is used up.", False, "Try again tomorrow or ask for a bigger plan.")),
    ("IntegrationTimeout", apigw.ResponseType.INTEGRATION_TIMEOUT, "504", _error_body("UPSTREAM_TIMEOUT", "The request took too long.", True, "Retry once.")),
]


@dataclass
class RegionOptions:
    region_id: str
    image_dir: Path
    prefix: str = "tsroutes"
    architecture: str = "arm64"
    memory_mb: int = 2048
    keep_warm: bool = True
    transit_url: str = ""
    weather: str = "off"
    contact: str = ""
    reserved_concurrency: int | None = None


class RegionStack(Stack):
    """One region: the routing function (engine + map data) and the table of route records."""

    def __init__(self, scope: Construct, construct_id: str, options: RegionOptions, **kwargs) -> None:
        super().__init__(scope, construct_id, description=f"{options.prefix}: routing function and route table for region {options.region_id}.", **kwargs)
        name = f"{options.prefix}-{options.region_id}"

        secret = CfnParameter(
            self,
            "HandleSecret",
            type="String",
            no_echo=True,
            min_length=16,
            description="Random string used to sign location and route handles. scripts/deploy.sh creates one.",
        )

        table = dynamodb.Table(
            self,
            "Table",
            partition_key=dynamodb.Attribute(name="id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="exp",
            removal_policy=RemovalPolicy.DESTROY,
        )
        log_group = logs.LogGroup(self, "Logs", log_group_name=f"/aws/lambda/{name}", retention=logs.RetentionDays.ONE_MONTH, removal_policy=RemovalPolicy.DESTROY)

        arm = options.architecture == "arm64"
        function = lambda_.DockerImageFunction(
            self,
            "Function",
            function_name=name,
            description="Valhalla routing engine and API code for one region. Runs only while answering a request.",
            code=lambda_.DockerImageCode.from_image_asset(str(options.image_dir), platform=ecr_assets.Platform.LINUX_ARM64 if arm else ecr_assets.Platform.LINUX_AMD64),
            architecture=lambda_.Architecture.ARM_64 if arm else lambda_.Architecture.X86_64,
            memory_size=options.memory_mb,
            timeout=Duration.seconds(29),
            # Guarantees and caps this many concurrent copies. Free, but taken from the account's Lambda capacity.
            reserved_concurrent_executions=options.reserved_concurrency,
            log_group=log_group,
            environment={
                "TSROUTES_TABLE": table.table_name,
                "TSROUTES_HANDLE_SECRET": secret.value_as_string,
                "TSROUTES_TRANSIT_URL": options.transit_url,
                "TSROUTES_WEATHER": options.weather,
                "TSROUTES_CONTACT": options.contact,
            },
        )
        table.grant_read_write_data(function)

        if options.keep_warm:
            # While a copy is still reading its tile archive, its ping sends the next ping to itself at once.
            # Its own exact ARN, built from the name: referring to the function itself would be a cycle.
            own_arn = self.format_arn(service="lambda", resource="function", resource_name=name, arn_format=ArnFormat.COLON_RESOURCE_NAME)
            function.add_to_role_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=[own_arn]))
            events.Rule(
                self,
                "KeepWarm",
                description="Pings the function every 5 minutes so most requests avoid a cold start.",
                schedule=events.Schedule.rate(Duration.minutes(5)),
                targets=[targets.LambdaFunction(function, event=events.RuleTargetInput.from_object({"warm": True}))],
            )

        CfnOutput(self, "FunctionName", value=function.function_name)
        CfnOutput(self, "TableName", value=table.table_name)


@dataclass
class PlatformOptions:
    prefix: str
    project_name: str
    regions: dict
    plans: dict
    prices: dict
    login_parameter: str
    source_dir: Path
    hostname: str = ""
    domain: str = ""
    hosted_zone_id: str = ""
    keep_warm: bool = True
    budget_email: str = ""
    budget_usd: float = 5.0
    admin_requests_per_second: int = 5
    extra: dict = field(default_factory=dict)


class PlatformStack(Stack):
    """The public side: one API, per-client keys with plans, usage metering and the admin console."""

    def __init__(self, scope: Construct, construct_id: str, options: PlatformOptions, **kwargs) -> None:
        super().__init__(scope, construct_id, description=f"{options.prefix}: public API, client API keys, usage metering and admin console.", **kwargs)
        prefix = options.prefix
        code = lambda_.Code.from_asset(str(options.source_dir), exclude=["**/__pycache__", "**/*.pyc", "*.egg-info"])

        table = dynamodb.Table(
            self,
            "PlatformTable",
            table_name=f"{prefix}-platform",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="exp",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # --- front door: routes each request to its region and records usage for the calling key
        front = lambda_.Function(
            self,
            "FrontDoor",
            function_name=f"{prefix}-front",
            description="Front door: forwards each request to its region and records usage per API key.",
            runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64,
            handler="tsroutes.platform.front.handler",
            code=code,
            memory_size=256,
            timeout=Duration.seconds(29),
            log_group=logs.LogGroup(self, "FrontLogs", log_group_name=f"/aws/lambda/{prefix}-front", retention=logs.RetentionDays.ONE_MONTH, removal_policy=RemovalPolicy.DESTROY),
            environment={"TSROUTES_REGIONS": json.dumps(options.regions, separators=(",", ":")), "TSROUTES_PLATFORM_TABLE": table.table_name},
        )
        front.add_to_role_policy(
            iam.PolicyStatement(
                actions=["lambda:InvokeFunction"],
                resources=[self.format_arn(service="lambda", resource="function", resource_name=entry["function"], arn_format=ArnFormat.COLON_RESOURCE_NAME) for entry in options.regions.values()],
            )
        )
        table.grant(front, "dynamodb:UpdateItem")

        # --- public API
        api = apigw.RestApi(
            self,
            "Api",
            rest_api_name=prefix,
            description=f"{options.project_name}: journey-planning API and admin console.",
            endpoint_types=[apigw.EndpointType.REGIONAL],
            cloud_watch_role=False,
            deploy_options=apigw.StageOptions(
                stage_name="prod",
                throttling_rate_limit=100,
                throttling_burst_limit=200,
                method_options={
                    "/admin/ANY": apigw.MethodDeploymentOptions(throttling_rate_limit=options.admin_requests_per_second, throttling_burst_limit=options.admin_requests_per_second * 2),
                    "/admin/{proxy+}/ANY": apigw.MethodDeploymentOptions(throttling_rate_limit=options.admin_requests_per_second, throttling_burst_limit=options.admin_requests_per_second * 2),
                },
            ),
        )
        for construct_id, response_type, status, body in GATEWAY_ERRORS:
            api.add_gateway_response(construct_id, type=response_type, status_code=status, templates={"application/json": body})

        # Client traffic: an API key is required, so unknown or retired keys never reach a function.
        v1 = api.root.add_resource("v1")
        v1.add_proxy(any_method=True, default_integration=apigw.LambdaIntegration(front), default_method_options=apigw.MethodOptions(api_key_required=True))

        # One usage plan per plan in config/project.json. API Gateway applies quota and rate per key.
        plans: dict[str, dict] = {}
        for plan_name, limits in options.plans.items():
            plan = api.add_usage_plan(
                f"Plan{plan_name.capitalize()}",
                name=f"{prefix}-{plan_name}",
                description=f"{options.project_name} plan '{plan_name}'",
                throttle=apigw.ThrottleSettings(rate_limit=limits["requests_per_second"], burst_limit=limits["burst"]),
                quota=apigw.QuotaSettings(limit=limits["requests_per_day"], period=apigw.Period.DAY),
            )
            plan.add_api_stage(stage=api.deployment_stage)
            plans[plan_name] = dict(limits)

        # --- admin console
        admin = lambda_.Function(
            self,
            "Admin",
            function_name=f"{prefix}-admin",
            description="Admin console: clients, API keys, usage and cost per client.",
            runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64,
            handler="tsroutes.platform.admin.handler",
            code=code,
            memory_size=512,
            timeout=Duration.seconds(20),
            log_group=logs.LogGroup(self, "AdminLogs", log_group_name=f"/aws/lambda/{prefix}-admin", retention=logs.RetentionDays.ONE_MONTH, removal_policy=RemovalPolicy.DESTROY),
            environment={
                "TSROUTES_PLATFORM_TABLE": table.table_name,
                # Limits only. The function finds each usage plan by its name at run time.
                "TSROUTES_PLANS": json.dumps(plans, separators=(",", ":")),
                "TSROUTES_LOGIN_PARAMETER": options.login_parameter,
                "TSROUTES_PRICES": json.dumps(options.prices, separators=(",", ":")),
                "TSROUTES_PROJECT_NAME": options.project_name,
                "TSROUTES_PREFIX": prefix,
            },
        )
        table.grant_read_write_data(admin)
        admin.add_to_role_policy(
            iam.PolicyStatement(
                actions=["ssm:GetParameter"],
                resources=[self.format_arn(service="ssm", resource="parameter", resource_name=options.login_parameter.lstrip("/"))],
            )
        )
        gateway_arn = f"arn:{self.partition}:apigateway:{self.region}::"
        admin.add_to_role_policy(
            iam.PolicyStatement(
                actions=["apigateway:GET", "apigateway:POST", "apigateway:PATCH", "apigateway:DELETE", "apigateway:PUT"],
                resources=[f"{gateway_arn}/apikeys", f"{gateway_arn}/apikeys/*", f"{gateway_arn}/usageplans", f"{gateway_arn}/usageplans/*/keys", f"{gateway_arn}/usageplans/*/keys/*", f"{gateway_arn}/tags/*"],
            )
        )
        console = api.root.add_resource("admin")
        console.add_method("ANY", apigw.LambdaIntegration(admin))
        console.add_proxy(any_method=True, default_integration=apigw.LambdaIntegration(admin))

        events.Rule(
            self,
            "RetireKeys",
            description="Every hour: retire API keys whose grace period has ended.",
            schedule=events.Schedule.rate(Duration.hours(1)),
            targets=[targets.LambdaFunction(admin, event=events.RuleTargetInput.from_object({"action": "sweep"}))],
        )
        if options.keep_warm:
            events.Rule(
                self,
                "KeepWarm",
                description="Pings the front door every 5 minutes so most requests avoid a cold start.",
                schedule=events.Schedule.rate(Duration.minutes(5)),
                targets=[targets.LambdaFunction(front, event=events.RuleTargetInput.from_object({"warm": True}))],
            )

        # --- own address under your domain, when the DNS zone is in this account
        execute_url = f"https://{api.rest_api_id}.execute-api.{self.region}.amazonaws.com/prod"
        public_url = execute_url
        if options.hostname and options.hosted_zone_id:
            zone = route53.HostedZone.from_hosted_zone_attributes(self, "Zone", hosted_zone_id=options.hosted_zone_id, zone_name=options.domain)
            certificate = acm.Certificate(self, "Certificate", domain_name=options.hostname, validation=acm.CertificateValidation.from_dns(zone))
            api.add_domain_name("Domain", domain_name=options.hostname, certificate=certificate, endpoint_type=apigw.EndpointType.REGIONAL, security_policy=apigw.SecurityPolicy.TLS_1_2)
            route53.ARecord(self, "DnsRecord", zone=zone, record_name=options.hostname, target=route53.RecordTarget.from_alias(route53_targets.ApiGateway(api)))
            public_url = f"https://{options.hostname}"

        if options.budget_email:
            budgets.CfnBudget(
                self,
                "Budget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_name=f"{prefix}-monthly",
                    budget_type="COST",
                    time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=options.budget_usd, unit="USD"),
                ),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(notification_type="ACTUAL", comparison_operator="GREATER_THAN", threshold=80, threshold_type="PERCENTAGE"),
                        subscribers=[budgets.CfnBudget.SubscriberProperty(subscription_type="EMAIL", address=options.budget_email)],
                    )
                ],
            )

        CfnOutput(self, "ApiUrl", value=public_url, description="Base URL for clients. Append /v1/coverage to test.")
        CfnOutput(self, "ConsoleUrl", value=f"{public_url}/admin", description="Admin console.")
        CfnOutput(self, "AwsUrl", value=execute_url, description="The address AWS assigned; always works, also without your own domain.")
        CfnOutput(self, "LoginParameter", value=options.login_parameter, description="Parameter Store name that holds the console login.")
