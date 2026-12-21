import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class SidebarBalanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = (ROOT / 'app/templates/index.html').read_text(encoding='utf-8')
        cls.app_js = (ROOT / 'app/static/app.js').read_text(encoding='utf-8')
        cls.app_css = (ROOT / 'app/static/app.css').read_text(encoding='utf-8')

    def test_balance_is_a_separate_invoice_button(self):
        self.assertIn('id="sidebarBalance"', self.template)
        self.assertIn('class="sidebar-balance hidden"', self.template)
        self.assertIn('onclick="openLowBalanceSettings()"', self.template)
        self.assertNotIn('class="user-balance', self.template)
        self.assertIn("go('/app/settings/limits?focus=invoice')", self.app_js)

    def test_low_balance_state_is_synchronized(self):
        self.assertIn("card.classList.toggle('low-balance',showBalance&&low)", self.app_js)
        self.assertIn('Баланс близок к нулю', self.app_js)
        self.assertIn('.sidebar-balance.low-balance{animation:lowBalancePulse', self.app_css)
        self.assertIn('@media(prefers-reduced-motion:reduce)', self.app_css)

    def test_balance_card_visual_hierarchy_and_cache_busting(self):
        self.assertIn('.sidebar-balance{position:relative;display:grid;width:100%', self.app_css)
        self.assertIn('.sidebar-balance-value{color:#111827;font-size:18px', self.app_css)
        self.assertIn('.sidebar-balance:focus-visible', self.app_css)
        self.assertIn('/static/app.css?v=v3.4.2-hourly-heatmap-new', self.template)
        self.assertIn('/static/app.js?v=v3.4.2-hourly-heatmap-new', self.template)


if __name__ == '__main__':
    unittest.main()
