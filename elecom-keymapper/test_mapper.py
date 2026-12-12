from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from mapper_model import (WIRELESS,BLUETOOTH,FUNCTIONS,extend_shortcuts,support_enabled,
    edit_profile,prepare,commit,restoration,json_bytes,read_json,describe_function,assignment_catalog,
    verify_compatibility,supported_versions,profile_doc,uses_extended_keys)

PROFILE_ID='12345678-abcd-abcd-abcd-123456789012'


def original_profile(pid=317,sync=True):
    rows=[]
    for i in range(1,9):
        rows.append(dict(name=f'Button{i}',function=dict(number=256+i,meta='',pointer={'switch':5,'hold':.5},
            multi_key_id='',macro_key_id='',text_key_id='',launch_key_id='')))
    for name,number in (('TiltLeft',263),('TiltRight',264)):
        rows.append(dict(name=name,function=dict(number=number,meta='',pointer={'switch':5,'hold':.5},
            multi_key_id='',macro_key_id='',text_key_id='',launch_key_id='')))
    return dict(version={'ma':'6.1.7'},mouse=dict(sync=sync,information=dict(vid=1390,pid=pid,rev=0),ma_enable=True),
                profile=dict(select_id=PROFILE_ID,item=[dict(id=PROFILE_ID,name='Profile',button={'item':rows},
                    mode={'sub':{'button':{'item':deepcopy(rows)}}},macro={'item':[]},pointer_speed=5)]),
                application=[{'name':'Preserve this'}])


def original_shortcuts():
    return [dict(high_order=4,meta='general',lower_item=[{'low_order':3,'input_key':[['Down KB_C']]}]),
            dict(high_order=255,meta='testSingleKey',lower_item=[dict(low_order=108,meta='KB_RGUI')])]


class MapperTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        for name,pid in ((WIRELESS,317),(BLUETOOTH,318)):
            (self.base/name).write_bytes(json_bytes(original_profile(pid)))
        self.shortcut=self.base/'shortcut.json'
        self.shortcut.write_bytes(json_bytes(extend_shortcuts(original_shortcuts())))

    def plan(self):
        return prepare(self.base,PROFILE_ID,'main',{'Button8':'F24'},shortcut=self.shortcut)

    def test_additive_definitions_preserve_existing_and_are_idempotent(self):
        before=original_shortcuts();saved=deepcopy(before)
        after=extend_shortcuts(before)
        self.assertEqual(before,saved)
        self.assertEqual(after[0],before[0])
        self.assertEqual(after[1]['lower_item'][0],before[1]['lower_item'][0])
        self.assertEqual(len(after[1]['lower_item']),13)
        self.assertTrue(support_enabled(after))
        self.assertFalse(support_enabled(before))
        self.assertEqual(extend_shortcuts(after),after)

    def test_definition_collision_is_not_overwritten(self):
        before=original_shortcuts()
        before[1]['lower_item'].append(dict(low_order=120,input_key=[['Down KB_A']]))
        with self.assertRaises(ValueError):extend_shortcuts(before)

    def test_regular_preset_does_not_require_extended_definition_install(self):
        self.shortcut.write_bytes(json_bytes(original_shortcuts()))
        plan=prepare(self.base,PROFILE_ID,'main',{'Button8':'preset:261'},self.shortcut)
        self.assertTrue(plan['support_ready'])
        self.assertFalse(plan['requires_support'])
        self.assertEqual(json.loads(plan['files'][0]['after'])['profile']['item'][0]['button']['item'][7]['function']['number'],261)

    def test_mode_switch_pairs_both_layers_and_connections_and_restores(self):
        originals={name:(self.base/name).read_bytes() for name in (WIRELESS,BLUETOOTH)}
        plan=prepare(self.base,PROFILE_ID,'main',{'Button8':'preset:516'},self.shortcut)
        self.assertFalse(plan['requires_support'])
        self.assertEqual(len(plan['changes']),4)
        self.assertEqual(sum(c['paired'] for c in plan['changes']),2)
        for item in plan['files']:
            profile=json.loads(item['after'])['profile']['item'][0]
            self.assertEqual(profile['button']['item'][7]['function']['number'],516)
            self.assertEqual(profile['mode']['sub']['button']['item'][7]['function']['number'],516)
            self.assertEqual((self.base/Path(item['path']).name).read_bytes(),originals[Path(item['path']).name])
        backup=commit(plan,self.base/'backups')
        commit(restoration(backup,self.base),self.base/'backups')
        self.assertTrue(all((self.base/name).read_bytes()==data for name,data in originals.items()))

    def test_replacing_mode_switch_clears_sub_but_keeps_other_buttons(self):
        commit(prepare(self.base,PROFILE_ID,'main',{'Button8':'preset:516'},self.shortcut),self.base/'backups')
        before=read_json(self.base/WIRELESS)['profile']['item'][0]
        plan=prepare(self.base,PROFILE_ID,'main',{'Button8':'F24'},self.shortcut)
        after=json.loads(plan['files'][0]['after'])['profile']['item'][0]
        self.assertEqual(after['button']['item'][7]['function']['number'],FUNCTIONS['F24'])
        self.assertEqual(after['mode']['sub']['button']['item'][7]['function']['number'],517)
        self.assertEqual(after['mode']['sub']['button']['item'][:7],before['mode']['sub']['button']['item'][:7])

    def test_sub_mode_cannot_create_or_overwrite_the_shared_switch(self):
        with self.assertRaisesRegex(ValueError,'通常機能'):
            prepare(self.base,PROFILE_ID,'sub',{'Button8':'preset:516'},self.shortcut)
        commit(prepare(self.base,PROFILE_ID,'main',{'Button8':'preset:516'},self.shortcut),self.base/'backups')
        with self.assertRaisesRegex(ValueError,'通常機能'):
            prepare(self.base,PROFILE_ID,'sub',{'Button8':'F24'},self.shortcut)

    def test_palette_excludes_empty_platform_entries(self):
        definitions=original_shortcuts()
        definitions[0]['lower_item'].append(dict(low_order=20,meta='MacOnly',os_version_range=[dict(min='null',index=0)],input_key=[[]]))
        self.assertNotIn('preset:1044',[r['id'] for r in assignment_catalog(definitions)])

    def test_zero_output_manufacturer_preset_cannot_be_assigned(self):
        definitions=original_shortcuts()
        definitions[1]['lower_item'].append(dict(low_order=50,meta='GraveAccentAndTilde',os_version_range=[dict(min='null',index=0)],input_key=[['Down GraveAccentAndTilde','Up GraveAccentAndTilde']]))
        catalog=assignment_catalog(definitions)
        self.assertFalse(next(r for r in catalog if r['number']==65330)['available'])
        with self.assertRaises(ValueError):edit_profile(original_profile(),PROFILE_ID,'main',{'Button8':'preset:65330'},catalog)

    def test_malformed_assignments_are_rejected(self):
        for data in (None,[],{'Button8':[]},{'Button8':123},{'Button8':'preset:999999'}):
            with self.assertRaises(ValueError):edit_profile(original_profile(),PROFILE_ID,'main',data)

    def test_restore_rejects_duplicate_targets_and_outside_backup_references(self):
        backup=commit(self.plan(),self.base/'backups')
        manifest=read_json(backup/'manifest.json'); original=deepcopy(manifest)
        manifest['files'].append(deepcopy(manifest['files'][0]))
        (backup/'manifest.json').write_bytes(json_bytes(manifest))
        with self.assertRaisesRegex(ValueError,'重複'):restoration(backup,self.base)
        original['files'][0]['before']='../../outside.json'
        (backup/'manifest.json').write_bytes(json_bytes(original))
        with self.assertRaisesRegex(ValueError,'フォルダー外'):restoration(backup,self.base)

    def test_recognize_preset_respects_windows_version(self):
        preset=[dict(high_order=4,lower_item=[dict(low_order=3,
            os_version_range=[dict(min='null',index=0),dict(min='10.0.22000',index=1)],
            input_key=[['Down KB_LCtrl','Down KB_C'],['Down KB_LCtrl','Down KB_Insert']])])]
        profile=original_profile()['profile']['item'][0]
        old=describe_function(dict(number=1027),profile,preset,(10,0,19045))
        new=describe_function(dict(number=1027),profile,preset,(10,0,26200))
        self.assertEqual(old['label'],'コピー（左Ctrl + C）')
        self.assertEqual(new['label'],'コピー（左Ctrl + Ins）')
        self.assertTrue(new['recognized'])

    def test_recognize_custom_combination_and_missing_definition(self):
        profile=original_profile()['profile']['item'][0]
        profile['macro']['item']=[dict(id='custom',type='Multi',key=['Down KB_RCtrl','Down KB_F24','Up KB_F24','Up KB_RCtrl'])]
        function=dict(number=514,multi_key_id='custom')
        result=describe_function(function,profile,[])
        self.assertEqual(result['label'],'右Ctrl + F24')
        function['multi_key_id']='missing'
        self.assertFalse(describe_function(function,profile,[])['recognized'])
        function=dict(number=FUNCTIONS['F24'])
        self.assertFalse(describe_function(function,profile,original_shortcuts())['recognized'])
        self.assertEqual(describe_function(function,profile,extend_shortcuts(original_shortcuts()))['label'],'F24')

    def test_key_identity_distinguishes_modifiers_and_f24(self):
        from key_observer import key_identity
        self.assertEqual(key_identity(0x11,0x1d,2),('右Ctrl',0xa3))
        self.assertEqual(key_identity(0x10,0x36,0),('右Shift',0xa1))
        self.assertEqual(key_identity(0x87,0,0),('F24',0x87))

    def test_only_selected_function_changes(self):
        before=original_profile();original=deepcopy(before)
        after,changes=edit_profile(before,PROFILE_ID,'main',{'Button8':'F24'})
        self.assertEqual(before,original)
        self.assertEqual(len(changes),1)
        self.assertEqual(after['profile']['item'][0]['button']['item'][7]['function']['number'],FUNCTIONS['F24'])
        after['profile']['item'][0]['button']['item'][7]=deepcopy(before['profile']['item'][0]['button']['item'][7])
        self.assertEqual(after,before)

    def test_tilt_can_be_assigned_on_both_layers(self):
        before=original_profile()
        after,changes=edit_profile(before,PROFILE_ID,'main',{'TiltLeft':'F23','TiltRight':'F24'})
        rows={r['name']:r['function']['number'] for r in after['profile']['item'][0]['button']['item']}
        self.assertEqual((rows['TiltLeft'],rows['TiltRight']),(FUNCTIONS['F23'],FUNCTIONS['F24']))
        self.assertEqual([c['button'] for c in changes],['TiltLeft','TiltRight'])
        after,_=edit_profile(before,PROFILE_ID,'sub',{'TiltLeft':'F22'})
        sub={r['name']:r['function']['number'] for r in after['profile']['item'][0]['mode']['sub']['button']['item']}
        self.assertEqual(sub['TiltLeft'],FUNCTIONS['F22'])

    def test_protected_buttons_and_invalid_keys_rejected(self):
        for assignment in ({'Button1':'F24'},{'DPI':'F24'},{'Button8':'F25'}):
            with self.assertRaises(ValueError):edit_profile(original_profile(),PROFILE_ID,'main',assignment)

    def test_sync_preserves_device_id_and_prepares_both_connections(self):
        plan=self.plan()
        self.assertEqual(len(plan['files']),2)
        self.assertEqual([json.loads(f['after'])['mouse']['information']['pid'] for f in plan['files']],[317,318])
        self.assertEqual(read_json(self.base/WIRELESS)['profile']['item'][0]['button']['item'][7]['function']['number'],264)

    def test_disabled_sync_does_not_touch_bluetooth(self):
        data=read_json(self.base/WIRELESS);data['mouse']['sync']=False
        (self.base/WIRELESS).write_bytes(json_bytes(data))
        self.assertEqual(len(self.plan()['files']),1)

    def test_sub_layer_does_not_change_main(self):
        before=original_profile()
        after,_=edit_profile(before,PROFILE_ID,'sub',{'Button6':'F13'})
        self.assertEqual(after['profile']['item'][0]['button'],before['profile']['item'][0]['button'])
        self.assertEqual(after['profile']['item'][0]['mode']['sub']['button']['item'][5]['function']['number'],FUNCTIONS['F13'])

    def test_missing_sync_profile_fails_without_writes(self):
        (self.base/BLUETOOTH).write_bytes(json_bytes(original_profile(318)|{'profile':{'item':[]}}))
        original=(self.base/WIRELESS).read_bytes()
        with self.assertRaises(ValueError):self.plan()
        self.assertEqual((self.base/WIRELESS).read_bytes(),original)

    def test_apply_then_restore_original_bytes(self):
        plan=self.plan()
        original=[Path(f['path']).read_bytes() for f in plan['files']]
        backup=commit(plan,self.base/'backups')
        reverse=restoration(backup,self.base)
        commit(reverse,self.base/'backups')
        self.assertEqual([Path(f['path']).read_bytes() for f in plan['files']],original)

    def test_partial_failure_rolls_back_both_files(self):
        plan=self.plan()
        original=[Path(f['path']).read_bytes() for f in plan['files']]
        with self.assertRaises(OSError):commit(plan,self.base/'backups',fault_after=1)
        self.assertEqual([Path(f['path']).read_bytes() for f in plan['files']],original)
        manifest=next((self.base/'backups').glob('*/manifest.json'))
        self.assertEqual(read_json(manifest)['status'],'rolled_back')

    def test_external_edit_aborts_apply_and_restore(self):
        plan=self.plan()
        data=read_json(self.base/BLUETOOTH);data['application'].append({'name':'New setting'})
        (self.base/BLUETOOTH).write_bytes(json_bytes(data))
        with self.assertRaises(ValueError):commit(plan,self.base/'backups')
        fresh=self.plan();backup=commit(fresh,self.base/'backups')
        data=read_json(self.base/WIRELESS);data['application'].append({'name':'Later edit'})
        (self.base/WIRELESS).write_bytes(json_bytes(data))
        with self.assertRaises(ValueError):restoration(backup,self.base)

    def test_formatting_change_is_not_a_semantic_conflict(self):
        plan=self.plan()
        path=self.base/WIRELESS
        path.write_text(json.dumps(read_json(path)),encoding='utf-8')
        commit(plan,self.base/'backups')

    def test_compatibility_matches_any_verified_version_and_reads_old_manifest(self):
        install=self.base/'install';(install/'resources').mkdir(parents=True)
        (install/'a.dll').write_bytes(b'new');(install/'resources/app.asar').write_bytes(b'asar')
        from mapper_model import sha
        manifest=self.base/'compatibility.json'
        old=dict(version='6.1.7',sha256={'a.dll':sha(b'old'),'resources/app.asar':sha(b'asar')})
        new=dict(version='6.4.0',sha256={'a.dll':sha(b'new'),'resources/app.asar':sha(b'asar')})
        manifest.write_bytes(json_bytes(dict(versions=[old,new])))
        self.assertEqual(verify_compatibility(install,manifest),'6.4.0')
        self.assertEqual(supported_versions(manifest),('6.1.7','6.4.0'))
        manifest.write_bytes(json_bytes(old))  # Pre-2026-11 single-version layout.
        with self.assertRaisesRegex(ValueError,'6.1.7.*a.dll'):verify_compatibility(install,manifest)
        self.assertEqual(supported_versions(manifest),('6.1.7',))

    def test_settings_version_must_be_verified_but_can_still_be_read(self):
        for version in supported_versions():
            data=original_profile();data['version']['ma']=version
            (self.base/WIRELESS).write_bytes(json_bytes(data))
            self.assertEqual(profile_doc(self.base/WIRELESS)['version']['ma'],version)
        data['version']['ma']='9.9.9';(self.base/WIRELESS).write_bytes(json_bytes(data))
        with self.assertRaisesRegex(ValueError,'9.9.9'):profile_doc(self.base/WIRELESS)
        with self.assertRaises(ValueError):self.plan()
        self.assertEqual(profile_doc(self.base/WIRELESS,check_version=False)['version']['ma'],'9.9.9')

    def test_malformed_os_ranges_are_skipped_like_manufacturer_loader(self):
        profile=original_profile()['profile']['item'][0]
        preset=[dict(high_order=4,lower_item=[dict(low_order=3,
            os_version_range=[dict(min='null',index=0),dict(min='not-a-version',index=1),dict(min='10.0.1',index=5)],
            input_key=[['Down KB_LCtrl','Down KB_C']])])]
        # The last satisfied range points past input_key: no keys, but no crash either.
        self.assertEqual(describe_function(dict(number=1027),profile,preset,(10,0,26200))['commands'],[])
        self.assertEqual(describe_function(dict(number=1027),profile,preset,(10,0,0))['commands'],['Down KB_LCtrl','Down KB_C'])

    def test_restoring_extended_keys_requires_definitions(self):
        plain=commit(prepare(self.base,PROFILE_ID,'main',{'Button7':'preset:261'},self.shortcut),self.base/'backups')
        commit(prepare(self.base,PROFILE_ID,'main',{'Button8':'F24'},self.shortcut),self.base/'backups')
        undo_f24=commit(prepare(self.base,PROFILE_ID,'main',{'Button8':'preset:261'},self.shortcut),self.base/'backups')
        self.assertFalse(uses_extended_keys(read_json(self.base/WIRELESS)))
        self.shortcut.write_bytes(json_bytes(original_shortcuts()))  # e.g. reset by a Mouse Assistant update
        plan=restoration(undo_f24,self.base,self.shortcut)  # Brings the F24 assignment back.
        self.assertTrue(plan['requires_support']);self.assertFalse(plan['support_ready'])
        self.shortcut.write_bytes(json_bytes(extend_shortcuts(original_shortcuts())))
        self.assertTrue(restoration(undo_f24,self.base,self.shortcut)['support_ready'])
        # Restoring something without F13-F24 never needs the definitions.
        files=read_json(plain/'manifest.json')['files']
        self.assertFalse(any(uses_extended_keys(read_json(plain/f['before'])) for f in files))

    def test_change_text_uses_catalog_labels_for_shortcut_presets(self):
        definitions=original_shortcuts()
        definitions[0]['lower_item'].append(dict(low_order=5,meta='cut',os_version_range=[dict(min='null',index=0)],input_key=[['Down KB_LCtrl','Down KB_X']]))
        _,changes=edit_profile(original_profile(),PROFILE_ID,'main',{'Button8':'preset:1029'},assignment_catalog(definitions))
        self.assertEqual((changes[0]['before'],changes[0]['after']),('右スクロール','切り取り'))

    def test_backup_tampering_and_wrong_target_are_rejected(self):
        backup=commit(self.plan(),self.base/'backups')
        original=(backup/'0.before.json').read_bytes()
        (backup/'0.before.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):restoration(backup,self.base)
        (backup/'0.before.json').write_bytes(original)
        manifest=read_json(backup/'manifest.json');manifest['files'][0]['path']=str(self.base.parent/WIRELESS)
        (backup/'manifest.json').write_bytes(json_bytes(manifest))
        with self.assertRaises(ValueError):restoration(backup,self.base)


if __name__=='__main__':unittest.main()
