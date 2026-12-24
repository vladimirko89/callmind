"""Read the classic browser scripts in the same order as index.html."""

APP_SCRIPTS = (
    'app.js', 'app-pages.js', 'app-admin.js', 'app-calls-exports.js',
    'app-microphones-reports.js', 'app-tasks.js',
)


def app_source(root):
    return '\n'.join((root / 'app' / 'static' / name).read_text(encoding='utf-8')
                     for name in APP_SCRIPTS)
