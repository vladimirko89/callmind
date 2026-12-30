const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const source = name => fs.readFileSync(path.join(root, 'app/static', name), 'utf8');
const initial = [...fs.readFileSync(path.join(root, 'app/templates/index.html'), 'utf8').matchAll(/<script[^>]+src="\/static\/([^?"/]+)/g)].map(x => x[1]).filter(x => x !== 'bootstrap.js');

function fresh(pathname) {
  const timers = new Map(), loaded = [], nodes = new Map();
  let serial = 0;
  const context = {
    console, URLSearchParams, Date, Map, Set, AbortController, crypto: require('node:crypto').webcrypto,
    location: {pathname, search: '', origin: 'https://example.test'},
    sessionStorage: {getItem: () => ''}, localStorage: {getItem: () => null},
    history: {replaceState() {}, pushState() {}},
    setTimeout: fn => {timers.set(++serial, fn); return serial;},
    clearTimeout: id => timers.delete(id), setInterval: () => 0, clearInterval() {},
    addEventListener() {}, queueMicrotask() {},
    MutationObserver: class {observe() {}},
    alert() {}, confirm: () => false,
    document: {
      body: {classList: {toggle() {}}},
      querySelector: s => nodes.get(s) || null, querySelectorAll: () => [], getElementById: () => null,
      addEventListener() {}, createElement: () => ({}),
      head: {append() {}, appendChild(script) {
        if (!script.src) return;
        const name = script.src.split('/').pop().split('?')[0];
        loaded.push(name); vm.runInContext(source(name), context, {filename: name}); script.onload();
      }},
    },
  };
  context.window = context;
  vm.createContext(context);
  for (const file of initial) vm.runInContext(source(file), context, {filename: file});
  vm.runInContext("ME={role:'admin',features:{research:true,knowledge:true,historical_reports:false}}", context);
  return {context, timers, loaded, nodes};
}

async function checkPolling() {
  for (let reload = 0; reload < 2; reload++) {
    const {context: c, timers, loaded, nodes} = fresh('/app/settings/historical');
    await c.ensureRouteFeatures('settings', ['settings', 'historical']);
    assert.deepEqual(loaded, ['app-reports.js']);
    const log = {innerHTML: '', isConnected: true};
    nodes.set('#historicalReportLog', log);
    let status = 'processing';
    const requests = [];
    c.api = async url => {
      requests.push(url);
      return {page: 2, total: 40, items: [{id: 1, status, progress: status === 'ready' ? 100 : 25}]};
    };
    await c.loadHistoricalReportLog(2);
    assert.match(log.innerHTML, /25%/);
    assert.equal(timers.size, 1);
    // Repeated manual refresh must replace, not duplicate the polling timer.
    await c.loadHistoricalReportLog(2);
    assert.equal(timers.size, 1);
    async function tick() {
      const [id, fn] = timers.entries().next().value;
      timers.delete(id);
      await fn();
      await Promise.resolve();
    }
    status = 'ready';
    await tick();
    assert.equal(requests.length, 3, 'F5: timer must fetch the current journal page');
    assert.ok(requests.every(url => url.includes('page=2&')));
    assert.match(log.innerHTML, /100%/);
    assert.equal(timers.size, 0, 'Completed orders stop polling');
    status = 'processing';
    await c.loadHistoricalReportLog(2);
    c.location.pathname = '/app/settings/limits';
    await tick();
    assert.equal(requests.length, 4, 'Leaving the subsection stops polling requests');
    assert.equal(timers.size, 0);
  }
}

async function checkActions() {
  for (let reload = 0; reload < 2; reload++) {
    const {context: c, loaded} = fresh('/app/reports');
    await c.ensureRouteFeatures('reports', ['reports']);
    for (const role of ['admin', 'supervisor']) {
      vm.runInContext(`ME.role='${role}';ME.features.historical_reports=false`, c);
      assert.doesNotMatch(c.historicalReportActionsHtml(), /newHistoricalReport/, 'Disabled historical reports must hide their button after F5');
      assert.match(c.historicalReportActionsHtml(), /newReport/);
      vm.runInContext('ME.features.historical_reports=true', c);
      assert.match(c.historicalReportActionsHtml(), /newHistoricalReport/);
      let html = '';
      c.modal = value => {html = value;};
      c.newHistoricalReport();
      assert.match(html, /id="hr_name"/);
    }
    vm.runInContext("ME.role='analyst'", c);
    assert.equal(c.historicalReportActionsHtml(), '');
    await c.ensureRouteFeatures('settings', ['settings', 'historical']);
    await c.ensureRouteFeatures('reports', ['reports']);
    assert.deepEqual(loaded, ['app-reports.js']);
    vm.runInContext("ME.role='admin';ME.features.historical_reports=false", c);
    assert.doesNotMatch(c.historicalReportActionsHtml(), /newHistoricalReport/);
  }
}

(async () => {
  let failures = 0;
  for (const check of [checkPolling, checkActions]) {
    try {await check(); console.log(check.name + ': passed');}
    catch (error) {failures++; console.error(check.name + ': ' + error.message);}
  }
  process.exitCode = failures ? 1 : 0;
})();
