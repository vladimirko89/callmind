const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function freshLoad() {
  const nodes = new Map();
  const alerts = [], requests = [];
  let html = '', closed = false, destination = '';
  const context = {
    console, URLSearchParams, Date, Map, Set,
    sessionStorage: {getItem: () => ''}, window: {},
    location: {pathname: '/app/research', search: ''},
    document: {querySelector: s => nodes.get(s) || null, querySelectorAll: () => []},
    alert: message => alerts.push(message), confirm: () => true,
  };
  vm.createContext(context);
  // Only scripts shipped in the initial document: no lazy reports bundle.
  const index = fs.readFileSync('app/templates/index.html', 'utf8');
  for (const name of ['app.js', 'research.js']) {
    assert.ok(index.includes('/static/' + name + '?'));
    vm.runInContext(fs.readFileSync('app/static/' + name, 'utf8'), context);
  }
  vm.runInContext("ME={role:'admin',billing_balance:100};", context);
  context.cachedApi = async () => ({operators: [{id: 1, name: 'Оператор'}], topics: []});
  context.modal = value => {html = value;};
  context.closeModal = () => {closed = true;};
  context.go = path => {destination = path;};
  context.withButton = async (button, label, action) => action();
  nodes.set('#userBalance', {textContent: '', classList: {toggle() {}}});
  assert.equal(typeof context.reportsPage, 'undefined');
  await context.openResearchCreate();
  assert.match(html, /id="researchName"/);
  const localIso = d => [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
  assert.ok(html.includes('value="' + localIso(new Date()) + '"'));
  assert.ok(html.includes('value="' + localIso(new Date(Date.now()-29*86400000)) + '"'));
  assert.equal(context.historicalIsoDate(new Date(2026, 0, 2)), '2026-01-02');
  for (const [id, value] of Object.entries({researchName:'Проверка', researchQuestion:'Какие причины отказов?', researchFrom:'2026-01-01', researchTo:'2026-01-30'})) {
    nodes.set('#'+id, {value});
  }
  nodes.set('#researchPaidServiceConsent', {checked: true});
  vm.runInContext("RESEARCH_PREVIEW={sufficient:true,amount:10,balance_after:90,scope_hash:'scope',quote_hash:'quote',idempotency_key:'test'}", context);
  context.api = async (url, options) => {
    requests.push([url, options]);
    if (url === '/api/me') return {role:'admin', billing_balance:90};
    if (url === '/api/research') return {report:{id:42}};
    if (url === '/api/research/42') return {refunded_amount:10};
    throw new Error('Unexpected request: '+url);
  };
  await context.createResearch({});
  assert.equal(closed, true);
  assert.equal(destination, '/app/research/42');
  assert.match(alerts[0], /Исследование создано/);
  assert.equal(requests.filter(([url]) => url === '/api/research').length, 1);
  assert.equal(JSON.parse(requests[0][1].body).paid_service_consent, true);
  assert.equal(vm.runInContext('ME.billing_balance', context), 90);
  assert.match(nodes.get('#userBalance').textContent, /90,00/);
  await context.deleteResearch(42);
  assert.equal(destination, '/app/research');
  assert.match(alerts[1], /Исследование отменено и удалено/);
  // A balance refresh failure retains the immediate fallback amount.
  context.api = async () => {throw new Error('offline');};
  context.console = {warn() {}};
  await context.refreshHistoricalBalance(80);
  assert.equal(vm.runInContext('ME.billing_balance', context), 80);
  assert.match(nodes.get('#userBalance').textContent, /80,00/);
  const dateHelper = context.historicalIsoDate, balanceHelper = context.refreshHistoricalBalance;
  vm.runInContext(fs.readFileSync('app/static/app-reports.js', 'utf8'), context);
  assert.equal(context.historicalIsoDate, dateHelper);
  assert.equal(context.refreshHistoricalBalance, balanceHelper);
  await context.openResearchCreate();
}

(async () => {
  await freshLoad();
  await freshLoad(); // F5 discards the previous JavaScript context.
  console.log('Research fresh load/reload: modal, dates, creation, balance, refund and reports navigation passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
