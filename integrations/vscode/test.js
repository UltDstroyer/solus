const assert = require('node:assert/strict');
const {topic} = require('./extension');
const editor = {
  document: {languageId:'rust', uri:{scheme:'file'}, lineAt:()=>({text:'struct Node {}'})},
  selection:{active:{line:1}}
};
assert.equal(topic(undefined, []), 'idle');
assert.equal(topic(editor, []), 'trees');
const error = {range:{contains:()=>true}, code:{value:'E0382'}};
assert.equal(topic(editor, [error]), 'E0382');
assert.equal(topic(editor, [{...error,code:'E0502'}]), 'E0502');
assert.equal(topic(editor, [{...error,code:'private'}]), 'trees');
assert.equal(topic(editor, [{...error,range:{contains:()=>false}}]), 'trees');
editor.document.lineAt = ()=>({text:'let v = &value;'});
assert.equal(topic(editor, []), 'borrowing');
editor.document.languageId = 'plaintext';
assert.equal(topic(editor, [error]), 'idle');
