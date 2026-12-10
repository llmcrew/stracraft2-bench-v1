"""Offline catalogs for configuring a Developer repeat; never starts a match or prompts a model."""
import json
import sys

from .ledger import LIMITS
from .pi_session import available_models
from .training_opponents import catalog


if __name__ == '__main__':
    try:
        print(json.dumps({'models': available_models(), 'opponents': catalog(), 'max_iterations': LIMITS['changes']}))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
