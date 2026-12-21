"""Public hosting configuration and deployment files."""
import re
import unittest
from pathlib import Path

import config as cfg
from server import App, CALLBACK

ROOT = Path(__file__).resolve().parent.parent


class Settings(unittest.TestCase):
    def test_public_https_address(self):
        c = cfg.from_env({"APP_BASE_URL": "https://campusplus.onrender.com", "PORT": "10000"})
        self.assertEqual(c.callback, "https://campusplus.onrender.com/oauth/callback")
        self.assertEqual((c.bind, c.port, c.secure), ("0.0.0.0", 10000, True))
        self.assertEqual(c.cookie_name, "__Host-cp_session")
        self.assertNotIn("localhost", c.callback)

    def test_address_is_cleaned(self):
        for raw in ("https://CampusPlus.OnRender.com/", "https://campusplus.onrender.com:443", " https://campusplus.onrender.com "):
            self.assertEqual(cfg.from_env({"APP_BASE_URL": raw}).origin, "https://campusplus.onrender.com")
        self.assertEqual(cfg.from_env({"APP_BASE_URL": "https://x.example:8443"}).host, "x.example:8443")

    def test_unsafe_addresses_are_refused(self):
        for raw in ("http://campusplus.onrender.com", "https://a.example/path", "https://a.example?x=1",
                    "https://user:pw@a.example", "ftp://a.example", "campusplus.onrender.com", "https://", "https://a.example:99999"):
            with self.assertRaises(cfg.ConfigError, msg=raw):
                cfg.from_env({"APP_BASE_URL": raw})

    def test_local_development_still_works(self):
        c = cfg.from_env({})
        self.assertEqual((c.origin, c.bind, c.port, c.secure), ("http://localhost:8765", "127.0.0.1", 8765, False))
        self.assertEqual(c.cookie_name, "cp_session")
        self.assertEqual(cfg.from_env({}, port_override=9000).callback, "http://localhost:9000/oauth/callback")
        self.assertEqual(cfg.from_env({"APP_BASE_URL": "http://127.0.0.1:8000"}).host, "127.0.0.1:8000")

    def test_port_and_bind(self):
        self.assertEqual(cfg.from_env({"PORT": "8080"}).bind, "0.0.0.0")
        self.assertEqual(cfg.from_env({"PORT": "8080", "HOST": "127.0.0.1"}).bind, "127.0.0.1")
        for bad in ("abc", "0", "70000", "-1"):
            with self.assertRaises(cfg.ConfigError):
                cfg.from_env({"PORT": bad})

    def test_render_requires_an_address_and_never_falls_back_to_localhost(self):
        with self.assertRaises(cfg.ConfigError):
            cfg.from_env({"RENDER": "true", "PORT": "10000"})
        c = cfg.from_env({"RENDER": "true", "RENDER_EXTERNAL_URL": "https://auto.onrender.com"})
        self.assertEqual(c.origin, "https://auto.onrender.com")
        c = cfg.from_env({"RENDER": "true", "RENDER_EXTERNAL_URL": "https://auto.onrender.com", "APP_BASE_URL": "https://mine.example"})
        self.assertEqual(c.origin, "https://mine.example")        # APP_BASE_URL wins

    def test_host_check_ignores_case_and_rejects_others(self):
        c = cfg.from_env({"APP_BASE_URL": "https://a.example"})
        self.assertTrue(c.host_ok("A.Example"))
        for bad in (None, "", "b.example", "a.example:81", "a.example.evil.com", "evil.com/a.example"):
            self.assertFalse(c.host_ok(bad))

    def test_oauth_callback_comes_from_public_address(self):
        c = cfg.from_env({"APP_BASE_URL": "https://campusplus.onrender.com"})
        self.assertEqual(App(c.origin).callback, "https://campusplus.onrender.com" + CALLBACK)
        self.assertEqual(App(8765).callback, "http://localhost:8765/oauth/callback")   # original local behaviour


class DeploymentFiles(unittest.TestCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_required_files_exist(self):
        for name in ("requirements.txt", "render.yaml", ".gitignore", ".env.example", "README.md",
                     "sample.json", "CampusPlus.html", "server.py", "swiggy.py", "food.py", "START_HERE.bat"):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_render_blueprint(self):
        y = self.read("render.yaml")
        for needle in ("type: web", "runtime: python", "plan: free", "healthCheckPath: /healthz",
                       "startCommand: python -B server.py", "key: APP_BASE_URL", "sync: false"):
            self.assertIn(needle, y)
        self.assertNotRegex(y, r"key:\s*PORT")                    # Render supplies PORT itself

    def test_no_secrets_or_local_files_would_be_published(self):
        ignore = self.read(".gitignore")
        for needle in (".env", "__pycache__", "*.pem", "*.key"):
            self.assertIn(needle, ignore)
        self.assertFalse((ROOT / ".env").exists())
        pattern = re.compile(r"((access_token|refresh_token|client_secret|api[_-]?key)\s*[=:]\s*['\"][A-Za-z0-9._-]{16,}['\"]|BEGIN [A-Z ]*PRIVATE KEY)", re.I)
        for path in ROOT.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".md", ".yaml", ".txt", ".example", ".bat", ".json") and "tests" not in path.parts:
                self.assertIsNone(pattern.search(path.read_text(encoding="utf-8", errors="ignore")), str(path))

    def test_env_example_has_no_real_values(self):
        text = self.read(".env.example")
        self.assertIn("APP_BASE_URL=", text)
        self.assertNotRegex(text, r"(?i)(token|secret|password)=\S")

    def test_server_does_not_trust_forwarded_headers(self):
        code = self.read("server.py") + self.read("config.py")
        self.assertNotIn("X-Forwarded", code)
        self.assertNotIn("Forwarded", code)

    def test_frontend_has_no_hardcoded_credentials_and_uses_same_origin(self):
        html = self.read("CampusPlus.html")
        self.assertIn("fetch('/api/'+route", html)
        self.assertNotRegex(html, r"Bearer [A-Za-z0-9]{10,}")


if __name__ == "__main__":
    unittest.main()
