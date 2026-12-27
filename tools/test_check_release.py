"""Offline acceptance tests. Invoke with python3 -I -B tools/test_check_release.py."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name)
        self.root = self.parent / "candidate"
        self.root.mkdir()
        self.write("LICENSE", "Sample")

    def write(self, name, content=""):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def check(self, expected, *args):
        result = subprocess.run(
            [sys.executable, "-I", "-B", Path(__file__).with_name("check_release.py"),
             self.root, *args],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return (result.stdout + result.stderr).splitlines()

    def test_clone_and_template(self):
        self.write(".git/config", "sk-" + "0" * 36)
        self.write(".env.example", "MODEL_API_KEY=\nOTHER_API_KEY=${SECRET}\n")
        self.write("apps/marketing/profiles/_template/style.md", "Sample")
        self.write("README.md", "Upstream\nhttp://localhost:8000\n")
        self.assertEqual(self.check(0), [])

    def test_artifacts(self):
        paths = [
            ".env", ".env.local", ".env.production", "access.log.2", "account-ledger.json",
            "data.sqlite3-wal", "Cookies", "Profile 2", "state.jsonl", "storageState.json",
            "outputs", "node_modules", ".cache", ".codex", "dist", "nested/.git",
            "secrets.yaml", "client.pem", "client.p12", "clip.mp4", "bundle.tar.gz",
            "apps/marketing/profiles/sample", "native.bin", "build", ".scratch", ".worktrees",
        ]
        for name in paths:
            if name in ("Profile 2", "outputs", "node_modules", ".cache", ".codex", "dist",
                        "build", ".scratch", ".worktrees"):
                self.write(name + "/skills/item.md")
            else:
                self.write(name)
        self.assertEqual({line.split(":")[0] for line in self.check(1)}, set(paths))

    def test_text_and_redaction(self):
        sample = "A7bc" * 8
        cases = {
            "private-key": "-----BEGIN " + "PRIVATE KEY-----",
            "credential": 'MODEL_API_KEY="' + sample + '"',
            "provider-token": "sk-" + sample,
            "cookie-value": "Cookie: id=" + sample,
            "home-path": "/" + "Users/" + sample + "/repo",
            "local-proxy": "HTTP_PROXY=" + "http://localhost:8080",
            "bearer": "Bearer " + sample,
            "embedded-auth": "https://user:" + sample + "@example.invalid",
            "embedded-media": "data:image/png;base64," + sample * 10,
        }
        for name, value in cases.items():
            self.write(name + ".md", "line one\n" + value)
        self.assertEqual(set(self.check(1)), {f"{name}.md:2:{name}" for name in cases})

    def test_external_terms(self):
        forbidden = "private" + "-test-string"
        path = self.parent / "external"
        path.write_text("\n" + forbidden + "\n", encoding="utf-8")
        self.write("text.md", "first\n" + forbidden)
        self.write(forbidden + ".md")
        self.assertEqual(set(self.check(1, "--deny-file", path)), {
            "<redacted>:0:private-name", "text.md:2:private-term",
        })
        for invalid in (self.root / "LICENSE", self.parent / "missing"):
            self.assertEqual(self.check(2, "--deny-file", invalid), [".:0:invalid-input"])

    def test_template_boundaries(self):
        area = "apps/marketing/skills/editorial/profiles/"
        self.write(area + "brief.json", "{}")
        self.write(area + "article.json", "{}")
        self.assertEqual(self.check(0), [])
        self.write(area + "other.json", "{}")
        self.assertEqual(self.check(1), [area + "other.json:0:account-profile"])

    def test_private_configuration(self):
        sample = "A7bc" * 8
        self.write(".env.sample", "API_KEY=" + sample)
        self.write("config.json", '{"apiKey": "' + sample + '"}')
        self.write("settings.toml", 'proxy = "socks5://' + '127.0.0.1:8000"')
        self.write("paths.md", "C:" + chr(92) + "Users" + chr(92) + sample + chr(92) + "test")
        self.assertEqual(set(self.check(1)), {
            ".env.sample:1:credential", "config.json:1:credential",
            "settings.toml:1:local-proxy", "paths.md:1:home-path",
        })

    def test_no_follow(self):
        link = self.root / "outside"
        try:
            link.symlink_to(self.parent, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.assertEqual(self.check(1), ["outside:0:link"])

    def test_asset_integrity_and_size(self):
        asset = "apps/web/public/icon-192.png"
        self.write(asset, "replaced")
        self.write("other", "\x00")
        with self.write("too-big").open("wb") as stream:
            stream.truncate(5 * 1024 * 1024 + 1)
        self.assertEqual(set(self.check(1)), {
            f"{asset}:0:asset-digest", "other:0:binary", "too-big:0:file-size",
        })


if __name__ == "__main__":
    unittest.main()
