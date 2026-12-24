const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {paths} = require('./app_scripts.cjs');

const requested = [];
const context = {
  URLSearchParams,
  sessionStorage: {getItem: () => ''},
  window: {},
  setInterval: () => 0,
  location: {pathname: '/app/calls', search: ''},
  history: {replaceState: () => {}},
  document: {
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({}),
    head: {appendChild(script) {
      requested.push(script.src);
      const path = 'app/static/' + script.src.split('/').pop().split('?')[0];
      vm.runInContext(fs.readFileSync(path, 'utf8'), context, {filename: path});
      script.onload();
    }},
  },
};
vm.createContext(context);
for (const path of paths.slice(0, 4)) vm.runInContext(fs.readFileSync(path, 'utf8'), context, {filename: path});

(async () => {
  await vm.runInContext("ensureRouteFeatures('calls', [])", context);
  assert.deepEqual(requested, []);
  await vm.runInContext("ensureRouteFeatures('reports', [])", context);
  await vm.runInContext("ensureRouteFeatures('reports', ['17'])", context);
  await vm.runInContext("ensureRouteFeatures('tasks', [])", context);
  await vm.runInContext("ensureRouteFeatures('calls', ['17'])", context);
  assert.equal(requested.length, 2);
  assert.match(requested[0], /app-microphones-reports\.js\?v=v3\.7\.0/);
  assert.match(requested[1], /app-tasks\.js\?v=v3\.7\.0/);
  assert.equal(typeof context.microphonesPage, 'function');
  assert.equal(typeof context.taskLoadV2, 'function');
  console.log('Feature scripts load only for their routes and only once: passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
