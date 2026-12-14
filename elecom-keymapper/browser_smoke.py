"""Edge UI verification on isolated profiles; the live driver is never called."""
import json
import os
from pathlib import Path
import re
from shutil import copy2, which
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from mapper_model import (ROOT,SETTINGS,SHORTCUT,WIRELESS,BLUETOOTH,read_json,json_bytes,
                          sha,extend_shortcuts,commit)
from mapper_web import Application,make_server

TOOLS=ROOT/'validation/python-tools'


class StoppedManufacturer:
    """Mouse Assistant replaced by a flag: shown as stopped until the page's start button."""
    def __init__(self):self.running,self.starts=False,0
    def manufacturer_running(self):return self.running
    def start_manufacturer(self):
        self.starts+=1;self.running=True
        return dict(started=True,message='Mouse Assistantを起動しました。')


def bundled_python():
    """The bundled Playwright needs greenlet's compiled module, e.g. _greenlet.cp312-win_amd64.pyd."""
    for path in (TOOLS/'greenlet').glob('_greenlet.cp3*-*.pyd'):
        match=re.match(r'_greenlet\.cp3(\d+)-',path.name)
        if match:return 3,int(match.group(1))
    return None


def ensure_bundled_python():
    required=bundled_python()
    if required is None or sys.version_info[:2]==required:return
    version='%d.%d'%required
    if os.environ.get('MAPPER_SMOKE_REEXEC') or not which('py'):
        raise SystemExit(f'browser_smoke.py は同梱のPlaywrightに合わせて Python {version} で実行してください（現在 {sys.version.split()[0]}）: py -{version} -X utf8 browser_smoke.py')
    print(f'同梱Playwrightに合わせて Python {version} で再実行します。',flush=True)
    raise SystemExit(subprocess.call(['py','-'+version,'-X','utf8',str(Path(__file__).resolve()),*sys.argv[1:]],
                                     env=dict(os.environ,MAPPER_SMOKE_REEXEC='1'),cwd=ROOT))


def seed_reference_assignments(path):
    """The assertions below expect Copy / Paste / Disable on Button6-8 of the selected
    profile. Set them in the temporary copy instead of relying on the live settings
    (a Mouse Assistant update resets those)."""
    data=read_json(path)
    profile=next(p for p in data['profile']['item'] if p['id']==data['profile']['select_id'])
    for rows in (profile['button']['item'],profile['mode']['sub']['button']['item']):
        for row in rows:
            number={'Button6':1027,'Button7':1028,'Button8':517}.get(row['name'])
            if number:row['function'].update(number=number,meta='',multi_key_id='',macro_key_id='',text_key_id='',launch_key_id='')
    path.write_bytes(json_bytes(data))


