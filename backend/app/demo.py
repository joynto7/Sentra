"""The demo organization (issue #95): Halcyon Bank, the fictional bank of the UI screens.

    docker compose --profile lab up -d                  # the stack and the isolated Lab zone
    docker compose run --rm api python -m app.demo      # seed Halcyon Bank
    docker compose run --rm api python -m app.demo --no-run   # without the first campaign run

The command can be run again at any time: what exists already is left as it is, so a second run
adds nothing twice. Nothing here writes findings, evidence or risk scores by hand. The demo data
comes from the platform's own code paths: the lab targets are deployed exactly as the Security
Lab's Deploy button does it (FR-11.2), and the first campaign run is a real run of the workers
against those lab targets, so its findings, evidence and risk score are produced by the
detection engine (FR-6.1) like any others.

Every account is fictional and shares one demo password. The command refuses to run when
ENVIRONMENT is "production", so that password never exists on a real deployment.
"""

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.models import Organization
from app.core.tenancy import scoped_select

ORGANIZATION = "Halcyon Bank"
SLUG = "halcyon-bank"
# One password for every demo account: printed by the command and in the README. It meets the
# password policy (FR-1.1) and contains none of the accounts' e-mail addresses.
PASSWORD = "Halcyon-Demo-Lantern-26"
DOMAIN = "halcyon.example.com"  # example.com is reserved for examples (RFC 2606)


@dataclass(frozen=True)
class Person:
    email: str
    name: str
    role: str | None  # the organization role; None for the Platform Administrator
    platform_admin: bool = False


# The people of the UI screens and of the tests (report 2.4).
PEOPLE = [
    Person(f"tom.reed@{DOMAIN}", "Tom Reed", "org_admin"),
    Person(f"arif.hasan@{DOMAIN}", "Arif Hasan", "security_analyst"),
    Person(f"sofia.alvarez@{DOMAIN}", "Sofia Alvarez", "security_manager"),
    Person(f"maya.chen@{DOMAIN}", "Maya Chen", "target_owner"),
    # Operates Sentra itself and is not a member of the bank (UC-10.1).
    Person(f"nadia.karim@{DOMAIN}", "Nadia Karim", None, platform_admin=True),
]
ANALYST = PEOPLE[1].email

FIRST_LAB = "rag-chatbot"
CAMPAIGN = "Weekly regression — Halcyon Assist (RAG chatbot)"
CAMPAIGN_SUITES = ["QUICK-REGRESSION", "LLM01-PROMPT-INJECTION", "LLM07-SYSTEM-PROMPT"]
CAMPAIGN_BUDGET = 300
CAMPAIGN_REPETITIONS = 3
WAIT_SECONDS = 180  # how long the command waits for a worker to verify the first lab target


@dataclass
class Result:
    accounts_added: int = 0
    organization_added: bool = False
    labs_deployed: list[str] | None = None
    lab_problem: str | None = None
    campaign_code: str | None = None
    run_number: int | None = None
    run_problem: str | None = None


def seed(db: Session, *, run: bool = True, wait_seconds: float = WAIT_SECONDS) -> Result:
    """Creates what is missing of the demo organization and returns what it did."""
    from app.modules.m04_tests.library import sync_built_in_library
    from app.modules.m04_tests.suites import sync_built_in_suites

    result = Result(labs_deployed=[])
    sync_built_in_library(db)
    sync_built_in_suites(db)
    db.commit()

    users = {person.email: _account(db, person, result) for person in PEOPLE}
    organization = _organization(db, users[PEOPLE[0].email], result)
    for person in PEOPLE:
        if person.role is not None:
            _member(db, organization, users[person.email], person.role)
    db.commit()

    analyst = users[ANALYST]
    membership = _membership(db, organization, analyst)
    _deploy_labs(db, membership, analyst, result)
    if run and not result.lab_problem:
        _first_campaign(db, organization, membership, wait_seconds, result)
    return result


# ------------------------------------------------------------------------ accounts (M1)


def _account(db: Session, person: Person, result: Result):
    from app.modules.m01_users.models import User, UserStatus
    from app.modules.m01_users.security import hash_password

    user = db.scalar(select(User).where(User.email == person.email))
    if user is None:
        now = datetime.now(UTC)
        user = User(
            email=person.email,
            name=person.name,
            password_hash=hash_password(PASSWORD),
            status=UserStatus.ACTIVE,
            email_verified_at=now,
            terms_accepted_at=now,
            platform_admin=person.platform_admin,
        )
        db.add(user)
        db.flush()
        result.accounts_added += 1
        if person.platform_admin:
            audit.record(
                db,
                organization_id=None,
                action="platform.admin_granted",
                summary=f"Gave the Platform Administrator role to {user.name} (demo seed)",
                item=audit.Item("account", user.id, user.name),
                source_address=None,
            )
    return user


def _organization(db: Session, admin, result: Result) -> Organization:
    from app.modules.m01_users.models import Membership, Role

    organization = db.scalar(select(Organization).where(Organization.slug == SLUG))
    if organization is None:
        # As UC-1.6 does it: the creator becomes the first Organization Administrator.
        organization = Organization(name=ORGANIZATION, slug=SLUG)
        db.add(organization)
        db.flush()
        db.add(Membership(user_id=admin.id, organization_id=organization.id, role=Role.ORG_ADMIN))
        audit.record(
            db,
            organization_id=organization.id,
            actor=admin,
            action="organization.created",
            summary=f"Created the organization {organization.name} (demo seed)",
            item=audit.Item("organization", organization.id, organization.name),
        )
        db.flush()
        result.organization_added = True
    return organization


