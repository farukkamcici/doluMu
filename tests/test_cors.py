"""Offline: the API answers our website's address and no longer the domain we gave up."""

from unittest import TestCase

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from src.api.cors import SITE_URL, allowed_origins


class CorsTests(TestCase):
    def allowed(self, origin, env=None):
        app = FastAPI()
        app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(env), allow_credentials=True)
        return TestClient(app).get("/", headers={"Origin": origin}).headers.get("access-control-allow-origin") == origin

    def test_defaults(self):
        self.assertTrue(self.allowed(SITE_URL))
        self.assertTrue(self.allowed("http://localhost:3000"))
        self.assertFalse(self.allowed("https://dolumu.app"))
        self.assertFalse(self.allowed("https://www.dolumu.app"))

    def test_environment_replaces_the_defaults(self):
        self.assertTrue(self.allowed("https://a.example", "https://a.example, https://b.example"))
        self.assertFalse(self.allowed(SITE_URL, "https://a.example"))
