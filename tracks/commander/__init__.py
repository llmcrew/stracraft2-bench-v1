from .baseline import BASELINE_NAME, ScriptedBaselineCommander
from .controller import CommanderController
from .llm import SYSTEM_PROMPT, OpenAICompatibleCommander
from .schema import (
    ABILITY_CATALOG,
    BUILD_CATALOG,
    CATALOG_VERSION,
    CONTROLLER_VERSION,
    DATASET_ROW_SCHEMA,
    DECISION_INTERVAL_LOOPS,
    DEFAULT_DECISION_DEADLINE_SECONDS,
    MAX_CONSECUTIVE_FAILURES,
    MAX_GAME_LOOP,
    MAX_ORDERS_PER_ROUND,
    RESEARCH_CATALOG,
    STEP_LOOPS,
    TRAIN_CATALOG,
    parse_decision_payload,
    validate_dataset_row,
    validate_order,
)

__all__ = [
    'ABILITY_CATALOG',
    'BASELINE_NAME',
    'BUILD_CATALOG',
    'CATALOG_VERSION',
    'CONTROLLER_VERSION',
    'CommanderController',
    'DATASET_ROW_SCHEMA',
    'DECISION_INTERVAL_LOOPS',
    'DEFAULT_DECISION_DEADLINE_SECONDS',
    'MAX_CONSECUTIVE_FAILURES',
    'MAX_GAME_LOOP',
    'MAX_ORDERS_PER_ROUND',
    'OpenAICompatibleCommander',
    'RESEARCH_CATALOG',
    'STEP_LOOPS',
    'SYSTEM_PROMPT',
    'ScriptedBaselineCommander',
    'TRAIN_CATALOG',
    'commander_scenario',
    'parse_decision_payload',
    'run_commander_match',
    'validate_dataset_row',
    'validate_order',
]


def __getattr__(name):
    if name in ('commander_scenario', 'run_commander_match'):
        from . import runner
        return getattr(runner, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
