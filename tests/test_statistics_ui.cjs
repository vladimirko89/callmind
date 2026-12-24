const assert = require('node:assert/strict');
const vm = require('node:vm');
const appScripts = require('./app_scripts.cjs');

const context = {URLSearchParams, sessionStorage: {getItem: () => ''}, window: {},
  setInterval: () => 0, location: {pathname: '/app/charts', search: ''},
  history: {state: {}, replaceState: () => {}},
  document: {querySelector: () => null, querySelectorAll: () => []}};
vm.createContext(context);
appScripts.load(context);
vm.runInContext("CHARTS_QUERY = new URLSearchParams('date_from=2026-09-15&date_to=2026-09-16&tz=msk')", context);

const filters = context.chartFilters([{id: 4, name: 'Anna'}, {id: 5, name: 'Boris'}],
  {date_from: '2026-09-15', date_to: '2026-09-16'},
  new URLSearchParams('operator_ids=4&direction=outgoing'));
assert.match(filters, /class="operators-filter-panel"/);
assert.match(filters, /class="operator-checkbox-list"/);
assert.match(filters, /class="ch-operator-check" type="checkbox" value="4" checked/);
assert.match(filters, /<option value="outgoing" selected>/);

const line = context.chartLine('Звонки',
  [{date: '2026-09-15', calls: 2}, {date: '2026-09-16', calls: 4}],
  'calls', '#635bff', row => ({date_from: row.date, date_to: row.date}));
assert.match(line, /class="card chart-card chart-trend"/);
assert.match(line, /class="chart-hover-guide"/);
assert.equal((line.match(/class="chart-gridline"/g) || []).length, 5);
assert.match(line, /tz=msk/);

let tooltip;
context.showChartTooltip = (_event, date, value) => {tooltip = {date, value}};
const guide = {style: {}, setAttribute(name, value) {this[name] = value}};
const dot = {style: {}, setAttribute(name, value) {this[name] = value}};
const svg = {dataset: {points: JSON.stringify([
  {x: 40, y: 120, date: '2026-09-15', value: 2, path: '/first'},
  {x: 410, y: 40, date: '2026-09-16', value: 4, path: '/second'}])},
  viewBox: {baseVal: {width: 420}},
  getBoundingClientRect: () => ({left: 100, width: 420}),
  querySelector: selector => selector === '.chart-hover-guide' ? guide : dot};
context.chartLineHover({currentTarget: svg, clientX: 490});
assert.deepEqual(tooltip, {date: '2026-09-16', value: 4});
assert.equal(guide.x1, 410);
assert.equal(svg.dataset.activePath, '/second');
console.log('Statistics filters and line hover: passed');
