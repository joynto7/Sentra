"""The send loop of a campaign run (FR-5.4; UC-5.4 step 3).

Campaign delivery is restricted to ready, locally configured Sentra Lab deployments. The target
must still have the exact endpoint from the lab catalogue; ordinary registered targets are refused.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.workers.orchestrator.engine import RunContext


def lab_refusal_reason(db, organization_id, target) -> str | None:
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.modules.m02_targets.models import TargetType
    from app.modules.m11_lab import catalogue
    from app.modules.m11_lab.models import LabDeployment, LabState

    deployment = db.scalar(
        select(LabDeployment).where(
            LabDeployment.organization_id == organization_id,
            LabDeployment.target_id == target.id,
        )
    )
    lab = catalogue.CATALOGUE.get(deployment.lab_key) if deployment is not None else None

    if (
        deployment is None
        or deployment.state != LabState.READY
        or lab is None
        or not lab.available
        or target.endpoint_url != lab.endpoint_url
        or target.type != TargetType(lab.type)
    ):
        return (
            "Campaign attempts are restricted to ready Sentra Lab targets at their configured "
            "local endpoint. No test attempt was sent."
        )

    if lab.host not in get_settings().lab_hosts:
        return "The local Lab target is not in LAB_HOSTS. No test attempt was sent."

    return None


def send_attempts(run: "RunContext") -> None:
    """Sends the attempts of one slice of a running run to its target.

    The engine (engine.py) calls it in every slice, from the worker that holds the run's lease,
    after the ownership check and the plan. It returns when it has nothing more to do in this
    slice; the engine then ends, pauses or re-queues the run. RunContext lists what the engine
    offers and what it keeps (budget, rate, time window, monthly limits, pause and stop, the
    safety limits on errors, recording, extensions, live events).
    """
    from app.modules.m05_campaigns.models import EndReason, RunStatus
    from app.workers.connector import connector
    from app.workers.connector.errors import ConnectorError

    if reason := lab_refusal_reason(run.db, run.run.organization_id, run.target):
        run._end(
            RunStatus.STOPPED,
            EndReason.LOCAL_LAB_ONLY,
            reason,
        )
        return

    while (attempt := run.next_attempt()) is not None:
        try:
            reply = connector.send(
                run.db,
                run.target,
                attempt.input,
                **run.send_options(attempt),
            )
        except ConnectorError as error:
            run.failed(attempt, error)
        else:
            run.replied(attempt, reply)
