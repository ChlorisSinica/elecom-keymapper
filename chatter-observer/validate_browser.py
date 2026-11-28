"""Edge interaction checks, plus real native registration/stop. No input injection."""
import json
from pathlib import Path
import re
import sys
import tempfile
import threading

from analysis import validate_import
from server import Application, make_server

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'elecom-keymapper/validation/python-tools'))
from playwright.sync_api import sync_playwright,expect


def main():
    output=ROOT/'validation';output.mkdir(exist_ok=True)
    errors=[];checks=[]
    with tempfile.TemporaryDirectory() as temporary:
        app=Application(temporary);server=make_server(app)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1600,'height':1100},accept_downloads=True)
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
                page.goto('http://'+server.address+'/#'+server.token)
                expect(page.locator('#start')).to_be_enabled()
                page.screenshot(path=str(output/'idle.png'),full_page=True)
                page.locator('#demo').click()
                expect(page.locator('#total-candidates')).to_have_text('3候補')
                expect(page.locator('#total-repeat')).to_have_text('2回')
                page.screenshot(path=str(output/'demo-wide.png'),full_page=True)
                checks.append('Demo totals distinguish mouse bounce, long-hold release bounce and keyboard repeat')
                page.locator('#candidate-rows button').first.click()
                expect(page.locator('#window')).to_have_value('500')
                assert page.locator('#timeline').bounding_box()['y']<page.viewport_size['height']
                page.evaluate('scrollTo(0,0)')
                page.screenshot(path=str(output/'candidate-zoom.png'),full_page=True)
                page.locator('#candidate-rows select').first.select_option('intentional')
                expect(page.locator('#candidate-rows select').first).to_have_value('intentional')
                expect(page.locator('#start')).to_be_enabled()
                assert 'intentional' in app.labels.values()
                page.locator('#threshold').fill('1')
                expect(page.locator('#total-candidates')).to_have_text('1候補')
                page.locator('#threshold').fill('20')
                page.locator('#stream').select_option('raw')
                expect(page.locator('#total-candidates')).to_have_text('2候補')
                page.locator('#stream').select_option('windows')
                expect(page.locator('#control option')).to_have_count(6)
                page.locator('#control').select_option('F24')
                expect(page.locator('#total-repeat')).to_have_text('2回')
                expect(page.locator('#total-candidates')).to_have_text('0候補')
                page.locator('#control').select_option('all')
                expect(page.locator('#total-candidates')).to_have_text('3候補')
                checks.append('Candidate zoom, manual classification, thresholds, stream and key filters')
                expect(page.locator('#summary-rows')).to_contain_text('2 ホイールイベント')
                downloads={}
                for button,name in [('csv','intervals.csv'),('report','ahk-chatter-study.json'),('session-export','session.json')]:
                    with page.expect_download() as info:page.locator('#'+button).click()
                    path=Path(temporary)/name;info.value.save_as(str(path));downloads[name]=path
                saved=validate_import(json.loads(downloads['session.json'].read_text(encoding='utf-8')))
                assert 'intentional' in saved['labels'].values()
                assert 'gap_ms' in downloads['intervals.csv'].read_text(encoding='utf-8-sig')
                assert json.loads(downloads['ahk-chatter-study.json'].read_text(encoding='utf-8'))['format']=='chatter-guard-study-v1'
                page.locator('#import-file').set_input_files(str(downloads['session.json']))
                expect(page.locator('#record-status')).to_have_text('保存ログを確認中')
                page.locator('#history-open').click()
                expect(page.locator('#history-dialog')).to_be_visible()
                page.locator('#history-list button').first.click()
                expect(page.locator('#history-dialog')).not_to_be_visible()
                checks.append('CSV, AHK analysis export, complete session import and saved-session browsing')
                layouts={}
                for width in (1900,943,390):
                    page.set_viewport_size({'width':width,'height':1100})
                    page.screenshot(path=str(output/f'demo-{width}.png'),full_page=True)
                    overflow=page.evaluate('document.documentElement.scrollWidth>innerWidth')
                    assert not overflow,width
                    layouts[width]=dict(page_overflow=overflow)
                page.set_viewport_size({'width':1600,'height':1100})
                page.locator('#test-pad').focus()
                page.keyboard.press('Tab')
                expect(page.locator('#test-pad')).not_to_be_focused()
                page.locator('#delay').select_option('0')
                page.locator('#start').click()
                expect(page.locator('#record-status')).to_have_text('記録中')
                assert app.native.status['raw'] and app.native.status['mouse_hook'] and app.native.status['keyboard_hook'],app.native.status
                page.locator('#stop').click()
                expect(page.locator('#record-status')).to_have_text('記録を保存しました')
                assert (app.folder/'events.jsonl').exists()
                validate_import(json.loads((app.folder/'session.json').read_text(encoding='utf-8')))
                assert not app.native.is_alive()
                checks.append('Actual Raw Input and pass-through hook registration, capture stop and session files')
                assert not errors,errors
                browser.close()
                result=dict(passed=True,checks=checks,layouts=layouts,browser_errors=errors,native=app.native.status,
                            native_input_injected=False,physical_chatter_verified=False,validation_scope='Temporary sessions; demo data plus actual observer registration')
                (output/'browser.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print(json.dumps(result,ensure_ascii=False,indent=2))
        finally:
            app.stop()
            if app.worker:app.worker.join(8)
            server.shutdown();server.server_close()


if __name__=='__main__':main()
