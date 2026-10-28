// Exercise the production select enhancement in an isolated DOM fixture.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function option(value, text, removeButton = null) {
  const result = {dataset: {value}, childNodes: []};
  const textNode = {
    nodeType: 3, textContent: text,
    replaceWith(replacement) {
      result.childNodes[result.childNodes.indexOf(this)] = replacement;
    },
  };
  result.childNodes.push(textNode);
  if (removeButton) result.childNodes.push(removeButton);
  return result;
}

const remove = {nodeType: 1, tagName: 'BUTTON', textContent: '×'};
const selected = option('in_progress', '进行中', remove);
const terminated = option('terminated', '终止');
const unknown = option('unknown', '<img src=x>');
const blank = option('', '---------');
const options = [terminated, unknown, blank];
const select = {
  dataset: {revenueProjectChoice: 'status'},
  tomselect: {
    control: {querySelectorAll: () => [selected]},
    dropdown: {querySelectorAll: () => options},
  },
};
let mutationCallback;
const document = {
  body: {},
  getElementById: () => ({textContent: JSON.stringify({status: {in_progress: 'green', terminated: 'red'}})}),
  querySelectorAll: () => [select],
  createElement: () => ({
    nodeType: 1,
    set innerHTML(value) { throw new Error(`Unsafe innerHTML: ${value}`); },
  }),
};
const source = fs.readFileSync(path.join(__dirname, '../netbox_contract/static/netbox_contract/project_badges.js'), 'utf8');
vm.runInNewContext(source, {
  document, Node: {TEXT_NODE: 3},
  MutationObserver: class {
    constructor(callback) { mutationCallback = callback; }
    observe() {}
  },
});
assert.equal(selected.childNodes[0].textContent, '进行中');
assert.match(selected.childNodes[0].className, /--green$/);
assert.equal(selected.childNodes[1], remove);
assert.match(terminated.childNodes[0].className, /--red$/);
assert.match(unknown.childNodes[0].className, /--slate$/);
assert.equal(unknown.childNodes[0].textContent, '<img src=x>');
assert.equal(blank.childNodes[0].nodeType, 3);
mutationCallback();
assert.equal(selected.childNodes.length, 2); // Repeated updates do not nest badges.
const added = option('in_progress', '进行中');
options.push(added);
mutationCallback();
assert.match(added.childNodes[0].className, /--green$/);
console.log('Project badge select labels, colors, remove buttons, blank choices and dynamic updates passed.');
