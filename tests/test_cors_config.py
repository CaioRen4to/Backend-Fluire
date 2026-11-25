import unittest

from app import CORS_ORIGINS, app


class CorsConfigTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_origem_permitida_recebe_cabecalho_cors(self):
        origem = CORS_ORIGINS[0]
        response = self.client.get("/health", headers={"Origin": origem})

        self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), origem)

    def test_origem_nao_listada_nao_recebe_cabecalho_cors(self):
        response = self.client.get("/health", headers={"Origin": "https://site-estranho.example"})

        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))


if __name__ == "__main__":
    unittest.main()
