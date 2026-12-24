const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {
  ME: {role: 'admin'},
  location: {pathname: '/app/settings/conversion'},
  window: {},
  settingsPage() {}, nav() {}, renderRoute() {},
  billingLowBalanceActive: () => false,
  esc: value => String(value),
};
vm.createContext(context);
vm.runInContext(fs.readFileSync('app/static/settings-pages.js', 'utf8'), context);

const html = vm.runInContext("settingsSectionShell(SETTINGS_SECTIONS.find(x=>x.key==='conversion'))", context);
const dropdown = html.match(/<details class="settings-feature-menu" open>([\s\S]*?)<\/details>/);
assert.ok(dropdown);
for (const key of ['conversion', 'tasks', 'research', 'profiles']) {
  assert.match(dropdown[1], new RegExp(`data-settings-key="${key}"`));
}
for (const key of ['microphones', 'live']) {
  assert.doesNotMatch(html, new RegExp(`data-settings-key="${key}"`));
}
assert.match(html, /data-settings-key="limits"/);
context.ME.role = 'supervisor';
const supervisorHtml = vm.runInContext("settingsSectionShell(SETTINGS_SECTIONS.find(x=>x.key==='conversion'))", context);
assert.doesNotMatch(supervisorHtml, /data-settings-key="profiles"/);
console.log('Paused desktop features are absent from settings: passed');
