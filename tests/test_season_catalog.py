from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.season import ROOT, build_catalog


class SeasonCatalogTest(unittest.TestCase):
    def test_unavailable_weights_are_not_replaced_by_another_player(self):
        with TemporaryDirectory() as temp:
            catalog, runtime = build_catalog(baseline=True, checkpoints_config_path=Path(temp) / 'absent.json')
        checkpoints = [row for row in catalog['opponents'] if row['kind'] == 'checkpoint']
        self.assertEqual({row['id'] for row in checkpoints}, {'checkpoint-commander-v1', 'checkpoint-commander-v2'})
        self.assertFalse(runtime['ckpt_configs'])
        self.assertTrue(all(not row['ready'] and row['reason'] for row in checkpoints))

    def test_catalog_cannot_publish_credentials_embedded_in_endpoint(self):
        with patch.dict(os.environ, SC2_API_BASE='https://operator:private-value@localhost/v1', SC2_MODEL='candidate', SC2_API_KEY='test-key'):
            catalog, _ = build_catalog()
        self.assertFalse(catalog['participant']['ready'])
        self.assertNotIn('private-value', json.dumps(catalog))

    def test_cli_catalog_is_one_json_with_full_native_matrix(self):
        run = subprocess.run(
            [sys.executable, '-X', 'utf8', '-m', 'arena.season', 'catalog', '--baseline'],
            cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True, timeout=30,
        )
        rows = json.loads(run.stdout)['opponents']
        matrix = [(row['race'], row['difficulty']) for row in rows if row['kind'] == 'blizzard']
        self.assertCountEqual(matrix, [
            (race, difficulty)
            for race in ('Terran', 'Zerg', 'Protoss')
            for difficulty in ('VeryEasy', 'Easy', 'Medium', 'MediumHard', 'Hard', 'Harder', 'VeryHard')
        ])
        roster = json.loads((ROOT / 'configs' / 'oss-roster.json').read_text(encoding='utf-8'))
        self.assertCountEqual(
            [(row['id'], row['race']) for row in rows if row['kind'] == 'opensource'],
            [(row['id'], row['race']) for row in roster],
        )
        self.assertEqual([row['id'] for row in rows if row['kind'] == 'human'], ['human-local'])

    def test_checkpoint_preflight_checks_identity_and_keeps_endpoints_private(self):
        ids = ('checkpoint-commander-v1', 'checkpoint-commander-v2')
        first, second = [
            {
                'id': cid, 'lineage': 'own_commander_weights',
                'weights_revision': 'sha256:' + sha256(cid.encode()).hexdigest(),
                'api_base': f'https://private-checkpoint-{i}.test/v1',
                'api_key_env': 'SC2_CHECKPOINT_TEST_KEY', 'model': f'commander-v{i}-pinned',
            }
            for i, cid in enumerate(ids, 1)
        ]
        secret = 'season-test-credential'
        cases = (
            ([first, second], (True, True), None),
            ([first, second | {'weights_revision': first['weights_revision'].upper()}],
             (False, False), 'duplicate checkpoint immutable weights_revision'),
            ([first, second | {'api_base': first['api_base'].replace('.test', '.test:443') + '/'}],
             (False, False), 'duplicate checkpoint endpoint'),
            ([first, second | {'model': 'commander:latest'}], (True, False), 'model must be pinned'),
            ([first, second | {'weights_revision': 'commander-version-42'}], (True, False), 'immutable SHA-256'),
            ([first, second | {'api_key_env': 'SC2_TEST_MISSING_KEY'}], (True, False), 'missing API key'),
            ([first, second | {'api_key': secret}], (True, False), 'unknown checkpoint fields'),
            ([first, None], (False, False), 'must be an object'),
            ([first], (False, False), 'expected exactly 2'),
        )
        with (
            TemporaryDirectory() as temp,
            patch.dict(os.environ, {'SC2_CHECKPOINT_TEST_KEY': secret}, clear=True),
            patch('arena.season.check_local_sc2_readiness', return_value=(True, None)),
        ):
            path = Path(temp) / 'checkpoints.json'
            for rows, readiness, problem in cases:
                with self.subTest(readiness=readiness, problem=problem):
                    path.write_text(json.dumps({
                        'schema_version': 'season_checkpoints.v1', 'checkpoints': rows,
                    }), encoding='utf-8')
                    catalog, runtime = build_catalog(baseline=True, checkpoints_config_path=path)
                    checkpoints = [row for row in catalog['opponents'] if row['kind'] == 'checkpoint']
                    self.assertEqual(tuple(row['ready'] for row in checkpoints), readiness)
                    self.assertEqual(runtime['ckpt_configs'].keys(), {cid for cid, ready in zip(ids, readiness) if ready})
                    if problem:
                        self.assertTrue(all(problem in row['reason'] for row in checkpoints if not row['ready']))
                    payload = json.dumps(catalog)
                    self.assertNotIn('private-checkpoint-', payload)
                    self.assertNotIn(secret, payload)
