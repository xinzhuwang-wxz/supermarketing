"""Offline checks for per-document cloud parsing consent."""
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/builtin/paper-explainer/scripts/paper_ingest.py"
spec = importlib.util.spec_from_file_location("paper_ingest", SCRIPT)
paper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paper)


class PaperUploadPrivacy(unittest.TestCase):
    def test_upload_requires_per_call_opt_in(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MINERU_API_TOKEN": "dummy"}, clear=True), \
                patch.object(paper, "_load_env"), patch.object(paper, "_mineru_rest") as cloud, \
                patch.object(paper, "_parse_pdfplumber") as local, patch("sys.stdout", new=io.StringIO()):
            pdf = Path(folder) / "sample.pdf"
            pdf.write_bytes(b"fixture")
            args = ["paper_ingest", "parse", "-i", str(pdf), "-o", folder]
            local.return_value = {"engine": "local"}
            cloud.return_value = {"engine": "cloud"}
            with patch.object(sys, "argv", args):
                self.assertEqual(paper.main(), 0)
            cloud.assert_not_called()
            with patch.object(sys, "argv", args + ["--allow-mineru-upload"]):
                self.assertEqual(paper.main(), 0)
            cloud.assert_called_once()
            self.assertEqual(paper.parse(str(pdf), folder)["engine"], "local")
            self.assertEqual(local.call_count, 2)
            self.assertEqual(cloud.call_count, 1)

    def test_abbreviated_switch_does_not_authorize_upload(self):
        args = ["paper_ingest", "parse", "-i", "sample.pdf", "-o", ".", "--allow"]
        with patch.object(sys, "argv", args), patch.object(paper, "_load_env"), \
                patch.object(paper, "parse") as parse, patch("sys.stderr", new=io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                paper.main()
            self.assertEqual(caught.exception.code, 2)
            parse.assert_not_called()

    def test_check_hides_proxy(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "https://proxy.example.test"}, clear=True), \
                patch("sys.stdout", new=io.StringIO()) as out:
            paper.check()
            self.assertNotIn("proxy.example.test", out.getvalue())
