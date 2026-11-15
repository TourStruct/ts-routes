"""Project settings from config/project.json: name, resource prefix, domain, plans, prices.

The prefix ("slug") goes in front of every AWS resource name and parameter path, so this
project can share an AWS account with others without clashing.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .pricing import DEFAULT_PRICES


class ProjectError(RuntimeError):
    pass


@dataclass(frozen=True)
class Project:
    name: str
    slug: str
    domain: str
    subdomain: str
    plans: dict
    prices: dict

    @property
    def hostname(self) -> str:
        return f"{self.subdomain}.{self.domain}" if self.domain and self.subdomain else ""

    @property
    def login_parameter(self) -> str:
        return f"/{self.slug}/console-login"

    @property
    def platform_table(self) -> str:
        return f"{self.slug}-platform"

    def function_name(self, region: str) -> str:
        return f"{self.slug}-{region}"


def load_project(root: Path) -> Project:
    path = Path(root) / "config" / "project.json"
    raw = json.loads(path.read_text())
    slug = raw.get("slug", "")
    if not re.fullmatch(r"[a-z][a-z0-9]{2,15}", slug):
        raise ProjectError("config/project.json: 'slug' must be 3 to 16 lowercase letters or digits, starting with a letter.")
    plans = raw.get("plans") or {}
    if not plans:
        raise ProjectError("config/project.json: at least one plan is required.")
    for name, plan in plans.items():
        if not re.fullmatch(r"[a-z][a-z0-9]{1,15}", name):
            raise ProjectError(f"config/project.json: plan name '{name}' must be lowercase letters or digits.")
        for field in ("requests_per_day", "requests_per_second", "burst"):
            if not isinstance(plan.get(field), int) or plan[field] < 1:
                raise ProjectError(f"config/project.json: plan '{name}' needs a whole number above 0 for '{field}'.")
    unknown = set(raw.get("prices_usd") or {}) - set(DEFAULT_PRICES)
    if unknown:
        raise ProjectError(f"config/project.json: unknown price names: {', '.join(sorted(unknown))}.")
    return Project(
        name=raw.get("name") or slug,
        slug=slug,
        domain=(raw.get("domain") or "").strip().lower(),
        subdomain=(raw.get("subdomain") or "").strip().lower(),
        plans=plans,
        prices={**DEFAULT_PRICES, **(raw.get("prices_usd") or {})},
    )
