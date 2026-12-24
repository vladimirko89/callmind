import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class NavigationStructureTests(unittest.TestCase):
    def setUp(self):
        self.app_js = (ROOT / 'app' / 'static' / 'app.js').read_text(encoding='utf-8')
        self.research_js = (ROOT / 'app' / 'static' / 'research.js').read_text(encoding='utf-8')
        self.css = (ROOT / 'app' / 'static' / 'app.css').read_text(encoding='utf-8')
        self.template = (ROOT / 'app' / 'templates' / 'index.html').read_text(encoding='utf-8')

    def test_primary_items_and_exact_groups_are_present(self):
        for label in ('Звонки', 'Задачи', 'Уведомления'):
            self.assertIn(f"'{label}'", self.app_js)
        for key, label in (
            ('analytics', 'Аналитика'),
            ('tools', 'Инструменты'),
            ('admin', 'Администрирование'),
        ):
            self.assertIn(f"navGroupHtml('{key}','{label}'", self.app_js)
        for label in (
            'Операторы', 'Графики', 'Конверсия', 'Отчёты',
            'Микрофоны', 'Избранное', 'Скрипты', 'Критерии качества',
            'Пользователи', 'Настройки', 'Логи',
        ):
            self.assertIn(f"'{label}'", self.app_js)

        self.assertIn("tools.unshift(['/app/microphones'", self.app_js)
        self.assertNotIn("direct.splice(1,0,['/app/microphones'", self.app_js)
        self.assertNotIn("direct.splice(1,0,['/app/missed-calls'", self.app_js)
        self.assertIn('<option value="missed">Пропущенные</option>', self.app_js)
        self.assertIn("tools:['live','microphones','favorites','scripts','criteria']", self.app_js)
        self.assertIn("'/app/live','🎧','Помощник Live'", self.app_js)

    def test_groups_remember_state_and_open_active_section(self):
        self.assertIn("NAV_GROUP_STORAGE='callmind-nav-groups-v1'", self.app_js)
        self.assertIn('localStorage.setItem(navStateKey()', self.app_js)
        self.assertIn('openActiveNavGroup()', self.app_js)
        self.assertIn("reports.insertAdjacentElement('afterend',item)", self.research_js)
        self.assertIn("location.pathname.startsWith('/app/research')", self.research_js)
        self.assertIn('<span>Исследования</span><span class="new-sticker">new</span>', self.research_js)
        self.assertIn('.new-sticker{', self.css)

    def test_group_styles_and_cache_busting_are_shipped(self):
        for selector in ('.nav-group-toggle', '.nav-group-items', '.nav-group-chevron'):
            self.assertIn(selector, self.css)
        self.assertIn('/static/app.css?v=v3.5.1', self.template)
        self.assertIn('/static/app.js?v=v3.5.1', self.template)
        self.assertIn('/static/live.js?v=v3.6.0', self.template)
        self.assertIn('/static/research.js?v=v3.4.4', self.template)


if __name__ == '__main__':
    unittest.main()
