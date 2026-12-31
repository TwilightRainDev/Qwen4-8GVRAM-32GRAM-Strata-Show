"""插件提示词与调用权限的离线测试，不连接真实工具。"""
import json
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'bench/strata-terminal')]
from serve import mcp, server
import plugin_gate


class TailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = server.ChatTemplate(ROOT / 'pack/tokenizer/chat_template.jinja')
        cls.proxy = runpy.run_path(str(ROOT / 'tools/chat-archive.py'))

    def setUp(self):
        self.hub = mcp.McpHub({})
        self.hub.servers = {k: SimpleNamespace(name=k, status='ready', tools=[
            {'name': 'probe', 'description': f'SCHEMA_{k}', 'inputSchema': {'type':'object'}}
        ]) for k in plugin_gate.NAMES}
        self.state = dict(all_off=False, off=[], told=[], prev_off=[])
        self.enterContext(patch.object(plugin_gate, 'load', return_value=self.state))

    def plan(self, history, active, *, opt_in=True, own=(), tail=True):
        self.state['off'] = [k for k in self.hub.servers if k not in active]
        req = {'messages': history, 'strata_plugin_tail': tail}
        messages, _, _ = server.openai_to_messages(req)
        return server.plugin_tail.plan(self.hub, self.template, req, messages, own, opt_in)

    def test_first_and_partial(self):
        h = [{'role':'user','content':'hi'}]
        self.assertEqual(self.plan(h, []), (h, [], []))
        for k in self.hub.servers:
            msgs, tools, ids = self.plan(h, [k])
            self.assertEqual([i.split(":")[0] for i in ids], [k]); self.assertEqual(len(tools), 1)
            self.assertEqual(msgs[-2]['role'], 'system')
            self.assertIn('SCHEMA_'+k, msgs[-2]['content'])
            self.assertEqual(msgs[-2]['content'].count('SCHEMA_'), 1)
        self.state['all_off'] = True
        self.assertEqual(self.plan(h, ['web']), (h, [], []))

    def test_switches_replay_and_branch(self):
        h = [{'role':'user','content':'a'}]
        first, _, snap = self.plan(h, ['web'])
        h += [{'role':'assistant','content':'a1','strata_plugins':snap}, {'role':'user','content':'b'}]
        same, _, _ = self.plan(h, ['web'])
        self.assertEqual(same[:2], first); self.assertEqual(len(same), 4)
        closed, tools, snap = self.plan(h, [])
        self.assertIn('禁用', closed[-2]['content']); self.assertFalse(tools)
        branch = h.copy()
        h += [{'role':'assistant','content':'b1','strata_plugins':snap}, {'role':'user','content':'c'}]
        again, tools, _ = self.plan(h, ['web'])
        self.assertEqual(again[:len(closed)], closed)
        self.assertIn('重新开启', again[-2]['content'])
        self.assertEqual(str(again).count('SCHEMA_web'), 1)
        self.assertEqual(self.plan(branch, ['web'])[0], same)
        self.assertIn('SCHEMA_web', str(self.plan(h[-1:], ['web'])[0]))
        self.assertNotIn('SCHEMA_web', str(self.plan(h[-1:], ['ask'])[0]))

    def test_malformed_history_never_grants_access(self):
        stamp = self.plan([], ['web'])[2]
        h = [{'role':'user','content':'a'}, {'role':'assistant','content':'a1',
             'strata_plugins':stamp+['BAD_INJECTION',{}]}, {'role':'user','content':'b'}]
        out, tools, ids = self.plan(h, ['web'], opt_in=False)
        self.assertFalse(tools or ids); self.assertNotIn('BAD_INJECTION', str(out))
        self.assertIn('禁用', out[-2]['content'])

    def test_tool_upgrade(self):
        stamp = self.plan([], ['web'])[2]
        h = [{'role':'user','content':'a'}, {'role':'assistant','content':'a1','strata_plugins':stamp},
             {'role':'user','content':'b'}]
        self.hub.servers['web'].tools[0]['description'] = 'NEW_SCHEMA'
        out, _, ids = self.plan(h, ['web'])
        self.assertIn('NEW_SCHEMA', out[-2]['content'])
        self.assertNotEqual(ids, stamp)
        self.assertNotIn('NEW_SCHEMA', str(self.plan(h, [])[0]))

    def test_client_tools_win_and_legacy_is_filtered(self):
        h = [{'role':'user','content':'a'}]
        self.assertEqual(self.plan(h, ['web'], own={'web__probe'}), (h, [], []))
        out, tools, ids = self.plan(h, ['web'], tail=False)
        self.assertEqual(out, h); self.assertEqual([t['name'] for t in tools], ['web__probe'])
        self.assertIsNone(ids)

    def test_check_immediately_before_dispatch(self):
        self.hub.call = Mock(return_value={'ok':True})
        self.state['off'] = ['web']
        r = server.plugin_tail.call(self.hub, 'web__probe', {}, None)
        self.assertFalse(r['ok']); self.hub.call.assert_not_called()
        self.assertTrue(server.plugin_tail.call(self.hub, 'ask__probe', {}, None)['ok'])
        self.hub.call.assert_called_once()

    def test_no_wait_for_unused_tools(self):
        self.hub.wait = Mock()
        h = [{'role':'user','content':'a'}]
        self.assertEqual(self.plan(h, [], opt_in=False), (h, [], []))
        self.hub.wait.assert_not_called()

    def test_switches_with_tool_results(self):
        snap = self.plan([], ['web', 'ask'])[2]
        h = [{'role':'user','content':'a'},
             {'role':'assistant','content':'','strata_plugins':snap,
              'tool_calls':[{'id':'c', 'function':{'name':'web__probe','arguments':'{}'}}]},
             {'role':'tool','tool_call_id':'c','content':'ok'},
             {'role':'assistant','content':'done'}, {'role':'user','content':'b'}]
        out, tools, _ = self.plan(h, ['ask', 'local'])
        self.assertEqual([m['role'] for m in out], ['system','user','assistant','tool','assistant','system','user'])
        self.assertEqual({t['name'] for t in tools}, {'ask__probe','local__probe'})
        self.assertEqual(str(out).count('SCHEMA_ask'), 1)
        self.assertIn('禁用', out[-2]['content'])
        self.assertIn('SCHEMA_local', out[-2]['content'])
        self.assertNotIn('SCHEMA_web', out[-2]['content'])

    def test_proxy_does_not_consume_global_reminder(self):
        self.state['off'] = ['web']
        req = dict(strata_plugin_tail=True, strata_mcp=True, messages=[{'role':'user','content':'hi'}])
        with patch.object(plugin_gate, 'save') as save, patch.object(Path, 'read_text', return_value='{}'):
            raw = self.proxy['with_injections'](json.dumps(req).encode(), '/v1/chat/completions')
            save.assert_not_called(); self.assertEqual(json.loads(raw), req)


class GateTests(unittest.TestCase):
    def test_unreadable_or_invalid_switches_deny_execution(self):
        for text in ('{', '[]', '{}', '{"off":true}', '{"off":[42]}', '{"off":[],"all_off":"false"}'):
            with patch.object(Path, 'read_text', return_value=text):
                self.assertFalse(plugin_gate.is_on('local'))
        with patch.object(Path, 'read_text', side_effect=OSError):
            self.assertFalse(plugin_gate.is_on('computer'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
