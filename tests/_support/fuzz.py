"""How many random examples a property test tries.

The suite tries a few, the same ones each time, so a change never fails for a reason that is
not its own. `AGAC_FUZZ=100` tries a hundred times as many, chosen anew at each call.
"""

import os

from hypothesis import HealthCheck, Phase, settings

FACTOR = int(os.environ.get("AGAC_FUZZ", "1"))


def examples(few: int, *, shrink: bool = True) -> settings:
    """Settings for *few* examples in the suite. Without *shrink*, a failure is shown as it
    was found: for an example that takes seconds."""
    phases = [Phase.explicit, Phase.generate, *([Phase.shrink] if shrink else [])]
    return settings(
        max_examples=few * FACTOR,
        derandomize=FACTOR == 1,
        database=None,
        deadline=None,
        phases=phases,
        suppress_health_check=list(HealthCheck),
    )
