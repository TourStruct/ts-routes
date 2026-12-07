#!/usr/bin/env python3
"""CDK app. Normally run through the scripts, which add checks and print addresses.

    cdk deploy -c region=ad --parameters <prefix>-ad:HandleSecret=<random>    one region (scripts/deploy.sh)
    cdk deploy -c platform=ie,ad                                               the public side (scripts/deploy_platform.sh)

Project name, resource prefix, domain, plans and prices come from config/project.json.
Other settings are CDK context values (-c name=value):

  for a region
    region          region id, the same as config/regions/<id>.json
    arch            arm64 or x86_64 (default: the computer you build on)
    memory          Lambda memory in MB (default 2048)
    keepWarm        true or false (default true)
    transitUrl      MOTIS 2 compatible public-transport server (default: none)
    weather         off or open-meteo (default off)
    contact         e-mail or website sent to the optional providers

  for the platform
    platform        comma-separated region ids served by the public API
    hostedZoneId    Route 53 zone of the domain; without it the AWS-assigned address is used
    subdomain       overrides "subdomain" in config/project.json
    keepWarm        true or false (default true)
    budgetEmail     address alerted when the month's AWS bill passes budgetUsd
    budgetUsd       default 5
"""

from __future__ import annotations

import platform as host_platform
import sys
from pathlib import Path

import aws_cdk as cdk

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from staging import ROOT, StagingError, router_config, stage_image  # noqa: E402
from stacks import PlatformOptions, PlatformStack, RegionOptions, RegionStack  # noqa: E402
from tsroutes.platform.project import ProjectError, load_project  # noqa: E402


def main() -> None:
    app = cdk.App()

    def context(name: str, default: str = "") -> str:
        value = app.node.try_get_context(name)
        return default if value is None else str(value)

    region = context("region")
    served = [item for item in context("platform").split(",") if item]
    if not region and not served:
        sys.exit("Nothing to do. Pass -c region=<id> to deploy a region or -c platform=<id>,<id> to deploy the public side. See infra/app.py.")

    try:
        project = load_project(ROOT)
        keep_warm = context("keepWarm", "true").lower() != "false"
        if region:
            arch = context("arch") or ("arm64" if host_platform.machine().lower() in ("arm64", "aarch64") else "x86_64")
            options = RegionOptions(
                region_id=region,
                image_dir=stage_image(region),
                prefix=project.slug,
                architecture=arch,
                memory_mb=int(context("memory", "2048")),
                keep_warm=keep_warm,
                transit_url=context("transitUrl"),
                weather=context("weather", "off"),
                contact=context("contact"),
                reserved_concurrency=int(context("reservedConcurrency", "0")) or None,
            )
            name = project.function_name(region)
            # Image tags start with the stack name, so old images of this region can be found and deleted.
            stack = RegionStack(app, name, options, synthesizer=cdk.DefaultStackSynthesizer(docker_tag_prefix=f"{name}-"))
            # Cost-allocation tags on every taggable resource (function, table, log group, keep-warm rule), so Cost Explorer
            # can group the engines once the owner activates `project` and `region-id` as cost-allocation tags.
            cdk.Tags.of(stack).add("project", project.slug)
            cdk.Tags.of(stack).add("region-id", region)
        if served:
            subdomain = context("subdomain") or project.subdomain
            hosted_zone_id = context("hostedZoneId")
            PlatformStack(
                app,
                f"{project.slug}-platform",
                PlatformOptions(
                    prefix=project.slug,
                    project_name=project.name,
                    regions=router_config(served, project.slug),
                    plans=project.plans,
                    prices=project.prices,
                    login_parameter=project.login_parameter,
                    source_dir=ROOT / "src",
                    hostname=f"{subdomain}.{project.domain}" if hosted_zone_id and subdomain and project.domain else "",
                    domain=project.domain,
                    hosted_zone_id=hosted_zone_id,
                    keep_warm=keep_warm,
                    budget_email=context("budgetEmail"),
                    budget_usd=float(context("budgetUsd", "5")),
                ),
            )
    except (StagingError, ProjectError) as error:
        sys.exit(f"ERROR: {error}")
    app.synth()


if __name__ == "__main__":
    main()
