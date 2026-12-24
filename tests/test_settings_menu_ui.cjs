const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {
  ME: {role: 'admin'},
  location: {pathname: '/app/settings/live'},
  window: {},
  settingsPage() {}, nav() {}, renderRoute() {},
  billingLowBalanceActive: () => false,
  esc: value => String(value),
  api: async () => ({live_enabled: '1'}),
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('app/static/settings-pages.js', 'utf8'), context);

const html = vm.runInContext("settingsSectionShell(SETTINGS_SECTIONS.find(x=>x.key==='live'))", context);
const dropdown = html.match(/<details class="settings-feature-menu" open>([\s\S]*?)<\/details>/);
assert.ok(dropdown, 'The feature list opens for the active Live settings page');
for (const key of ['microphones', 'live', 'conversion', 'tasks', 'research', 'profiles']) {
  assert.match(dropdown[1], new RegExp(`data-settings-key="${key}"`));
  assert.equal((html.match(new RegExp(`data-settings-key="${key}"`, 'g')) || []).length, 1);
}
assert.match(dropdown[1], /<strong>Конверсия<\/strong>/);
assert.doesNotMatch(dropdown[1], /Правила Конверсии/);
assert.match(html, /data-settings-key="limits"/);

const box = {innerHTML: ''};
context.box = box;
(async () => {
  await vm.runInContext('renderLiveSettings(box)', context);
  assert.match(box.innerHTML, /id="live_enabled" checked/);
  assert.match(box.innerHTML, /Сохранённые документы и история остаются/);
  context.ME.role = 'supervisor';
  const supervisorHtml = vm.runInContext("settingsSectionShell(SETTINGS_SECTIONS.find(x=>x.key==='live'))", context);
  assert.doesNotMatch(supervisorHtml, /data-settings-key="profiles"/);
  await vm.runInContext('renderLiveSettings(box)', context);
  assert.match(box.innerHTML, /id="live_enabled" checked disabled/);
})().catch(error => { console.error(error); process.exitCode = 1; });
