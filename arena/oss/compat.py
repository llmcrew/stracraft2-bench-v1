"""Restore legacy SDK import spellings; no bot decisions live here."""
import ast


def load_single_file(path, entry):
    tree = ast.parse(path.read_bytes(), filename=str(path))
    # Skip only the upstream script's unguarded local-game entrypoint.
    tree.body = [
        node for node in tree.body
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == 'run_game')
    ]
    namespace = {'__name__': '__arena_upstream__', '__file__': str(path)}
    exec(compile(tree, str(path), 'exec'), namespace)
    return namespace[entry['class']]


def legacy_imports():
    import sc2
    from sc2 import constants
    from sc2.bot_ai import BotAI
    from sc2.data import Difficulty, Race, Result
    from sc2.ids.ability_id import AbilityId
    from sc2.ids.unit_typeid import UnitTypeId
    from sc2.ids.upgrade_id import UpgradeId
    from sc2.main import run_game

    sc2.BotAI, sc2.Difficulty, sc2.Race, sc2.Result, sc2.run_game = BotAI, Difficulty, Race, Result, run_game
    for enum in (UnitTypeId, AbilityId, UpgradeId):
        for member in enum:
            constants.__dict__.setdefault(member.name, member)
