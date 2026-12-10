import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tracks.developer.anymodel_campaign import AnyModel, ProviderError, RetryableProviderError, read_stream
from tracks.developer.ledger import Ledger


class AnyModelStream(TestCase):
    def test_only_finished_public_text_becomes_bot_source(self):
        def chunk(delta, finish=None):
            return b'data: ' + json.dumps(dict(model='claude-sonnet-5-5', choices=[dict(delta=delta, finish_reason=finish)])).encode() + b'\n'
        model = 'cc/claude-sonnet-5-5'
        answer = chunk({'reasoning_content':'not bot code'}) + chunk({'content':'bot'}) + chunk({'content':'.py'}, 'stop')
        self.assertEqual(read_stream(answer + b'data: [DONE]', model), ('claude-sonnet-5-5', 'bot.py', {}))
        with self.assertRaises(RetryableProviderError):
            read_stream(answer, model)
        with self.assertRaises(ProviderError):
            read_stream(answer + b'data: [DONE]', 'gpt-5.6-terra')

    def test_explicit_sse_overload_retries_but_invalid_key_does_not(self):
        for code, expected in [('overloaded_error', RetryableProviderError), (401, ProviderError)]:
            with self.subTest(code=code), self.assertRaises(ProviderError) as error:
                read_stream(b'data: ' + json.dumps({'error': {'code': code}}).encode(), 'cc/claude-sonnet-5-5')
            self.assertIs(type(error.exception), expected)

    def test_interrupted_stream_retries_same_prompt_without_a_candidate_or_extra_game(self):
        with TemporaryDirectory() as t, patch('tracks.developer.anymodel_campaign.time.sleep'), \
             patch('tracks.developer.anymodel_campaign.complete') as send:
            (Path(t)/'entrant').mkdir()
            ledger = Ledger(Path(t)/'entrant', campaign=True)
            model = AnyModel(ledger, {'model':'cc/claude-sonnet-5-5','thinking':'high'}, None, api_key='test')
            send.side_effect = [RetryableProviderError('truncated stream'),
                                ('claude-sonnet-5-5', '{"code":"first complete answer"}', {})]
            self.assertEqual(model.ask('game-01', 'identical prompt', fresh=True), {'code':'first complete answer'})
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])
            replies = [e for e in ledger.state['events'] if e['event'] == 'model_response']
            self.assertEqual([(r['request'], r['stop_reason']) for r in replies], [(1,'provider_error'),(2,'completed')])
            self.assertFalse(ledger.state['matches'])
