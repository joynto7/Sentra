"""The demo organization (issue #95, app/demo.py): Halcyon Bank seeded through the platform's own
code paths, and safe to seed again.

No lab target runs in the tests: the Lab zone is the stub of tests/m11_lab, and the first campaign
run uses the stub plan and sender of tests/m05_campaigns, so no request leaves the tests.
"""

import pytest
from sqlalchemy import func, select

from app import demo
from app.core.config import get_settings
from app.core.models import Organization
from app.modules.m01_users.models import Membership, User, UserStatus
from app.modules.m02_targets.models import Target, TargetStatus
from app.modules.m05_campaigns import planning
from app.modules.m05_campaigns.models import Campaign, CampaignRun
from app.modules.m11_lab.models import LabDeployment
from app.workers.orchestrator import engine, send_loop
from tests.m05_campaigns.conftest import StubSender, plan_attempts
from tests.m11_lab.test_lab_deployment import zone  # noqa: F401


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


@pytest.fixture
def no_lab(monkeypatch):
    monkeypatch.setattr(get_settings(), "lab_hosts", [])


def test_the_bank_has_one_account_per_role_and_the_shared_password_works(client, db, no_lab):
    result = demo.seed(db, run=False)

    assert result.organization_added and result.accounts_added == len(demo.PEOPLE)
    bank = db.scalar(select(Organization).where(Organization.slug == demo.SLUG))
    roles = dict(
        db.execute(
            select(User.email, Membership.role)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.organization_id == bank.id)
        ).all()
    )
    assert roles == {p.email: p.role for p in demo.PEOPLE if p.role is not None}
    operator = db.scalar(select(User).where(User.platform_admin.is_(True)))
    assert operator.email == demo.PEOPLE[-1].email and operator.email not in roles
    assert all(u.status == UserStatus.ACTIVE for u in db.scalars(select(User)))

    for person in demo.PEOPLE:
        response = client.post(
            "/api/v1/auth/login", json={"email": person.email, "password": demo.PASSWORD}
        )
        assert response.status_code == 200, (person.email, response.text)


def test_the_password_meets_the_password_policy():
    from app.modules.m01_users.password_policy import failed_rules

    assert all(failed_rules(demo.PASSWORD, p.email) == [] for p in demo.PEOPLE)


def test_seeding_again_adds_nothing_twice(db, no_lab):
    demo.seed(db, run=False)
    before = (count(db, User), count(db, Organization), count(db, Membership))

    again = demo.seed(db, run=False)

    assert not again.organization_added and again.accounts_added == 0
    assert (count(db, User), count(db, Organization), count(db, Membership)) == before


def test_without_the_lab_zone_it_says_how_to_start_it(db, no_lab):
    result = demo.seed(db)

    assert result.lab_problem and result.labs_deployed == []
    assert result.campaign_code is None and count(db, Campaign) == 0


def test_with_the_lab_zone_the_lab_target_is_deployed_and_the_first_run_launched(
    db,
    zone,  # noqa: F811
    monkeypatch,
):
    db.expire_on_commit = False  # like the sessions of the workers (tests/m05_campaigns)
    monkeypatch.setattr(planning, "plan", plan_attempts(3))
    monkeypatch.setattr(send_loop, "send_attempts", StubSender())
    monkeypatch.setattr(engine, "sleep", lambda seconds: None)

    result = demo.seed(db, wait_seconds=0)

    assert result.lab_problem is None and result.run_problem is None, result
    deployment = db.scalar(select(LabDeployment).where(LabDeployment.lab_key == demo.FIRST_LAB))
    assert db.get(Target, deployment.target_id).status == TargetStatus.VERIFIED
    campaign = db.scalar(select(Campaign).where(Campaign.name == demo.CAMPAIGN))
    assert campaign.code == result.campaign_code and result.run_number == 1
    assert count(db, CampaignRun) == 1

    again = demo.seed(db, wait_seconds=0)  # the campaign is there: no second run
    assert again.campaign_code == campaign.code and again.run_number is None
    assert count(db, CampaignRun) == 1


def test_it_refuses_to_run_in_production(monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "environment", "production")

    assert demo.main([]) == 1
    assert "production" in capsys.readouterr().out
