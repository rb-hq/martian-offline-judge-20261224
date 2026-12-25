import os,pathlib,json,subprocess,tempfile,unittest
from unittest.mock import patch
from checkpoint_refs import restore,remote_tip,ref_for,allowed
from strict_judge_attempt import begin,finish

class DurableLaunch(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.base=pathlib.Path(self.tmp.name)
        self.repo=self.base/'work';self.remote=self.base/'remote.git'
        subprocess.run(['git','init','--bare','-q',str(self.remote)],check=True)
        subprocess.run(['git','init','-q',str(self.repo)],check=True)
        self.cwd=os.getcwd();os.chdir(self.repo)
        subprocess.run(['git','remote','add','origin',str(self.remote)],check=True)
        self.vars=patch.dict(os.environ,{'GITHUB_RUN_ID':'123','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'a'*40})
        self.vars.start()
        self.output=self.base/'output';self.state=self.base/'state';self.data=self.base/'data.json';self.data.write_text('{"public":"synthetic"}')
        restore('raw-codex',self.output,self.state)
    def tearDown(self):
        os.chdir(self.cwd);self.vars.stop();self.tmp.cleanup()
    def test_remote_marker_blocks_blind_restart_after_runner_loss(self):
        begin('raw-codex',self.output,self.state,self.data)
        tip=remote_tip(ref_for('raw-codex'))
        self.assertEqual(tip,self.state.read_text())
        next_output=self.base/'next';next_state=self.base/'next-state'
        restore('raw-codex',next_output,next_state)
        row=json.loads((next_output/'strict-attempt-raw-codex.json').read_text())
        self.assertEqual(row['status'],'pending')
        with self.assertRaises(ValueError):begin('raw-codex',next_output,next_state,self.data)
        self.assertEqual(remote_tip(ref_for('raw-codex')),tip)
    def test_final_checkpoint_has_marker_and_receipt_after_success(self):
        begin('raw-codex',self.output,self.state,self.data)
        first=self.state.read_text()
        (self.output/'coverage.json').write_text(json.dumps({'tool':'raw-codex','expected':50,'valid':50,'deferred':[],'complete':True}))
        (self.output/'strict-receipts-raw-codex.jsonl').write_text('{"public":"synthetic-receipt"}\n')
        finish('raw-codex',self.output,self.state,self.data,'success')
        self.assertNotEqual(first,self.state.read_text())
        self.assertEqual(remote_tip(ref_for('raw-codex')),self.state.read_text())
        next_output=self.base/'next';next_state=self.base/'next-state'
        restore('raw-codex',next_output,next_state)
        self.assertEqual(json.loads((next_output/'strict-attempt-raw-codex.json').read_text())['status'],'completed')
        self.assertEqual((next_output/'strict-receipts-raw-codex.jsonl').read_text(),'{"public":"synthetic-receipt"}\n')
        with self.assertRaises(ValueError):begin('raw-codex',next_output,next_state,self.data)
    def test_failure_preserves_stopped_marker_and_partial_receipt(self):
        begin('raw-codex',self.output,self.state,self.data)
        (self.output/'strict-receipts-raw-codex.jsonl').write_text('{"public":"partial"}\n')
        finish('raw-codex',self.output,self.state,self.data,'failure')
        next_output=self.base/'next';next_state=self.base/'next-state'
        restore('raw-codex',next_output,next_state)
        self.assertEqual(json.loads((next_output/'strict-attempt-raw-codex.json').read_text())['status'],'stopped')
        with self.assertRaises(ValueError):begin('raw-codex',next_output,next_state,self.data)
    def test_changed_data_and_incomplete_success_fail_before_remote_final(self):
        begin('raw-codex',self.output,self.state,self.data)
        tip=self.state.read_text()
        with self.assertRaises(ValueError):finish('raw-codex',self.output,self.state,self.data,'success')
        self.data.write_text('changed')
        with self.assertRaises(ValueError):finish('raw-codex',self.output,self.state,self.data,'failure')
        self.assertEqual(remote_tip(ref_for('raw-codex')),tip)
    def test_historical_checkpoint_allowlist_unchanged(self):
        self.assertNotIn('strict-attempt-promplate.json',allowed('promplate'))
        self.assertNotIn('strict-receipts-bugbot.jsonl',allowed('bugbot'))
if __name__=='__main__':unittest.main()
