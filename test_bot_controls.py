import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import bot_controls as bot

class BotControls(unittest.TestCase):
    def update(self,text,chat=123,kind='private',uid=1):
        return {'update_id':uid,'message':{'chat':{'id':chat,'type':kind},'text':text}}
    def test_private_owner_only(self):
        self.assertEqual(bot.command_for(self.update(bot.FULL),123),'full')
        self.assertIsNone(bot.command_for(self.update(bot.FULL,456),123))
        self.assertIsNone(bot.command_for(self.update(bot.FULL,kind='group'),123))
        self.assertEqual(bot.command_for(self.update('/offers@saiffastbot'),123),'offers')
    def test_baseline_skips_old_commands(self):
        with tempfile.TemporaryDirectory() as d,patch('bot_controls.api',return_value=[self.update('/full',uid=10)]),patch('bot_controls.send') as send:
            root=Path(d);self.assertIsNone(bot.poll(root));send.assert_not_called()
            self.assertEqual(json.loads((root/'bot-state.json').read_text())['next_offset'],11)
    def test_taps_become_one_scan_and_one_message(self):
        report={'catalogues':[{'catalogue':'grocery','unique_products':7000}],'delivered_offers':0,'checked_at':'2026-12-14T12:00:00+00:00'}
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'123'}),patch('bot_controls.send',return_value={'message_id':9}) as send,patch('bot_controls.edit') as edit:
            root=Path(d);(root/'bot-state.json').write_text(json.dumps({'next_offset':1}))
            with patch('bot_controls.api',return_value=[self.update(bot.OFFERS),self.update(bot.FULL,uid=2),self.update(bot.FULL,uid=3)]):
                self.assertEqual(bot.poll(root),'full')
            with patch('bot_controls.api',return_value=[]):self.assertEqual(bot.poll(root),'full')
            bot.complete(root,report,[])
            self.assertEqual(send.call_count,1);self.assertEqual(edit.call_args[0][0],9)
            self.assertIn('Full scan finished',edit.call_args[0][1]);self.assertIn('2:00 PM',edit.call_args[0][1])
            self.assertEqual(json.loads((root/'bot-state.json').read_text()),{'next_offset':4})
    def test_result_is_sent_when_the_message_cannot_be_edited(self):
        with tempfile.TemporaryDirectory() as d,patch('bot_controls.send') as send,patch('bot_controls.edit',side_effect=RuntimeError):
            root=Path(d);(root/'bot-state.json').write_text(json.dumps({'next_offset':1,'pending_scan':'offers','pending_message':4}))
            bot.complete(root,{'catalogues':[],'delivered_offers':2});send.assert_called_once()
            self.assertIn('2 new offers sent',send.call_args[0][0])
    def test_failed_reply_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'123'}),patch('bot_controls.send',side_effect=RuntimeError),patch('bot_controls.api',return_value=[self.update('/status',uid=5)]):
            root=Path(d);(root/'bot-state.json').write_text('{"next_offset":1}')
            with self.assertRaises(RuntimeError):bot.poll(root)
            self.assertEqual(json.loads((root/'bot-state.json').read_text())['next_offset'],6)
    def test_other_chat_cannot_trigger(self):
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'123'}),patch('bot_controls.send') as send,patch('bot_controls.api',return_value=[self.update(bot.FULL,456)]):
            root=Path(d);(root/'bot-state.json').write_text('{"next_offset":1}')
            self.assertIsNone(bot.poll(root));send.assert_not_called()

if __name__=='__main__':unittest.main()
