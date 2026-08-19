from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from x_downloader import (  # noqa: E402
    InvalidXUrl,
    format_bytes,
    format_duration,
    friendly_error,
    is_valid_x_url,
    normalize_x_url,
    select_best_fallback_variants,
)


class UrlTests(unittest.TestCase):
    def test_x_url(self):
        self.assertEqual(
            normalize_x_url(" https://www.x.com/openai/status/123456?ref_src=test#top "),
            "https://x.com/openai/status/123456?ref_src=test",
        )

    def test_twitter_url_without_scheme(self):
        self.assertEqual(
            normalize_x_url("twitter.com/user/status/987654321"),
            "https://twitter.com/user/status/987654321",
        )

    def test_i_status_url(self):
        self.assertTrue(is_valid_x_url("https://x.com/i/status/123456789"))

    def test_rejects_non_post_url(self):
        with self.assertRaises(InvalidXUrl):
            normalize_x_url("https://x.com/home")

    def test_rejects_lookalike_domain(self):
        with self.assertRaises(InvalidXUrl):
            normalize_x_url("https://x.com.example.org/user/status/123")


class FormattingTests(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(format_bytes(1536), "1.5 KB")

    def test_duration(self):
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(3661), "1:01:01")

    def test_friendly_error(self):
        self.assertIn("私密", friendly_error("ERROR: login required"))
        self.assertIn("超时", friendly_error("Connection timed out"))
        self.assertIn(
            "安全连接",
            friendly_error("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol"),
        )

    def test_no_video_error(self):
        self.assertIn("没有找到", friendly_error("No video could be found in this tweet"))

    def test_selects_highest_quality_fallback_video(self):
        data = {
            "【视频1】": [
                {
                    "url": "https://video.twimg.com/a-480.mp4",
                    "content_type": "video/mp4",
                    "size": "480x270",
                    "bitrate": 256000,
                },
                {
                    "url": "https://video.twimg.com/a-720.mp4",
                    "content_type": "video/mp4",
                    "size": "1280x720",
                    "bitrate": 2176000,
                },
                {
                    "url": "https://untrusted.example/a.mp4",
                    "content_type": "video/mp4",
                    "size": "1920x1080",
                    "bitrate": 9999999,
                },
            ]
        }
        selected = select_best_fallback_variants(data)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["size"], "1280x720")
        self.assertEqual(selected[0]["bitrate"], 2176000)


if __name__ == "__main__":
    unittest.main()
