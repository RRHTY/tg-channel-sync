"""说明浮层的交互边界：悬停、固定、关闭、视口边缘和生命周期清理。"""
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which('node'), 'Node.js required')
class HelpHintUiTests(unittest.TestCase):
    def test_hover_pin_dismiss_and_viewport_placement(self):
        script = r'''
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const trigger = {getBoundingClientRect: () => ({left:350,top:730,bottom:754}), focus() {document.activeElement = trigger;}};
const inside = {}, outside = {};
const popup = {contains: target => target === inside, getBoundingClientRect: () => ({width:320,height:100}), querySelector:()=>null};
const events = new Map();
const document = {activeElement:outside,documentElement:{clientWidth:375},
  addEventListener: (name, fn) => events.set('doc:' + name, fn),
  removeEventListener: name => events.delete('doc:' + name)};
let pending;
const window = {innerHeight:812,addEventListener:(name, fn) => events.set('win:' + name, fn),removeEventListener:name=>events.delete('win:' + name)};
const context = {window,document,setTimeout(fn) {pending=fn;return 1;},clearTimeout() {pending=null;}};
vm.runInNewContext(fs.readFileSync('static/help-hint.js','utf8'),context);
const component = window.TgcsHelpHint;
const state = {...component.data(),$el:{contains:target=>target===trigger},$refs:{trigger,popup},$nextTick:fn=>fn()};
for (const [name, method] of Object.entries(component.methods)) state[name] = method.bind(state);
state.enter({pointerType:'mouse'}); assert.equal(state.opened,true); assert.equal(state.pinned,false);
assert.equal(state.position.left,'43px'); assert.equal(state.position.top,'630px'); assert.equal(state.placement,'above');
state.leave(); state.enter({pointerType:'mouse'}); assert.equal(pending,null);
state.toggle(); assert.equal(state.pinned,true);
state.leave(); pending(); assert.equal(state.opened,true);
state.toggle(); assert.equal(state.opened,false); assert.equal(state.pinned,false);
state.enter({pointerType:'touch'}); assert.equal(state.opened,false);
state.toggle(); assert.equal(state.opened,true);
state.outside({target:inside}); assert.equal(state.opened,true);
state.focusOut({relatedTarget:inside}); assert.equal(state.opened,true);
document.activeElement=inside; state.keydown({key:'Escape'});
assert.equal(state.opened,false); assert.equal(document.activeElement,trigger);
state.show(); state.outside({target:outside}); assert.equal(state.opened,false);
document.activeElement=outside; state.show(); state.leave(); pending(); assert.equal(state.opened,false);
trigger.getBoundingClientRect=()=>({left:4,top:10,bottom:34}); state.show();
assert.equal(state.position.left,'12px'); assert.equal(state.position.top,'34px');
let prevented=false;
popup.querySelector=()=>({focus(){document.activeElement=inside;}});
state.triggerTab({shiftKey:false,preventDefault(){prevented=true;}});
assert.equal(prevented,true); assert.equal(document.activeElement,inside);
state.popupTab({shiftKey:false}); assert.equal(state.opened,false); assert.equal(document.activeElement,trigger);
state.show(); state.triggerTab({shiftKey:false,preventDefault(){}});
prevented=false; state.popupTab({shiftKey:true,preventDefault(){prevented=true;}});
assert.equal(prevented,true); assert.equal(document.activeElement,trigger); assert.equal(state.opened,true);
component.watch.opened.call(state,true); assert.equal(events.size,4);
component.beforeUnmount.call(state); assert.equal(events.size,0); assert.equal(pending,null);
'''
        result = subprocess.run([shutil.which('node'), '-e', script], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
