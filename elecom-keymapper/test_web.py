"""Exercise the actual HTTP boundary using temporary settings, never the driver."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from mapper_model import WIRELESS, BLUETOOTH, json_bytes
from mapper_web import Application, make_server, acquire_instance_lock, reuse_server
from test_mapper import original_profile, original_shortcuts, PROFILE_ID


class FakeManufacturer:
    """Stands in for mapper_runtime so no test starts the real Mouse Assistant."""
    def __init__(self, running=True):
        self.running, self.starts = running, 0

    def manufacturer_running(self):
        if self.running is None:
            raise OSError('process query refused')
        return self.running

    def start_manufacturer(self):
        self.starts += 1
        self.running = True
        return dict(started=True, message='Mouse Assistantを起動しました。')


class BrowserServerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        for name,pid in ((WIRELESS,317),(BLUETOOTH,318)):
            (self.base/name).write_bytes(json_bytes(original_profile(pid)))
        self.shortcut=self.base/'shortcut.json'
        self.shortcut.write_bytes(json_bytes(original_shortcuts()))
        with patch('mapper_web.verify_compatibility',return_value='6.1.7'):
            self.app=Application(self.base,self.shortcut,self.base,read_only=True,manufacturer=FakeManufacturer())
        self.server=make_server(self.app)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url='http://'+self.server.address
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown();self.server.server_close();self.thread.join()

    def writable(self,manufacturer,verify=lambda:'6.1.7'):
        app=Application(self.base,self.shortcut,self.base,verify=verify,manufacturer=manufacturer)
        server=make_server(app);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def close():
            server.shutdown();server.server_close();thread.join()
            if app.worker:app.worker.join()
        self.addCleanup(close)
        return app,server

    def request(self,path,data=None,token=True,origin=None):
        headers={}
        if token:headers['X-Mapper-Token']=self.server.token
        if data is not None:
            headers.update({'Content-Type':'application/json','Origin':origin or self.url})
        request=Request(self.url+path,data=json_bytes(data) if data is not None else None,headers=headers)
        with urlopen(request,timeout=3) as response:return json.load(response)

    def test_saved_assignment_state_has_all_layers(self):
        result=self.request('/api/state')
        self.assertFalse(result['onboard'])
        self.assertTrue(result['read_only'])
        self.assertEqual(len(result['profiles'][0]['layers']['main']),10)
        self.assertEqual(result['profiles'][0]['layers']['main'][0]['button_label'],'左クリック')

    def test_access_requires_token_and_same_origin(self):
        with self.assertRaises(HTTPError) as error:self.request('/api/state',token=False)
        self.assertEqual(error.exception.code,403)
        with self.assertRaises(HTTPError) as error:self.request('/api/preview',{},origin='https://example.com')
        self.assertEqual(error.exception.code,403)
        request=Request(self.url+'/',headers={'Host':'attacker.example'})
        with self.assertRaises(HTTPError) as error:urlopen(request)
        self.assertEqual(error.exception.code,403)

    def test_preview_never_writes_and_read_only_rejects_apply(self):
        before=(self.base/WIRELESS).read_bytes()
        result=self.request('/api/preview',dict(profile_id=PROFILE_ID,layer='main',assignments={'Button8':'F24'}))
        self.assertEqual(len(result['changes']),2)
        self.assertFalse(result['support_ready'])
        with self.assertRaises(HTTPError):self.request('/api/apply',{'plan_id':result['id']})
        self.assertEqual((self.base/WIRELESS).read_bytes(),before)
        self.assertFalse((self.base/'backups').exists())

    def test_fixed_scope_and_restore_path_are_enforced(self):
        for data in (dict(profile_id=PROFILE_ID,layer='main',assignments={'DPI':'F24'}),{'backup':'../../outside'}):
            with self.assertRaises(HTTPError):self.request('/api/preview',data)

    def test_bluetooth_only_edit_changes_revision(self):
        before=self.request('/api/state')['revision']
        data=original_profile(318);data['profile']['item'][0]['name']='Changed'
        (self.base/BLUETOOTH).write_bytes(json_bytes(data))
        self.assertNotEqual(before,self.request('/api/state')['revision'])

    def test_definition_collision_allows_reading_but_blocks_catalog(self):
        data=original_shortcuts();data[1]['lower_item'].append(dict(low_order=120,meta='Other'))
        self.shortcut.write_bytes(json_bytes(data))
        state=self.request('/api/state')
        self.assertFalse(state['compatible']);self.assertEqual(state['catalog'],[])
        self.assertEqual(len(state['profiles']),1)

    def test_health_and_launcher_reuse_survive_corrupted_settings(self):
        (self.base/WIRELESS).write_bytes(b'{')
        self.assertEqual(self.request('/api/health')['app'],'elecom-keymapper')
        runtime=self.base/'runtime.json'
        runtime.write_bytes(json_bytes(dict(url=self.url+'/#'+self.server.token)))
        self.assertTrue(reuse_server(runtime,False))
        with self.assertRaises(HTTPError):self.request('/api/state')

    def test_launcher_replaces_idle_outdated_server_but_keeps_busy_one(self):
        from mapper_web import BUILD
        runtime=self.base/'runtime.json'
        runtime.write_bytes(json_bytes(dict(url=self.url+'/#'+self.server.token)))
        self.assertEqual(self.request('/api/health')['build'],BUILD)
        self.assertTrue(reuse_server(runtime,False,BUILD))  # Same code: reuse.
        self.app.operation=dict(status='running')
        self.assertTrue(reuse_server(runtime,False,'newer-code'))  # Applying: never interrupt.
        self.assertFalse(self.app.closing)
        self.app.operation=None
        self.assertFalse(reuse_server(runtime,False,'newer-code'))  # Idle and outdated: stopped.
        self.assertTrue(self.app.closing)

    def test_manufacturer_status_is_reported_and_read_only_never_starts_it(self):
        self.app.manufacturer.running=False
        self.assertIs(self.request('/api/state')['manufacturer']['running'],False)
        with self.assertRaises(HTTPError):self.request('/api/manufacturer/start',{})
        self.assertEqual(self.app.manufacturer.starts,0)
        self.app.manufacturer.running=None
        self.assertIsNone(self.request('/api/state')['manufacturer']['running'])

    def test_start_runs_in_background_only_when_stopped_and_despite_version_notice(self):
        fake=FakeManufacturer(running=True)
        app,_=self.writable(fake,verify=lambda:'6.4.0')  # Settings still say 6.1.7.
        self.assertFalse(app.state()['compatible'])
        self.assertEqual(app.start_manufacturer(),dict(started=False,running=True))
        self.assertIsNone(app.worker)
        fake.running=False
        self.assertIn('operation_id',app.start_manufacturer())
        app.worker.join()
        self.assertEqual((fake.starts,app.operation['action'],app.operation['status']),(1,'start','complete'))
        self.assertTrue((self.base/'operations'/(app.operation['id']+'.json')).is_file())

    def test_start_never_interrupts_apply_or_input_test(self):
        fake=FakeManufacturer(running=False)
        app,_=self.writable(fake)
        app.operation=dict(status='running')  # An apply stops Mouse Assistant and restarts it itself.
        with self.assertRaisesRegex(ValueError,'実行中'):app.start_manufacturer()
        app.operation=None;app.observer=type('Observer',(),{'is_alive':lambda self:True})()
        with self.assertRaisesRegex(ValueError,'実行中'):app.start_manufacturer()
        self.assertEqual(fake.starts,0)

    def test_launcher_asks_running_server_to_start_manufacturer(self):
        fake=FakeManufacturer(running=False)
        app,server=self.writable(fake)
        runtime=self.base/'runtime.json'
        runtime.write_bytes(json_bytes(dict(url='http://'+server.address+'/#'+server.token)))
        self.assertTrue(reuse_server(runtime,False,start_manufacturer=True))
        app.worker.join()
        self.assertEqual(fake.starts,1)
        self.assertTrue(reuse_server(runtime,False,start_manufacturer=True))  # Already running.
        self.assertEqual(fake.starts,1)
        # A refusal (here: read-only server) still opens the existing page.
        runtime.write_bytes(json_bytes(dict(url=self.url+'/#'+self.server.token)))
        self.app.manufacturer.running=False
        self.assertTrue(reuse_server(runtime,False,start_manufacturer=True))
        self.assertEqual(self.app.manufacturer.starts,0)

    def test_instance_lock_prevents_two_writers_and_releases(self):
        path=self.base/'instance.lock'
        first=acquire_instance_lock(path)
        self.assertIsNotNone(first)
        try:self.assertIsNone(acquire_instance_lock(path))
        finally:first.close()
        last=acquire_instance_lock(path)
        self.assertIsNotNone(last);last.close()

    def test_shutdown_rejects_new_actions(self):
        self.app.closing=True
        with self.assertRaises(HTTPError):self.request('/api/test/start',{})

    def test_version_mismatch_keeps_assignments_readable_and_is_rechecked(self):
        self.app.verify=lambda:'6.4.0'  # Installed app updated; settings still say 6.1.7.
        state=self.request('/api/state')
        self.assertFalse(state['compatible']);self.assertIn('6.1.7',state['compatibility_error'])
        self.assertEqual(state['ma_version'],'6.4.0')
        self.assertEqual(len(state['profiles'][0]['layers']['main']),10)
        def changed():raise ValueError('pinned files changed')
        self.app.verify=changed
        self.assertEqual(self.request('/api/state')['compatibility_error'],'pinned files changed')
        self.app.verify=lambda:'6.1.7'
        self.assertTrue(self.request('/api/state')['compatible'])

    def test_extended_assignment_without_definitions_is_reported(self):
        from mapper_model import FUNCTIONS
        data=original_profile(317);data['profile']['item'][0]['button']['item'][7]['function']['number']=FUNCTIONS['F24']
        (self.base/WIRELESS).write_bytes(json_bytes(data))
        state=self.request('/api/state')
        self.assertTrue(state['extended_missing'])
        self.assertIn('定義を確認できません',state['profiles'][0]['layers']['main'][7]['label'])

    def test_malformed_request_returns_json_without_killing_server(self):
        with self.assertRaises(HTTPError) as error:self.request('/api/preview',dict(profile_id=PROFILE_ID,layer='main',assignments=[]))
        self.assertIn('error',json.load(error.exception))
        self.assertEqual(self.request('/api/health')['protocol'],2)


if __name__=='__main__':unittest.main()
