"""A refusing host stops requests to that host while the run finishes and exits nonzero (#349)."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import date
from pathlib import Path
from unittest import mock

from collector import build_press_pdf as bpp


class TestRefusedHostContinues(unittest.TestCase):
    def _run_with_urls(self, urls: list[str], resolver):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            url_file = tmp_path / "urls.txt"
            url_file.write_text("\n".join(urls) + "\n", encoding="utf-8")
            out_dir = tmp_path / "out"
            out_pdf = out_dir / "merged.pdf"

            merged_inputs: list[Path] = []

            def fake_write_pdf(path: Path, *_args, **_kwargs) -> bool:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"%PDF-1.4\n" + b"0" * 600)
                return True

            def fake_merge(inputs: list[Path], dst: Path) -> bool:
                merged_inputs.extend(inputs)
                dst.write_bytes(b"%PDF-1.4\nmerged\n")
                return True

            stdout = io.StringIO()
            stderr = io.StringIO()
            argv = [
                "build_press_pdf.py",
                "--url-file",
                str(url_file),
                "--out-dir",
                str(out_dir),
                "--out-name",
                "merged.pdf",
                "--delay",
                "0",
            ]
            exit_code = 0
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(bpp, "resolve_url_content", side_effect=resolver),
                mock.patch.object(bpp, "write_pdf", side_effect=fake_write_pdf),
                mock.patch.object(bpp, "merge", side_effect=fake_merge),
                mock.patch.object(bpp, "_PROVENANCE_AVAILABLE", False),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                try:
                    bpp.main()
                except SystemExit as exc:
                    exit_code = exc.code if isinstance(exc.code, int) else 1

            return exit_code, out_pdf.exists(), merged_inputs, stdout.getvalue(), stderr.getvalue()

    def test_blocked_host_is_skipped_on_later_links_and_pdf_is_written(self):
        calls: list[str] = []

        def resolver(url: str, _args, _verify_tls):
            calls.append(url)
            if "refuse.example" in url:
                raise bpp.BlockedHost(url, 403)
            return (("Sample Title", "", "Body text " * 20, date(2025, 1, 1)), None)

        urls = [
            "https://ok1.example/a",
            "https://refuse.example/b",
            "https://refuse.example/c",
            "https://ok2.example/d",
        ]
        code, pdf_exists, merged, out, _err = self._run_with_urls(urls, resolver)

        self.assertNotEqual(code, 0)
        self.assertTrue(pdf_exists)
        self.assertEqual(len(merged), 2)
        self.assertEqual(
            calls,
            [
                "https://ok1.example/a",
                "https://refuse.example/b",
                "https://ok2.example/d",
            ],
        )
        self.assertIn("https://refuse.example/b", out)
        self.assertIn("https://refuse.example/c", out)
        self.assertIn("host refused earlier", out)

    def test_robots_denied_exits_nonzero_and_writes_pdf_for_other_hosts(self):
        calls: list[str] = []

        def resolver(url: str, _args, _verify_tls):
            calls.append(url)
            if "robots.example" in url:
                raise bpp.RobotsDenied(f"robots.txt disallows {url}")
            return (("Sample Title", "", "Body text " * 20, date(2025, 1, 1)), None)

        urls = [
            "https://robots.example/page1",
            "https://robots.example/page2",
            "https://good.example/page3",
        ]
        code, pdf_exists, merged, out, _err = self._run_with_urls(urls, resolver)

        self.assertNotEqual(code, 0)
        self.assertTrue(pdf_exists)
        self.assertEqual(len(merged), 1)
        self.assertEqual(
            calls,
            [
                "https://robots.example/page1",
                "https://good.example/page3",
            ],
        )
        self.assertIn("robots.txt disallows", out)

    def test_other_failure_also_exits_nonzero_with_reason(self):
        def resolver(url: str, _args, _verify_tls):
            if "broken.example" in url:
                return None
            return (("Sample Title", "", "Body text " * 20, date(2025, 1, 1)), None)

        urls = ["https://good.example/a", "https://broken.example/b"]
        code, pdf_exists, merged, out, _err = self._run_with_urls(urls, resolver)

        self.assertNotEqual(code, 0)
        self.assertTrue(pdf_exists)
        self.assertEqual(len(merged), 1)
        self.assertIn("https://broken.example/b", out)
        self.assertIn("fetch returned no content", out)

    def test_www_and_bare_host_share_refusal_state(self):
        calls: list[str] = []

        def resolver(url: str, _args, _verify_tls):
            calls.append(url)
            if "agency.example" in url or "other.example" in url:
                raise bpp.BlockedHost(url, 403)
            return (("Sample Title", "", "Body text " * 20, date(2025, 1, 1)), None)

        urls = [
            "https://www.agency.example/a",
            "https://agency.example/b",
            "https://other.example/c",
            "https://WWW.other.example/d",
            "https://good.example/e",
        ]
        code, pdf_exists, merged, out, _err = self._run_with_urls(urls, resolver)

        self.assertNotEqual(code, 0)
        self.assertTrue(pdf_exists)
        self.assertEqual(len(merged), 1)
        self.assertEqual(
            calls,
            [
                "https://www.agency.example/a",
                "https://other.example/c",
                "https://good.example/e",
            ],
        )
        self.assertIn("https://agency.example/b", out)
        self.assertIn("https://WWW.other.example/d", out)
        self.assertIn("host refused earlier", out)


if __name__ == "__main__":
    unittest.main()
