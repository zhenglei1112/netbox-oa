const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {runInNewContext} = require('node:vm');
const {test} = require('node:test');
const source = readFileSync('netbox_oa/static/netbox_oa/maintenance-review-maintenance.js', 'utf8');

function setup({ok = true, embedded = false, crossOrigin = false} = {}) {
  const handlers = {}, modalEvents = {};
  const calls = [];
  const confirm = {disabled: false, addEventListener: (_, fn) => { handlers.confirm = fn; }, focus() {}};
  const cancel = {disabled: false, focus() {}};
  const message = {};
  const modal = {
    querySelector: selector => selector === '[data-material-remove-confirm]' ? confirm : cancel,
    addEventListener: (name, fn) => { modalEvents[name] = fn; },
  };
  const form = {
    dataset: {materialName: '服务报告 第 1 份'}, action: '/materials/1/remove/',
    closest: () => null,
  };
  const location = {
    href: `https://oa.test/review/?${embedded ? 'embed=1&' : ''}material=report&document=1`,
    origin: 'https://oa.test',
    replace: url => calls.push({url}),
  };
  const notify = (message, level) => calls.push({message, level});
  const window = {Modal: class {
    constructor(element) { assert.equal(element, modal); }
    show() { calls.push({shown: message.textContent}); modalEvents['shown.bs.modal'](); }
  }, oaNotify: notify, addEventListener() {}};
  window.parent = embedded ? {
    location: {origin: location.origin},
    oaNotify: notify,
    document: {querySelector: () => ({}), dispatchEvent: event => calls.push({event: event.type})},
    CustomEvent: class {constructor(type) { this.type = type; }},
  } : window;
  if (crossOrigin) Object.defineProperty(window.parent, 'location', {
    get() { throw new Error('SecurityError'); },
  });
  runInNewContext(source, {
    window, location, URL,
    document: {
      addEventListener: (name, fn) => { handlers[name] = fn; },
      getElementById: id => id === 'oa-material-remove-modal' ? modal : message,
      querySelectorAll: () => [],
    },
    FormData: class {constructor(value) { this.form = value; }},
    fetch: async (url, options) => {
      calls.push({url, options});
      return {ok, json: async () => ok ? {removed: 1, message: '材料已删除。'} : {error: '当前节点不能删除材料。'}};
    },
  });
  return {calls, confirm, cancel, confirmDeletion: handlers.confirm,
    open: () => handlers.submit({target: {closest: () => form}, preventDefault() {}}),
    dismiss: modalEvents['hidden.bs.modal'],
  };
}

test('cancel deletion leaves the file and page unchanged', async () => {
  const state = setup();
  state.open();
  assert.match(state.calls[0].shown, /服务报告 第 1 份/);
  state.dismiss();
  await state.confirmDeletion();
  assert.equal(state.calls.length, 1);
  state.open();
  assert.equal(state.calls.length, 2);
});

test('confirmed deletion posts CSRF form and reloads without the removed document', async () => {
  const state = setup();
  state.open();
  await Promise.all([state.confirmDeletion(), state.confirmDeletion()]);
  assert.equal(state.calls.length, 3);
  assert.equal(state.calls[1].options.method, 'POST');
  assert.equal(state.calls[1].options.credentials, 'same-origin');
  assert.ok(state.calls[1].options.body.form);
  assert.equal(state.calls[2].url, 'https://oa.test/review/?material=report');
});

test('embedded deletion shows a success toast in the workbench before refreshing', async () => {
  const state = setup({embedded: true});
  state.open();
  await state.confirmDeletion();
  assert.equal(state.calls[1].url, 'https://oa.test/materials/1/remove/?embed=1');
  assert.deepEqual(state.calls.slice(2), [
    {message: '材料已删除。', level: 'success'},
    {event: 'oa-upload-complete'},
    {url: 'https://oa.test/review/?embed=1&material=report'},
  ]);
});

test('an inaccessible parent falls back to the standalone success message', async () => {
  const state = setup({embedded: true, crossOrigin: true});
  state.open();
  await state.confirmDeletion();
  assert.equal(state.calls[1].url, 'https://oa.test/materials/1/remove/');
  assert.deepEqual(state.calls.slice(2), [{url: 'https://oa.test/review/?material=report'}]);
});

test('rejected deletion shows the reason and permits retry', async () => {
  const state = setup({ok: false});
  state.open();
  await state.confirmDeletion();
  assert.deepEqual(state.calls[2], {message: '当前节点不能删除材料。', level: 'danger'});
  assert.equal(state.confirm.disabled, false);
  assert.equal(state.cancel.disabled, false);
});

function menuSetup(trigger, size, viewport = {width: 280, height: 400}) {
  const handlers = {};
  const menu = {style: {}, getBoundingClientRect: () => size};
  const details = {
    open: true, matches: () => true,
    querySelector: selector => selector === 'summary'
      ? {getBoundingClientRect: () => trigger} : menu,
  };
  const document = {
    getElementById: () => null,
    documentElement: {clientWidth: viewport.width, clientHeight: viewport.height},
    querySelectorAll: () => [details],
    addEventListener: (type, callback) => { handlers[type] = callback; },
  };
  runInNewContext(source, {document, window: {addEventListener() {}}});
  handlers.toggle({target: details});
  return {handlers, details, menu};
}

test('menu near the bottom opens above its trigger within the viewport', () => {
  const {menu} = menuSetup({right: 270, top: 350, bottom: 390}, {width: 160, height: 120});
  assert.equal(menu.style.left, '110px');
  assert.equal(menu.style.top, '222px');
});

test('menu near the left edge stays visible and fits below the trigger', () => {
  const {menu} = menuSetup({right: 80, top: 10, bottom: 50}, {width: 160, height: 120});
  assert.equal(menu.style.left, '8px');
  assert.equal(menu.style.top, '58px');
});

test('scrolling the directory closes the floating menu; scrolling its content does not', () => {
  const {handlers, details} = menuSetup(
    {right: 270, top: 350, bottom: 390}, {width: 160, height: 120},
  );
  handlers.scroll({target: {closest: () => ({})}});
  assert.equal(details.open, true);
  handlers.scroll({target: {closest: () => null}});
  assert.equal(details.open, false);
});
