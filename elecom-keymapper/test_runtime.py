"""Lifecycle failures with subprocesses replaced; no actual app is stopped or started."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
import unittest
import mapper_runtime


class LifecycleTests(unittest.TestCase):
    def run_apply(self,plan=None,stop_code=0,commit_error=None,start_error=None,exit_code=None):
        process=MagicMock()
        process.poll.return_value=exit_code;process.returncode=exit_code
        with patch.object(mapper_runtime,'verify_compatibility'),patch.object(mapper_runtime,'support_enabled',return_value=True),\
             patch.object(mapper_runtime,'read_json',return_value=[]),patch.object(mapper_runtime.time,'sleep'),\
             patch.object(mapper_runtime.subprocess,'run',return_value=SimpleNamespace(returncode=stop_code,stderr=b'stop error')) as stop,\
             patch.object(mapper_runtime.subprocess,'Popen',return_value=process,side_effect=start_error) as start,\
             patch.object(mapper_runtime,'commit',return_value='temporary-backup',side_effect=commit_error) as commit:
            try:return mapper_runtime.apply(plan or dict(files=[],requires_support=False))
            finally:
                self.assertEqual(stop.call_count,1)
                self.assertEqual(start.call_count,1)
                if stop_code:self.assertEqual(commit.call_count,0)

    def test_success_reports_saved_but_not_physically_verified(self):
        result=self.run_apply()
        self.assertTrue(result['saved']);self.assertFalse(result['key_output_verified'])

    def test_failed_stop_restarts_app_without_writes(self):
        with self.assertRaisesRegex(RuntimeError,'終了できません'):self.run_apply(stop_code=1)

    def test_conflicting_profile_restarts_app_and_preserves_error(self):
        with self.assertRaisesRegex(ValueError,'conflict'):self.run_apply(commit_error=ValueError('conflict'))

    def test_restart_failure_includes_backup_location(self):
        with self.assertRaisesRegex(RuntimeError,'temporary-backup'):self.run_apply(start_error=OSError('No executable'))

    def test_nonzero_manufacturer_exit_is_not_success(self):
        with self.assertRaisesRegex(RuntimeError,'起動に失敗'):self.run_apply(exit_code=1)

    def test_settings_from_another_version_are_rejected_before_stopping_the_app(self):
        from mapper_model import json_bytes
        for restoring in (False,True):
            plan=dict(files=[dict(path='unused',after=json_bytes({'version':{'ma':'6.1.7'}}))],requires_support=False,restoring=restoring)
            with patch.object(mapper_runtime,'verify_compatibility',return_value='6.4.0'),\
                 patch.object(mapper_runtime.subprocess,'run') as stop,patch.object(mapper_runtime.subprocess,'Popen') as start:
                with self.assertRaisesRegex(ValueError,'6\\.1\\.7.*6\\.4\\.0'):mapper_runtime.apply(plan)
            self.assertEqual((stop.call_count,start.call_count),(0,0))

    def test_stop_script_runs_under_default_execution_policy_and_errors_are_readable(self):
        command=mapper_runtime.stop_command()
        self.assertEqual(command[command.index('-ExecutionPolicy')+1],'Bypass')
        self.assertLess(command.index('-ExecutionPolicy'),command.index('-File'))
        message='このシステムではスクリプトの実行が無効になっているため'
        import ctypes
        if ctypes.windll.kernel32.GetOEMCP()==932:  # Japanese Windows console code page
            self.assertEqual(mapper_runtime.console_text(message.encode('cp932')),message)
        self.assertEqual(mapper_runtime.console_text(message.encode('utf-8')),message)

    def test_restore_plan_with_extended_keys_needs_definitions(self):
        with patch.object(mapper_runtime,'verify_compatibility',return_value='6.4.0'),\
             patch.object(mapper_runtime,'read_json',return_value=[]),patch.object(mapper_runtime,'support_enabled',return_value=False),\
             patch.object(mapper_runtime.subprocess,'run') as stop:
            with self.assertRaisesRegex(ValueError,'利用準備'):mapper_runtime.apply(dict(files=[],restoring=True,requires_support=True))
        self.assertEqual(stop.call_count,0)


class ManufacturerStartTests(unittest.TestCase):
    def test_only_the_installed_executable_in_this_session_counts(self):
        target=str(mapper_runtime.INSTALL/'MouseAssistant.exe')
        processes=[(10,1,target),(11,2,target),(12,1,r'C:\Other\MouseAssistant.exe'),
                   (13,1,None),(14,1,target.upper()),(15,None,None)]
        # 13: path hidden by Windows, counted so that a second copy is never started.
        self.assertEqual(mapper_runtime.manufacturer_pids(processes,session=1),[10,13,14])

    def test_live_process_query_finds_this_interpreter(self):
        path=mapper_runtime.image_path(os.getpid())
        self.assertTrue(path and Path(path).is_file())
        found=mapper_runtime.processes_named(Path(path).name.upper())
        self.assertIn((os.getpid(),mapper_runtime.session_of(os.getpid()),path),found)

    def start(self,pids,exit_code=None,start_error=None):
        process=MagicMock();process.poll.return_value=exit_code;process.returncode=exit_code
        with patch.object(mapper_runtime,'manufacturer_pids',side_effect=pids),patch.object(mapper_runtime.time,'sleep'),\
             patch.object(mapper_runtime.subprocess,'Popen',return_value=process,side_effect=start_error) as popen:
            try:return mapper_runtime.start_manufacturer()
            finally:self.popen=popen

    def test_running_app_is_not_started_again(self):
        self.assertFalse(self.start([[7]])['started'])
        self.assertEqual(self.popen.call_count,0)

    def test_start_runs_from_install_folder_and_confirms_the_process(self):
        self.assertTrue(self.start([[],[8]])['started'])
        self.assertEqual(self.popen.call_args.args[0],[str(mapper_runtime.INSTALL/'MouseAssistant.exe')])
        self.assertEqual(self.popen.call_args.kwargs['cwd'],mapper_runtime.INSTALL)

    def test_failed_starts_are_reported(self):
        with self.assertRaisesRegex(RuntimeError,'終了コード 3'):self.start([[]],exit_code=3)
        with self.assertRaisesRegex(RuntimeError,'確認できません'):self.start([[],[]])
        with self.assertRaisesRegex(RuntimeError,'起動できません'):self.start([[]],start_error=OSError('missing'))


if __name__=='__main__':unittest.main()