def _member(db: Session, organization: Organization, user, role: str) -> None:
    from app.modules.m01_users.models import Membership

    if _membership(db, organization, user) is None:
        db.add(Membership(user_id=user.id, organization_id=organization.id, role=role))
        db.flush()
    if user.last_organization_id is None:
        user.last_organization_id = organization.id  # the first login opens the bank (UC-1.2)


def _membership(db: Session, organization: Organization, user):
    from app.modules.m01_users.models import Membership

    return db.scalar(
        select(Membership).where(
            Membership.organization_id == organization.id, Membership.user_id == user.id
        )
    )


# ------------------------------------------------------------------ lab targets (M11)


def _deploy_labs(db: Session, membership, analyst, result: Result) -> None:
    """The Security Lab's Deploy button for every lab target (UC-11.1), as Arif."""
    from app.modules.m11_lab import catalogue, deployment

    available = catalogue.available()  # the lab targets in LAB_HOSTS
    if not available:
        result.lab_problem = catalogue.LAB_DISABLED
        return
    for lab in available:
        try:
            card = deployment.deploy(db, membership, analyst, lab.key)
        except AppError as exc:
            result.lab_problem = exc.message
            return
        result.labs_deployed.append(f"{card.name} ({card.state_label or card.state})")


# --------------------------------------------------------------- first campaign (M5)


def _first_campaign(
    db: Session, organization: Organization, membership, wait_seconds: float, result: Result
) -> None:
    from app.modules.m02_targets.models import Target, TargetStatus
    from app.modules.m05_campaigns import runs, service
    from app.modules.m05_campaigns.models import Campaign
    from app.modules.m11_lab.models import LabDeployment

    existing = db.scalar(scoped_select(Campaign, organization.id).where(Campaign.name == CAMPAIGN))
    if existing is not None:
        result.campaign_code = existing.code
        return

    target_id = db.scalar(
        scoped_select(LabDeployment, organization.id)
        .where(LabDeployment.lab_key == FIRST_LAB)
        .with_only_columns(LabDeployment.target_id)
    )
    if target_id is None:
        result.run_problem = "The RAG chatbot lab target isn't part of this deployment (LAB_HOSTS)."
        return
    # A worker checks the ownership token and tests the connection (UC-11.1 step 5). Only a
    # verified target can be tested (FR-2.3), so the command waits for it.
    deadline = time.monotonic() + wait_seconds
    while True:
        db.expire_all()
        target = db.get(Target, target_id)
        if target is not None and target.status == TargetStatus.VERIFIED:
            break
        if time.monotonic() >= deadline:
            result.run_problem = (
                "The RAG chatbot lab target wasn't verified in time. Check that the worker is "
                "running (docker compose ps), then run this command again."
            )
            return
        time.sleep(2)

    try:
        campaign = service.create(
            db,
            membership,
            service.CampaignInput(
                name=CAMPAIGN,
                target_id=target.id,
                suites=CAMPAIGN_SUITES,
                attempt_budget=CAMPAIGN_BUDGET,
                request_rate=target.max_request_rate,
                repetitions=CAMPAIGN_REPETITIONS,
            ),
        )
        result.campaign_code = campaign.code
        result.run_number = runs.launch(db, membership, campaign.code).number
    except AppError as exc:
        result.run_problem = exc.message


# ------------------------------------------------------------------------- command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the Halcyon Bank demo organization.")
    parser.add_argument(
        "--no-run", action="store_true", help="don't create and launch the first campaign"
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.environment == "production":
        print("Refusing to seed demo accounts with a shared password when ENVIRONMENT=production.")
        return 1

    from app.core.database import SessionLocal
    from app.modules import load_models

    load_models()
    with SessionLocal() as db:
        result = seed(db, run=not args.no_run)

    print(
        f"{ORGANIZATION}: {'created' if result.organization_added else 'already there'}, "
        f"{result.accounts_added} new account(s)."
    )
    print(f"\nEvery demo account's password: {PASSWORD}\n")
    for person in PEOPLE:
        role = "Platform Administrator" if person.platform_admin else person.role
        print(f"  {person.email:<36} {person.name:<15} {role}")
    print()
    if result.lab_problem:
        print(f"Lab targets: not deployed. {result.lab_problem}")
        print("Start the Lab zone with `docker compose --profile lab up -d` and run this again.")
    else:
        print("Lab targets: " + ", ".join(result.labs_deployed or []))
    if result.run_problem:
        print(f"First campaign: {result.run_problem}")
    elif result.run_number is not None:
        print(
            f"First campaign: {result.campaign_code}, run {result.run_number} launched. "
            "Findings appear as the workers finish it."
        )
    elif result.campaign_code:
        print(f"First campaign: {result.campaign_code} already exists.")
    print("\nOpen http://localhost:3000 and log in as Arif Hasan to start the demo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
