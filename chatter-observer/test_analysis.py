from copy import deepcopy
import json
import io
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from analysis import analyze, demo_session, validate_import
from server import Application, make_server


def event(number,t,action,device='one',stream='windows',kind='button',key='LButton',**extra):
    return dict(id=number,t_ms=t,action=action,device=device,device_label=device,stream=stream,
                kind=kind,control=key,injected=False,**extra)


class IntervalTests(unittest.TestCase):
    def test_repeat_is_not_an_extra_press_or_candidate(self):
        rows=[event(1,0,'down',kind='key'),event(2,500,'down',kind='key'),event(3,510,'down',kind='key'),event(4,1000,'up',kind='key')]
        report=analyze(rows)
        self.assertEqual(report['totals']['down'],1)
        self.assertEqual(report['totals']['repeat'],2)
        self.assertEqual(report['totals']['candidates'],0)
        self.assertEqual(report['rows'][0]['holds']['median'],1000)

    def test_short_release_after_long_hold_is_detected(self):
        rows=[event(1,0,'down'),event(2,2000,'up'),event(3,2007,'down'),event(4,2050,'up')]
        report=analyze(rows)
        self.assertEqual(report['totals']['candidates'],1)
        self.assertEqual(report['details'][2]['gap_ms'],7)
        self.assertEqual(report['details'][2]['dd_ms'],2007)

    def test_sources_and_devices_do_not_double_count_each_other(self):
        rows=[event(1,0,'down'),event(2,2,'down',stream='raw'),event(3,3,'down',device='two'),event(4,100,'up'),event(5,102,'up',stream='raw'),event(6,104,'up',device='two')]
        report=analyze(rows)
        self.assertEqual(report['totals']['down'],2)
        self.assertEqual(report['totals']['candidates'],0)
        self.assertEqual(analyze(rows,stream='raw')['totals']['down'],1)

    def test_mouse_duplicate_down_and_orphan_up_are_distinct(self):
        report=analyze([event(1,0,'up'),event(2,10,'down'),event(3,11,'down'),event(4,100,'up'),event(5,105,'up')])
        self.assertEqual(report['totals']['duplicate_down'],1)
        self.assertEqual(report['totals']['orphan_up'],2)
        self.assertEqual(report['totals']['candidates'],1)

    def test_injected_input_is_excluded_by_default(self):
        rows=[event(1,0,'down'),event(2,100,'up'),dict(event(3,101,'down'),injected=True)]
        self.assertEqual(analyze(rows)['totals']['candidates'],0)
        self.assertEqual(analyze(rows,include_injected=True)['totals']['candidates'],1)

    def test_manual_classification_does_not_change_measured_count(self):
        data=demo_session();report=analyze(data['events'])
        candidates=[e for e in report['details'] if e['candidate']]
        self.assertEqual(report['totals']['candidates'],3)
        updated=analyze(data['events'],labels={str(candidates[0]['id']):'intentional'})
        self.assertEqual(updated['totals']['candidates'],3)
        self.assertEqual(sum(r['intentional'] for r in updated['rows']),1)

    def test_threshold_change_recalculates_from_original_events(self):
        data=demo_session()
        self.assertEqual(analyze(data['events'],1)['totals']['candidates'],1)
        self.assertEqual(analyze(data['events'],20)['totals']['candidates'],3)
        self.assertEqual(analyze(data['events'],120)['totals']['candidates'],4)

    def test_interval_boundary_does_not_invent_prior_down(self):
        report=analyze([event(1,0,'down'),event(2,100,'up'),event(3,105,'down')],start_ms=50)
        self.assertEqual(report['totals']['orphan_up'],1)
        self.assertEqual(report['totals']['candidates'],0)

    def test_import_rejects_invalid_times_ids_and_flags(self):
        original=demo_session();self.assertIs(validate_import(original),original)
        for key,value in [('t_ms',float('nan')),('id',2),('injected','false')]:
            data=deepcopy(original);data['events'][0][key]=value
            with self.assertRaises(ValueError):validate_import(data)
        data=deepcopy(original);data['metadata']['duration_ms']=float('inf')
        with self.assertRaises(ValueError):validate_import(data)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Application(Path(self.temp.name));self.server=make_server(self.app)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.base='http://'+self.server.address

    def request(self,path,data=None,token=True,origin=True):
        headers={'X-Chatter-Token':self.server.token} if token else {}
        if origin:headers['Origin']=self.base
        if data is not None:headers['Content-Type']='application/json'
        with urlopen(Request(self.base+path,headers=headers,data=json.dumps(data).encode() if data is not None else None),timeout=3) as response:return json.load(response)

    def test_api_and_mutations_need_token_and_origin(self):
        with self.assertRaises(HTTPError) as error:self.request('/api/state',token=False)
        self.assertEqual(error.exception.code,403)
        with self.assertRaises(HTTPError) as error:self.request('/api/demo',{},origin=False)
        self.assertEqual(error.exception.code,403)
        self.assertEqual(self.request('/api/health')['app'],'chatter-observer')

    def test_demo_export_import_and_annotations_persist(self):
        self.request('/api/demo',{})
        report=self.request('/api/analysis')
        self.assertEqual(report['totals']['candidates'],3)
        data=self.request('/api/export?format=session')
        self.request('/api/import',data)
        number=report['candidates'][0]['id'];self.request('/api/label',dict(id=number,value='suspected'))
        ident=self.app.folder.name;self.request('/api/demo',{});self.request('/api/load',dict(id=ident))
        self.assertEqual(self.app.labels[str(number)],'suspected')

    def test_invalid_import_leaves_open_session_intact(self):
        self.request('/api/demo',{});before=self.app.snapshot()
        invalid=demo_session();invalid['metadata']['duration_ms']='bad'
        with self.assertRaises(HTTPError):self.request('/api/import',invalid)
        self.assertEqual(self.app.snapshot(),before)

    def test_delta_poll_and_path_scope(self):
        self.app.review(demo_session(),'demo')
        state=self.request('/api/state')
        empty=self.request(f"/api/state?since={state['last_id']}&session={state['session_id']}")
        self.assertEqual(empty['events'],[])
        with self.assertRaises(HTTPError):self.request('/api/load',dict(id='../outside'))

    def test_writer_arming_cutoff_and_jsonl_roundtrip(self):
        self.app.arm_ns=1_000_000_000
        stream=io.StringIO()
        for number,(moment,action) in enumerate([(-1,'down'),(0,'down'),(100,'up'),(107,'down'),(140,'up'),(201,'down')],1):
            row=event(number,moment,action)
            row.pop('id');row.pop('t_ms')
            row['t_ns']=self.app.arm_ns+moment*1_000_000
            self.app.append_event(row,stream,self.app.arm_ns+200_000_000)
        data=self.app.snapshot()
        self.assertEqual([e['id'] for e in data['events']],[1,2,3,4])
        self.assertEqual([e['t_ms'] for e in data['events']],[0,100,107,140])
        self.assertEqual([json.loads(line) for line in stream.getvalue().splitlines()],data['events'])
        validate_import(data)
        self.assertEqual(analyze(data['events'])['totals']['candidates'],1)


if __name__=='__main__':unittest.main()
