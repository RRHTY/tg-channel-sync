import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which('node'), 'Node.js required')
class ImprovementUiTests(unittest.TestCase):
    def run_node(self, script):
        setup = r'''
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
let app;
const values = new Map();
const context = {window:{TgcsApi:{}},
  localStorage:{getItem:key=>values.get(key)??null, setItem:(key,value)=>values.set(key,value)},
  Vue:{createApp(options){app=options; return {mount(){}};}}};
for(const file of ['static/ui-components.js','static/app-methods.js','static/app.js']) vm.runInNewContext(require('./tests/frontend_assets.cjs').read(file), context);
'''
        result = subprocess.run([shutil.which('node'), '-e', setup + script], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding='utf-8', timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_named_presets_keep_independent_parameters_and_restore_without_sending(self):
        self.run_node(r'''
const state = {...context.window.TgcsAppMethods, syncPresets:[], syncStarting:false, syncStatus:{is_syncing:false},
  syncForm:{mode:'clone',source_id:'one',force_send:'1',bot_token:'not-for-storage'}, showToast(){}, handleApiError(error){throw error;}};
state.saveSyncPreset('first');
state.syncForm.source_id='two'; state.saveSyncPreset('second');
assert.equal(state.syncPresets.length,2);
state.loadSyncPreset('first'); assert.equal(state.syncForm.source_id,'one'); assert.equal(state.syncForm.force_send,'0');
assert.equal(state.syncPresets[0].params.bot_token,undefined);
state.syncForm.source_id='updated'; state.saveSyncPreset('first'); assert.equal(state.syncPresets.length,2);
state.syncPresets=[]; state.loadSyncPresets(); assert.equal(state.syncPresets[0].params.source_id,'updated');
state.syncStatus.is_syncing=true; state.loadSyncPreset('second'); assert.equal(state.syncForm.source_id,'updated');
state.syncStatus.is_syncing=false; state.deleteSyncPreset('first'); assert.equal(state.syncPresets.length,1);
''')

    def test_retry_retains_selection_on_rejection_and_uses_matching_parameters(self):
        self.run_node(r'''
(async()=>{
 const panel = context.window.TgcsComponents.SyncReview;
 const params = {mode:'json',delay:8,json_path:'export.json'};
 let submitted, closed = false;
 context.window.confirm = () => true;
 const state = {...panel.data(), ...panel.methods, form:{mode:'api'}, $t:x=>x,
   $refs:{modal:{close(){closed=true;}}}, items:[{source:'1',target:'2',owner:'0'}],
   failed:[{id:7,params},{id:8,params:null}], selected:[7],
   submit:async(form,selection)=>{submitted={form,selection};return form===params?'':'mismatch';}};
 state.original = panel.computed.original.call(state);
 state.useOriginal = false;
 await state.retry();
 assert.equal(state.error,'mismatch'); assert.equal(closed,false); assert.equal(state.busy,false);
 assert.equal(state.selected[0],7);
 state.useOriginal = true;
 await state.retry();
 assert.equal(submitted.form,params); assert.equal(submitted.selection.ids[0],7); assert.equal(closed,true);
 state.selected.push(8);
 assert.equal(panel.computed.original.call(state),null);
})().catch(error=>{console.error(error);process.exitCode=1;});
''')

    def test_log_level_preserves_original_text(self):
        self.run_node(r'''
(async()=>{
 const definition=context.window.TgcsUi.LogPanel;
 const state={...definition.data(),...definition.methods,kind:'message',$t:x=>x,logs:[
  {id:1,time:'12:00',action:'SEND',detail:'Channel A'},
  {id:2,time:'12:01',action:'ERROR',detail:'Channel B'},
  {id:3,time:'12:02',action:'FALLBACK',detail:'Channel B'}]};
 assert.equal(definition.computed.filteredLogs.call(state).length,3);
 state.level='error'; assert.equal(definition.computed.filteredLogs.call(state)[0].id,2);
 state.level='warning'; assert.equal(definition.computed.filteredLogs.call(state)[0].id,3);
 assert.equal(state.body(state.logs[1]),'Channel B');
})().catch(error=>{console.error(error);process.exitCode=1;});
''')

    def test_mode_labels_accept_backend_uppercase(self):
        self.run_node(r'''
for(const name of ['StatusOverview','SyncPanel']) {
 const component=app.components[name];
 assert.ok(component.template.includes('modeLabel'));
 assert.equal(component.computed.modeLabel.call({status:{mode:'CLONE'}}),'下载重传');
}
''')

    def test_rule_edit_failure_keeps_draft_and_chain_preview_uses_saved_rules(self):
        self.run_node(r'''
(async()=>{
 const definition=app.components.GlobalFilters;
 let request;
 context.window.TgcsApi={postJson:async(url,body)=>{request={url,body};return {text:'result',matched_rule_ids:[1]};},ensureSuccess:x=>x};
 const state={...definition.data(),...definition.methods,newRule:{},rules:[],saving:false,updateRule:async()=>false};
 state.edit({id:1,rule_type:'replace',pattern:'old',replacement:'new',is_case_sensitive:0});
 state.newRule.pattern='draft'; await state.saveRule();
 assert.equal(state.editingId,1); assert.equal(state.newRule.pattern,'draft');
 state.previewText='sample'; state.previewFile='file.txt'; await state.previewChain();
 assert.equal(request.url,'/api/filter_rules/preview_chain');
 assert.equal(request.body.text,'sample'); assert.equal(request.body.pattern,undefined);
 state.updateRule=async()=>true; await state.saveRule(); assert.equal(state.editingId,null);
})().catch(error=>{console.error(error);process.exitCode=1;});
''')
