import unittest

from app import app


class HealthRoutesTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_raiz_identifica_o_servico(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"service": "backend-fluire", "status": "ok"},
        )

    def test_health_nao_depende_do_banco(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_logs_nao_expoem_token_do_reagendamento(self):
        with self.assertLogs(app.logger, level="INFO") as logs:
            self.client.get("/reagendamentos/token-sensivel")

        self.assertIn("/reagendamentos/<string:token>", " ".join(logs.output))
        self.assertNotIn("token-sensivel", " ".join(logs.output))


if __name__ == "__main__":
    unittest.main()
