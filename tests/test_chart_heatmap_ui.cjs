const appScripts=require('./app_scripts.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {
  URLSearchParams,
  sessionStorage: {getItem: () => ''},
  window: {},
  setInterval: () => 0,
  location: {pathname: '/app/charts', search: ''},
  history: {state: {}, replaceState: () => {}},
  document: {querySelector: () => null, querySelectorAll: () => []},
};
vm.createContext(context);
appScripts.load(context);
vm.runInContext("CHARTS_QUERY = new URLSearchParams('date_from=2026-12-01&date_to=2026-12-07&tz=msk')", context);

const html = context.chartHeatmap([
  {weekday: 1, hour: 9, count: 2},
  {weekday: 1, hour: 10, count: 5},
  {weekday: 7, hour: 23, count: 1},
]);

assert.equal((html.match(/<small>\d{2}<\/small>/g) || []).length, 24);
assert.equal((html.match(/class="heat-cell"/g) || []).length, 7 * 24);
assert.match(html, /<small>00<\/small>/);
assert.match(html, /<small>23<\/small>/);
assert.match(html, /<a class="heat-cell" href="[^"]*tz=msk&criterion=all&weekday=1&hour=9&page=1"[^>]*><span style="--heat:0\.4" title="Пн, 09:00–09:59 — 2">2<\/span>/);
assert.match(html, /<a class="heat-cell" href="[^"]*weekday=1&hour=10&page=1"[^>]*><span style="--heat:1" title="Пн, 10:00–10:59 — 5">5<\/span>/);
assert.match(html, /weekday=7&hour=23/);
assert.doesNotMatch(html, /hour_to=/);
console.log('Heatmap shows 24 separate hours and filters each cell to one hour: passed');
