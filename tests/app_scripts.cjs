const fs = require('node:fs');
const vm = require('node:vm');

const paths = [
  'app/static/app.js',
  'app/static/app-pages.js',
  'app/static/app-admin.js',
  'app/static/app-calls-exports.js',
  'app/static/app-microphones-reports.js',
  'app/static/app-tasks.js',
];

function source() {
  return paths.map(path => fs.readFileSync(path, 'utf8')).join('\n');
}

function load(context) {
  for (const path of paths) vm.runInContext(fs.readFileSync(path, 'utf8'), context, {filename: path});
}

module.exports = {paths, source, load};
