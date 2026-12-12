# Version-Timestamp: 2026-10-05 19:39:56 AST
"""Regression coverage for multiple computers, profiles and workspaces."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('wizard', ROOT / 'scripts/ide-setup.py')
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        self.profile_file = self.home / 'input.json'
        self.profile_file.write_text(json.dumps({'ides':['codex','claude','cursor']}))
        self.profile = w.read_profile(self.profile_file, False)
        self.machine = {'platform':'test','architecture':'test','ram_gb':16,'free_disk_gb':25,'tools':{},'recommended_local_tier':'none'}
    def tearDown(self):
        self.tmp.cleanup()
    def plan(self):
        return w.make_plan(self.profile, self.machine, 'general')
    def cli(self, *args):
        return subprocess.run([sys.executable,str(ROOT/'scripts/ide-setup.py'),'--home',str(self.home),'--profile',str(self.profile_file),*args],capture_output=True,text=True)
    def test_manual_agents_dont_shadow_claude_or_change_launcher(self):
        self.profile_file.write_text(json.dumps({'ides':['opencode','orca'],'privacy':'confidential'}))
        fallback = self.home/'.claude/CLAUDE.md'
        fallback.parent.mkdir()
        fallback.write_bytes(b'Preserve fallback')
        preview = self.cli('--plan')
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertFalse((self.home/'.ide-config').exists())
        args = ('--apply','--confirm','--expect-plan-sha256',json.loads(preview.stdout)['plan_sha256'])
        result = self.cli(*args)
        self.assertEqual(result.returncode,0,result.stderr)
        manual = self.home/'.ide-config/manual'
        self.assertIn('confidential',(manual/'opencode-AGENTS.md').read_text())
        self.assertIn('Agent Permissions: choose Manual',(manual/'orca-launch.md').read_text())
        self.assertFalse((self.home/'.config/opencode').exists())
        self.assertFalse((self.home/'.orca').exists())
        self.assertEqual(fallback.read_bytes(),b'Preserve fallback')
        self.assertEqual(w.installation_status(self.home)['destinations'],[])
        self.assertTrue(all(c['action']=='unchanged' for c in json.loads(self.cli('--plan').stdout)['changes']))

    def test_override_prevents_misleading_codex_install_and_status(self):
        self.profile_file.write_text(json.dumps({'ides':['codex']}))
        override = self.home/'.codex/AGENTS.override.md'
        override.parent.mkdir()
        override.write_text('Local only')
        self.assertIn('shadows',self.cli('--plan').stderr)
        self.assertNotEqual(self.cli('--apply','--confirm').returncode,0)
        self.assertFalse((self.home/'.ide-config').exists())
        self.assertEqual(override.read_text(),'Local only')
        override.write_text('')
        self.assertEqual(self.cli('--apply','--confirm').returncode,0)
        override.write_text('Local only')
        result = self.cli('--status')
        self.assertEqual(result.returncode,1)
        self.assertEqual(json.loads(result.stdout)['destinations'][0]['state'],'shadowed')

    def test_quality_profile_apply_disable_and_remove_preserve_user_bytes(self):
        self.profile.update(app_quality_first=True, sol_current_available=True,
                            opus_current_available=True, claude_extra_usage_off=True,
                            subscriptions={"chatgpt":True,"claude":True})
        self.profile['ides']=['codex','claude','cursor','antigravity']
        self.profile_file.write_text(json.dumps(self.profile))
        workspace=self.home/'quality-project'
        destination=self.home/'.codex/AGENTS.md'
        destination.parent.mkdir(parents=True)
        original=b"User rules\r\nKeep this exact text\r\n"
        destination.write_bytes(original)
        preview=json.loads(self.cli('--plan','--workspace',str(workspace)).stdout)
        result=self.cli('--apply','--confirm','--workspace',str(workspace),
                        '--expect-plan-sha256',preview['plan_sha256'])
        self.assertEqual(result.returncode,0,result.stderr)
        for target in (destination,self.home/'.claude/CLAUDE.md',self.home/'.gemini/GEMINI.md',
                       workspace/'.cursor/rules/ide-config-template.mdc'):
            self.assertIn(b'claude-opus-5-5',target.read_bytes())
        current=destination.read_bytes()
        self.assertIn(b'GPT-6.1 Sol Medium',current)
        self.assertIn(b'claude-opus-5-5',current)
        self.assertTrue(current.endswith(original))
        w.apply(self.profile,self.plan(),self.home,workspace)
        self.assertEqual(destination.read_bytes(),current)
        self.profile['app_quality_first']=False
        w.apply(self.profile,self.plan(),self.home,workspace)
        targets=(destination,self.home/'.claude/CLAUDE.md',self.home/'.gemini/GEMINI.md',workspace/'.cursor/rules/ide-config-template.mdc')
        for target in targets:self.assertNotIn(b'App implementation:',target.read_bytes())
        w.remove_managed_blocks(self.profile,self.home,None)
        self.assertEqual(destination.read_bytes(),original)
        for target in targets:self.assertNotIn(w.MARKER_START.encode(),target.read_bytes())
        self.assertTrue(list((self.home/'.ide-config/backups').rglob('manifest.json')))

    def test_deselected_app_still_removed(self):
        w.apply(self.profile,self.plan(),self.home,None)
        self.profile['ides']=['codex']
        w.apply(self.profile,self.plan(),self.home,None)
        w.remove_managed_blocks(self.profile,self.home,None)
        self.assertNotIn(w.MARKER_START,(self.home/'.claude/CLAUDE.md').read_text())
    def test_multiple_cursor_workspaces_tracked(self):
        for name in ['one','two']:
            w.apply(self.profile,self.plan(),self.home,self.home/name)
        w.remove_managed_blocks(self.profile,self.home,None)
        for name in ['one','two']:
            self.assertNotIn(w.MARKER_START,(self.home/name/'.cursor/rules/ide-config-template.mdc').read_text())
    def test_custom_app_paths_and_preview(self):
        destination=self.home/'custom-codex'
        result=self.cli('--plan','--codex-home',str(destination))
        self.assertEqual(result.returncode,0,result.stderr)
        preview=json.loads(result.stdout)
        self.assertIn(str(destination/'AGENTS.md'),preview['planned_files'])
        self.assertTrue(preview['changes'])
        self.assertEqual(len(preview['plan_sha256']),64)
        self.assertFalse(destination.exists())
    def test_preview_hash_blocks_changed_input(self):
        result=self.cli('--plan');self.assertEqual(result.returncode,0,result.stderr)
        preview=json.loads(result.stdout)
        self.assertIn('plan_sha256',preview)
        self.profile_file.write_text(json.dumps({'ides':['claude'],'name':'changed'}))
        result=self.cli('--apply','--confirm','--expect-plan-sha256',preview['plan_sha256'])
        self.assertNotEqual(result.returncode,0)
        self.assertFalse((self.home/'.ide-config').exists())
    def test_corrupt_registry_blocks_removal(self):
        w.apply(self.profile,self.plan(),self.home,None)
        before=(self.home/'.codex/AGENTS.md').read_bytes()
        (self.home/'.ide-config/installations.json').write_text('{bad')
        with self.assertRaises(ValueError):w.remove_managed_blocks(self.profile,self.home,None)
        self.assertEqual((self.home/'.codex/AGENTS.md').read_bytes(),before)
    def test_environment_paths_use_current_home_only(self):
        custom=self.home/'from-env'
        with patch.dict(os.environ,{'CODEX_HOME':str(custom)}),patch.object(w.Path,'home',return_value=self.home):
            targets=w.instruction_targets(self.profile,self.home,None)
            self.assertIn((custom/'AGENTS.md',False),targets)
    def test_legacy_backup_adoption(self):
        workspace=self.home/'legacy-project'
        w.apply(self.profile,self.plan(),self.home,workspace)
        (self.home/'.ide-config/installations.json').unlink(missing_ok=True)
        self.profile['ides']=['codex']
        w.remove_managed_blocks(self.profile,self.home,None)
        self.assertNotIn(w.MARKER_START,(workspace/'.cursor/rules/ide-config-template.mdc').read_text())

    def test_approval_hash_accepts_exact_plan_and_remove(self):
        preview=json.loads(self.cli('--plan').stdout)
        result=self.cli('--apply','--confirm','--expect-plan-sha256',preview['plan_sha256'])
        self.assertEqual(result.returncode,0,result.stderr)
        preview=json.loads(self.cli('--plan-remove').stdout)
        self.assertEqual(preview['operation'],'remove')
        result=self.cli('--remove-managed-block','--confirm','--expect-plan-sha256',preview['plan_sha256'])
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn(w.MARKER_START,(self.home/'.codex/AGENTS.md').read_text())
    def test_registry_write_failure_restores_instructions_and_state(self):
        w.apply(self.profile,self.plan(),self.home,None)
        registry=self.home/'.ide-config/installations.json';before=registry.read_bytes()
        instruction=self.home/'.codex/AGENTS.md';original=instruction.read_bytes()
        self.profile['name']='new name'
        real=w.atomic_write
        def fail(path,data,mode):
            if path==registry:raise OSError('synthetic registry failure')
            return real(path,data,mode)
        # Add a workspace so the registry itself changes.
        with patch.object(w,'atomic_write',side_effect=fail):
            with self.assertRaises(OSError):w.apply(self.profile,self.plan(),self.home,self.home/'project')
        self.assertEqual(registry.read_bytes(),before)
        self.assertEqual(instruction.read_bytes(),original)
    def test_explicit_cli_home_ignores_environment(self):
        with patch.dict(os.environ,{'CODEX_HOME':str(self.home/'unwanted')}):
            result=self.cli('--plan')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(str(self.home/'.codex/AGENTS.md'),json.loads(result.stdout)['planned_files'])
    def test_registry_rejects_arbitrary_filename(self):
        w.apply(self.profile,self.plan(),self.home,None)
        registry=self.home/'.ide-config/installations.json'
        value=json.loads(registry.read_text());value['destinations'][0]['path']=str(self.home/'settings.json')
        registry.write_text(json.dumps(value))
        with self.assertRaises(ValueError):w.remove_managed_blocks(self.profile,self.home,None)
    def test_cursor_can_be_reinstalled_after_removal(self):
        workspace=self.home/'project'
        w.apply(self.profile,self.plan(),self.home,workspace)
        w.remove_managed_blocks(self.profile,self.home,workspace)
        w.apply(self.profile,self.plan(),self.home,workspace)
        self.assertIn(w.MARKER_START,(workspace/'.cursor/rules/ide-config-template.mdc').read_text())

    def test_copied_registry_refuses_different_home(self):
        import shutil
        w.apply(self.profile,self.plan(),self.home,None)
        other=self.home/'other-computer';(other/'.ide-config').mkdir(parents=True)
        shutil.copyfile(self.home/'.ide-config/installations.json',other/'.ide-config/installations.json')
        with self.assertRaises(ValueError):w.remove_managed_blocks(self.profile,other,None)

    def test_custom_override_works_with_unused_default_symlink(self):
        elsewhere=self.home/'elsewhere';elsewhere.mkdir()
        try:(self.home/'.codex').symlink_to(elsewhere,target_is_directory=True)
        except OSError:self.skipTest('Symlinks unavailable')
        result=self.cli('--plan','--codex-home',str(self.home/'custom'))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(list(elsewhere.iterdir()),[])
    def test_status_ignores_unrelated_environment(self):
        with patch.dict(os.environ,{'CODEX_HOME':'relative-bad-path','HOME':str(self.home),'USERPROFILE':str(self.home)}):
            result=subprocess.run([sys.executable,str(ROOT/'scripts/ide-setup.py'),'--status'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

if __name__=='__main__':unittest.main()
