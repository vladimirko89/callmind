import os,unittest
os.environ.setdefault('DATABASE_URL','sqlite://')
from fastapi.testclient import TestClient
from app.main import app
class CustomerIsolationTests(unittest.TestCase):
    def test_landing_routes_not_registered(self):
        c=TestClient(app)
        self.assertEqual(c.get('/api/website/enquiries').status_code,404)
        self.assertEqual(c.post('/api/website/enquiries',json={}).status_code,404)
        self.assertEqual(c.get('/admin').status_code,404)
        self.assertIn('id="login"',c.get('/').text)
        self.assertNotIn('Заявки с сайта',c.get('/static/app.js').text)
if __name__=='__main__':unittest.main()
