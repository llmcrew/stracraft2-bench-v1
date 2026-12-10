import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from tracks.developer.neon_model import AGENT, MODEL, HYDROGEN, AntigravityModel, QuotaExhausted
from tracks.developer.neon_model import public_result


class NeonTurnTest(TestCase):
    def test_plausible_answer_does_not_override_wrong_model_tool_use_or_timeout(self):
        init = {'event': 'init', 'init': {'agent': AGENT, 'model': MODEL}}
        good = {'event': 'result', 'result': {'status': 'SUCCESS', 'response': '{"keep":true}'}}
        self.assertEqual(public_result([init, good], 0)['response'], '{"keep":true}')
        for events in ([dict(init, init=dict(init['init'], model='other')), good],
                       [init, {'event': 'step_update', 'step_update': {'step_type': 'run_command'}}, good],
                       [init, dict(good, result=dict(good['result'], finished_reason='print_timeout'))]):
            with self.subTest(events=events), self.assertRaises(RuntimeError):
                public_result(events, 0)

    def test_hydrogen_must_not_fall_back_to_neon(self):
        init = {'event':'init', 'init':{'agent':AGENT, 'model':HYDROGEN}}
        result = {'event':'result', 'result':{'status':'SUCCESS', 'response':'{"keep":true}'}}
        self.assertEqual(public_result([init, result], 0, HYDROGEN), result['result'])
        init['init']['model'] = MODEL
        with self.assertRaisesRegex(RuntimeError, 'requested agent and model'):
            public_result([init, result], 0, HYDROGEN)

    def test_provider_429_supersedes_generic_error_step_without_submitting_a_bot(self):
        from tracks.developer.neon_model import DENY
        with TemporaryDirectory() as root, patch('shutil.which', return_value='agy'):
            ledger = Mock(root=Path(root), state={'usage': {'requests': 0}})
            model = AntigravityModel(ledger, {'model': 'antigravity/' + MODEL, 'thinking': 'high'}, None)
            def run(args, **options):
                folder = Path(options['cwd'])
                if '--log-file' in args:
                    Path(args[args.index('--log-file')+1]).write_text(
                        'transport error (ResourceExhausted, HTTP 429): Individual quota reached. Resets in 12m35s.')
                    return CompletedProcess(args, 1, '', '')
                data = {'/model': {'id': MODEL, 'effort': 'high'},
                        '/hooks': {'hooks': [{'name': 'sc2-no-tools', 'enabled': True,
                                   'source': str(folder/'.agents/hooks.json'), 'actions': [
                                       dict(event='PreToolUse', matcher='*', type='command', command=DENY)]}]},
                        '/usage': {'groups': [{'name': 'Gemini Models', 'buckets': [
                                   {'remaining_fraction': 1}]}]}}[args[-1]]
                return CompletedProcess(args, 0, json.dumps({'command': {'data': data}}), '')
            with patch('subprocess.run', run), self.assertRaises(QuotaExhausted) as caught:
                model.ask('game-09', 'prompt', fresh=True)
            self.assertIsNotNone(caught.exception.reset)
            self.assertEqual(ledger.event.call_args.kwargs['stop_reason'], 'quota_exhausted')