def main():
    ensure_bundled_python()
    sys.path.insert(0,str(TOOLS))
    from playwright.sync_api import sync_playwright,expect
    validation=ROOT/'validation'
    paths=[SETTINGS/WIRELESS,SETTINGS/BLUETOOTH,SHORTCUT]
    originals={str(p):sha(p.read_bytes()) for p in paths}
    errors=[];checks=[];metrics={};expected_read_failure=[False]
    with tempfile.TemporaryDirectory() as temporary:
        base=Path(temporary)
        for name in (WIRELESS,BLUETOOTH):
            copy2(SETTINGS/name,base/name);seed_reference_assignments(base/name)
        shortcut=base/'shortcut.json'
        shortcut.write_bytes(json_bytes(extend_shortcuts(read_json(SHORTCUT))))
        manufacturer=StoppedManufacturer()
        app=Application(base,shortcut,base,read_only=False,manufacturer=manufacturer)
        def isolated_apply(plan):
            assert all(Path(f['path']).parent==base for f in plan['files'])
            backup=commit(plan,base/'backups')
            return dict(backup=str(backup),saved=True,key_output_verified=False,message='コピーした設定を保存しました。')
        server=make_server(app);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with patch('mapper_runtime.apply',side_effect=isolated_apply),sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(viewport={'width':1900,'height':900},device_scale_factor=1)
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('console',lambda message:errors.append(message.text) if message.type=='error' and not (expected_read_failure[0] and '400 (Bad Request)' in message.text) else None)
                page.goto('http://'+server.address+'/#'+server.token)
                expect(page.locator('#current-rows tr')).to_have_count(12)
                expect(page.locator('[data-mouse-button]')).to_have_count(10)
                for tilt in ('TiltLeft','TiltRight'):
                    expect(page.locator(f'[data-mouse-button="{tilt}"]')).not_to_have_class(re.compile(r'\bprotected\b'))
                expect(page.locator('[data-key="F24"]')).to_be_disabled()
                expect(page.locator('html')).to_have_attribute('data-theme','light')
                # Mouse Assistant stopped: status, warning and the start button.
                expect(page.locator('#manufacturer-status')).to_have_text('Mouse Assistant 停止中')
                expect(page.locator('#compatibility')).to_contain_text('Mouse Assistantが起動していない')
                page.screenshot(path=str(validation/'launcher-manufacturer-stopped.png'))
                page.locator('#manufacturer-start').click()
                expect(page.locator('#manufacturer-status')).to_have_text('Mouse Assistant 動作中')
                expect(page.locator('#manufacturer-start')).to_be_hidden()
                expect(page.locator('#compatibility')).to_be_hidden()
                expect(page.locator('#notice')).to_contain_text('Mouse Assistantを起動しました')
                assert manufacturer.starts==1
                page.locator('.notice-close').click()
                checks.append('Stopped Mouse Assistant is shown with a warning; the start button starts it once')
                page.mouse.move(1,1)
                page.screenshot(path=str(validation/'launcher-wide.png'))
                metrics['wide']=page.evaluate("""() => ({
                  rootFont:getComputedStyle(document.documentElement).fontSize,
                  font:getComputedStyle(document.body).fontFamily,
                  background:getComputedStyle(document.body).backgroundColor,
                  sidebarBackground:getComputedStyle(document.querySelector('.sidebar')).backgroundColor,
                  selectedBackground:getComputedStyle(document.querySelector('.nav-item.active')).backgroundColor,
                  selectedGradient:getComputedStyle(document.querySelector('.nav-item.active')).backgroundImage,
                  titleFont:getComputedStyle(document.querySelector('h1')).fontSize,
                  brandFont:getComputedStyle(document.querySelector('.brand')).fontSize,
                  brandSpacing:getComputedStyle(document.querySelector('.brand')).letterSpacing,
                  navFont:getComputedStyle(document.querySelector('.nav-item.active')).fontSize,
                  tileFont:getComputedStyle(document.querySelector('.keyboard-keys .key-tile')).fontSize,
                  keyboardKey:document.querySelector('.keyboard-keys .key-tile').getBoundingClientRect().toJSON(),
                  sidebar:document.querySelector('.sidebar').getBoundingClientRect().toJSON(),
                  palette:document.querySelector('.key-panel').getBoundingClientRect().toJSON(),
                  key:document.querySelector('[data-key]').getBoundingClientRect().toJSON()
                })""")
                assert 'Yu Gothic UI' in metrics['wide']['font']
                assert float(metrics['wide']['brandFont'].removesuffix('px'))>=40
                assert float(metrics['wide']['brandSpacing'].removesuffix('px'))<0
                assert float(metrics['wide']['tileFont'].removesuffix('px'))>=13
                assert metrics['wide']['background']=='rgb(240, 240, 240)'
                assert metrics['wide']['sidebarBackground']=='rgb(250, 250, 250)'
                assert metrics['wide']['sidebar']['width']>245
                assert 72<metrics['wide']['keyboardKey']['width']<90
                checks.append('Reference colors retained; larger text, Japanese UI font and tighter brand lettering')
                page.locator('[data-mouse-button="TiltLeft"]').click()
                expect(page.locator('#selection-hint')).to_contain_text('TiltLeft を選択中')
                checks.append('Tilt left/right are shown on the mouse and editable')
                page.locator('[data-mouse-button="Button8"]').click()
                expect(page.locator('[data-key="preset:65330"]')).to_be_disabled()
                page.locator('[data-category="extended"]').click()
                expect(page.locator('#keyboard-keys [data-key]')).to_have_count(12)
                page.locator('[data-key="F24"]').click()
                expect(page.locator('#draft-count')).to_contain_text('1ボタン')
                page.locator('#preview').click()
                expect(page.locator('#preview-dialog')).to_be_visible()
                expect(page.locator('#preview-changes li')).to_have_count(2)
                expect(page.locator('#preview-changes')).to_contain_text('無効 → F24')
                page.keyboard.press('Escape')
                expect(page.locator('#preview-dialog')).not_to_be_visible()
                checks.append('F24 selection and both-connection preview; Escape closes modal')

                # Draft survives layer switches and a reload.
                page.locator('[data-layer="sub"]').click()
                expect(page.locator('#draft-count')).to_have_text('変更はありません')
                page.locator('[data-layer="main"]').click()
                expect(page.locator('#draft-count')).to_contain_text('1ボタン')
                page.reload()
                expect(page.locator('#draft-count')).to_contain_text('1ボタン')
                checks.append('Draft and session token survive reload')
                page.locator('[data-mouse-button="Button8"]').click()
                page.locator('[data-category="extended"]').click()
                page.locator('#preview').click()
                page.locator('#apply').click()
                expect(page.locator('#draft-count')).to_have_text('変更はありません')
                expect(page.locator('[data-mouse-button="Button8"]')).to_contain_text('F24')
                checks.append('Asynchronous apply writes both temporary profiles and clears the applied draft')

                # Restore the real temp backup through the browser, not a canned response.
                page.locator('[data-tab="history"]').click()
                page.locator('.restore').first.click()
                expect(page.locator('#preview-title')).to_have_text('復元内容の確認')
                page.locator('#apply').click()
                expect(page.locator('[data-mouse-button="Button8"]')).to_contain_text('無効')
                checks.append('Backup preview and restore execute against temporary files')

                # The manufacturer's toggle uses the same physical button in both layers.
                page.locator('[data-tab="assign"]').click()
                page.locator('[data-category="mouse"]').click()
                page.locator('[data-mouse-button="Button8"]').click()
                page.locator('[data-key="preset:516"]').click()
                page.locator('#preview').click()
                expect(page.locator('#preview-changes li')).to_have_count(4)
                expect(page.locator('#preview-changes')).to_contain_text('Layer 1（サブ）')
                expect(page.locator('#preview-note')).to_contain_text('両側で共有')
                page.screenshot(path=str(validation/'layer-switch-preview.png'))
                page.locator('#apply').click()
                expect(page.locator('#draft-count')).to_have_text('変更はありません')
                page.locator('[data-layer="sub"]').click()
                expect(page.locator('[data-mouse-button="Button8"]')).to_contain_text('モード切替')
                expect(page.locator('[data-key="F24"]')).to_be_disabled()
                expect(page.locator('#selection-hint')).to_contain_text('通常機能（Layer 0）')
                page.locator('[data-mouse-button="Button6"]').click()
                expect(page.locator('[data-key="preset:516"]')).to_be_disabled()
                page.locator('[data-key="F22"]').click()
                page.locator('#preview').click()
                expect(page.locator('#preview-changes li')).to_have_count(2)
                expect(page.locator('#preview-changes')).to_contain_text('Layer 1（サブ）')
                page.keyboard.press('Escape')
                page.locator('#reset-draft').click()
                page.locator('[data-layer="main"]').click()
                page.locator('[data-mouse-button="Button8"]').click()
                page.locator('[data-key="preset:517"]').click()
                page.locator('#preview').click()
                expect(page.locator('#preview-changes li')).to_have_count(4)
                page.locator('#apply').click()
                expect(page.locator('#draft-count')).to_have_text('変更はありません')
                for name in (WIRELESS,BLUETOOTH):
                    saved=read_json(base/name)['profile']['item'][0]
                    assert saved['button']['item'][7]['function']['number']==517
                    assert saved['mode']['sub']['button']['item'][7]['function']['number']==517
                checks.append('Mode switch pairs both layers, protects the return button, previews sub assignments and removes both sides')
                page.locator('[data-tab="current"]').click()
                expect(page.locator('#current-rows')).to_contain_text('コピー（左Ctrl + C）')
                expect(page.locator('#current-rows')).to_contain_text('貼り付け（左Ctrl + V）')
                page.screenshot(path=str(validation/'launcher-current.png'))

                # A Bluetooth-only external edit must invalidate the confirmation.
                page.locator('[data-tab="assign"]').click()
                page.locator('[data-key="F24"]').click()
                page.locator('#preview').click()
                data=read_json(base/BLUETOOTH)
                data['profile']['item'][0]['name']='External Bluetooth edit'
                (base/BLUETOOTH).write_bytes(json_bytes(data))
                expect(page.locator('#preview-dialog')).not_to_be_visible()
                expect(page.locator('#notice')).to_contain_text('保存設定が変わった')
                checks.append('Bluetooth-only external edits invalidate stale preview')
                page.locator('#reset-draft').click()

                # Drag-and-drop, search, readonly primary buttons, keyboard tab navigation.
                page.locator('[data-key="F23"]').drag_to(page.locator('[data-mouse-button="Button6"]'))
                expect(page.locator('[data-mouse-button="Button6"]')).to_contain_text('F23')
                page.locator('#reset-draft').click()
                page.locator('[data-mouse-button="Button1"]').click()
                expect(page.locator('[data-key="F24"]')).to_be_disabled()
                expect(page.locator('#selection-hint')).to_contain_text('表示のみ')
                page.locator('[data-mouse-button="Button8"]').click()
                page.locator('#key-search').fill('コピー')
                expect(page.locator('.key-tile')).to_have_count(1)
                page.locator('.key-tile').click()
                expect(page.locator('[data-mouse-button="Button8"]')).to_contain_text('コピー')
                page.locator('#reset-draft').click()
                page.locator('#key-search').fill('this key does not exist')
                expect(page.locator('#no-keys')).to_be_visible()
                page.locator('[data-category="mouse"]').click()
                page.locator('[data-category="mouse"]').focus()
                page.keyboard.press('ArrowRight')
                expect(page.locator('[data-category="shortcut"]')).to_be_focused()
                expect(page.locator('[data-category="shortcut"]')).to_have_attribute('aria-selected','true')
                page.locator('#zoom-in').click()
                expect(page.locator('#zoom-label')).to_have_text('110%')
                page.locator('#zoom-out').click()
                checks.append('Drag/drop, search, protected buttons, keyboard navigation and zoom')

                # Read failure must block edits, then recover without a reload.
                expected_read_failure[0]=True
                saved=(base/WIRELESS).read_bytes();(base/WIRELESS).write_bytes(b'{')
                expect(page.locator('#connection-status')).to_contain_text('接続できません')
                expect(page.locator('#preview')).to_be_disabled()
                (base/WIRELESS).write_bytes(saved)
                expect(page.locator('#connection-status')).to_have_text('このPCで動作中')
                expected_read_failure[0]=False
                checks.append('Read failure blocks edits and recovers')

                page.locator('[data-tab="test"]').click()
                page.locator('#test-start').click()
                expect(page.locator('#test-status')).to_contain_text('記録中')
                page.locator('#test-stop').click()
                expect(page.locator('#test-status')).to_have_text('確認終了')
                with page.expect_download() as pending:page.locator('#download-summary').click()
                pending.value.save_as(validation/'browser-input-summary.json')
                assert read_json(validation/'browser-input-summary.json')['error'] is None
                page.screenshot(path=str(validation/'launcher-test.png'))
                checks.append('Actual Raw Input registration/stop and downloadable summary')

                page.locator('[data-tab="assign"]').click()
                page.locator('[data-category="mouse"]').click()
                if page.locator('#notice').is_visible():page.locator('.notice-close').click()
                page.locator('#theme').click()
                expect(page.locator('html')).to_have_attribute('data-theme','dark')
                page.screenshot(path=str(validation/'launcher-dark.png'))
                page.locator('#theme').click()
                for width,height,name in [(943,900,'narrow'),(1440,900,'desktop'),(390,844,'mobile')]:
                    page.set_viewport_size({'width':width,'height':height})
                    page.mouse.move(1,1)
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),name+' page overflows'
                    overlap=page.evaluate("""() => {
                      const boxes=[...document.querySelectorAll('[data-mouse-button]')].map(e=>({id:e.dataset.mouseButton,r:e.getBoundingClientRect()}));
                      for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++) {
                        const a=boxes[i].r,b=boxes[j].r;
                        if(Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 && Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)return [boxes[i].id,boxes[j].id];
                      } return null;
                    }""")
                    assert overlap is None,(name,overlap)
                    header=page.evaluate("""() => ({header:document.querySelector('.device-header').getBoundingClientRect().toJSON(),
                        status:document.querySelector('#manufacturer').getBoundingClientRect().toJSON()})""")
                    assert header['status']['bottom']<=header['header']['bottom'] and header['status']['right']<=width,(name,header)
                    page.screenshot(path=str(validation/('launcher-'+name+'.png')),full_page=True)
                    metrics[name]=page.evaluate("""() => ({rootFont:getComputedStyle(document.documentElement).fontSize,
                        sidebar:document.querySelector('.sidebar').getBoundingClientRect().toJSON(),
                        palette:document.querySelector('.key-panel').getBoundingClientRect().toJSON()})""")
                manufacturer.running=False  # The stopped state must fit the header too.
                expect(page.locator('#manufacturer-start')).to_be_visible()
                header=page.evaluate("""() => ({header:document.querySelector('.device-header').getBoundingClientRect().toJSON(),
                    status:document.querySelector('#manufacturer').getBoundingClientRect().toJSON(),
                    button:document.querySelector('#manufacturer-start').getBoundingClientRect().toJSON()})""")
                assert header['status']['bottom']<=header['header']['bottom'] and header['button']['right']<=390,header
                page.screenshot(path=str(validation/'launcher-manufacturer-mobile.png'))
                checks.append('Light/dark themes and 1900/1440/943/390px layouts, Mouse Assistant status inside the header')
                assert not errors,errors
                browser.close()
        finally:
            if app.observer:app.observer.stop_requested.set();app.observer.join(timeout=5)
            server.shutdown();server.server_close();thread.join()
    assert originals=={str(p):sha(p.read_bytes()) for p in paths},'Live files changed'
    result=dict(passed=True,browser='Microsoft Edge (headless)',actual_key_output_verified=False,
                python=sys.version.split()[0],mouse_assistant=app.ma_version,
                mutation_scope='Temporary profile copies only; manufacturer lifecycle replaced by isolated transaction',
                checks=checks,browser_errors=errors,metrics=metrics,live_files_unchanged=originals)
    (validation/'browser-smoke.json').write_bytes(json_bytes(result))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
