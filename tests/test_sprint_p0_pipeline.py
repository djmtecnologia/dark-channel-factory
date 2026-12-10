import os
import subprocess
import tempfile
import unittest

from agents.media.media_validator import (
    BrollValidationRecord,
    analyze_video_visuals,
    validate_media_file,
    _resolve_bin,
)
from agents.validator.qc_agent import ValidatorAgent


def _run_ffmpeg(args):
    ff = _resolve_bin("ffmpeg")
    res = subprocess.run([ff, "-y", *args], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"FFmpeg fixture failed: {res.stderr}"


class TestSprintP0Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.tmp.name

        # 1. Valid moving colorful video (5s, 1280x720)
        cls.valid_vid = os.path.join(d, "valid_moving.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "testsrc=duration=5:size=1280x720:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", cls.valid_vid,
        ])

        # 2. Totally black video (5s)
        cls.black_vid = os.path.join(d, "black.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=5:r=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", cls.black_vid,
        ])

        # 3. Partially black video (3s black + 2s testsrc = 60% black)
        cls.partial_black_vid = os.path.join(d, "partial_black.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=3:r=15",
            "-f", "lavfi", "-i", "testsrc=duration=2:size=1280x720:rate=15",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            cls.partial_black_vid,
        ])

        # 4. Intentionally dark scene (luma ~12, dark_intent=True)
        cls.dark_vid = os.path.join(d, "dark_scene.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "color=c=#101018:s=1280x720:d=4:r=15",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            cls.dark_vid,
        ])

        # 5. Frozen static video (6s solid blue)
        cls.frozen_vid = os.path.join(d, "frozen.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "color=c=blue:s=1280x720:d=6:r=15",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            cls.frozen_vid,
        ])

        # 6. Audio-only mp4 (no video stream)
        cls.audio_only = os.path.join(d, "audio_only.mp4")
        _run_ffmpeg([
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:a", "aac", cls.audio_only,
        ])

        # 7. Empty file
        cls.empty_file = os.path.join(d, "empty.mp4")
        with open(cls.empty_file, "wb") as f:
            pass

        # 8. HTML disguised as mp4
        cls.html_file = os.path.join(d, "fake_html.mp4")
        with open(cls.html_file, "wb") as f:
            f.write(b"<!DOCTYPE html><html><body>403 Forbidden</body></html>" * 300)

        # 9. Corrupted mp4
        cls.corrupt_file = os.path.join(d, "corrupt.mp4")
        with open(cls.corrupt_file, "wb") as f:
            f.write(os.urandom(20_000))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_valid_broll(self):
        res = validate_media_file(self.valid_vid)
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["width"], 1280)
        self.assertEqual(res["height"], 720)

    def test_02_empty_file_rejected(self):
        res = validate_media_file(self.empty_file)
        self.assertFalse(res["valid"])
        self.assertIn("file_too_small", res["reason"])

    def test_03_html_disguised_as_mp4_rejected(self):
        res = validate_media_file(self.html_file)
        self.assertFalse(res["valid"])
        self.assertEqual(res["reason"], "invalid_content_html_or_json")

    def test_04_corrupted_video_rejected(self):
        res = validate_media_file(self.corrupt_file)
        self.assertFalse(res["valid"])
        self.assertIn("ffprobe_failed", res["reason"])

    def test_05_audio_only_no_video_stream_rejected(self):
        res = validate_media_file(self.audio_only)
        self.assertFalse(res["valid"])
        self.assertEqual(res["reason"], "no_video_stream")

    def test_06_nonexistent_file_rejected(self):
        res = validate_media_file(os.path.join(self.tmp.name, "missing.mp4"))
        self.assertFalse(res["valid"])
        self.assertEqual(res["reason"], "file_not_found")

    def test_07_totally_black_video_rejected(self):
        res = analyze_video_visuals(self.black_vid)
        self.assertFalse(res["passed"])
        self.assertTrue(any("excessive_black_frames" in i for i in res["issues"]))

    def test_08_partial_black_video_rejected(self):
        res = analyze_video_visuals(self.partial_black_vid, max_black_ratio=0.35)
        self.assertFalse(res["passed"])

    def test_09_dark_intent_scene_allowed(self):
        res = analyze_video_visuals(self.dark_vid, dark_intent=True)
        self.assertTrue(res["passed"], res)

    def test_10_frozen_video_rejected(self):
        res = analyze_video_visuals(self.frozen_vid)
        self.assertFalse(res["passed"])
        self.assertTrue(any("frozen_video" in i for i in res["issues"]))

    def test_11_valid_moving_video_approved(self):
        res = analyze_video_visuals(self.valid_vid)
        self.assertTrue(res["passed"], res)

    def test_12_qc_agent_rejects_black_video(self):
        job = {"id": "test-black", "topic": "Test", "video_type": "LONG", "script_data": {"script_full": "x" * 100}}
        qc = ValidatorAgent(session=None, job=job, video_path=self.black_vid, channel_language="pt-BR")
        qc.validate_technical_video()
        self.assertTrue(len(qc.errors) > 0, "QC should reject black/undersized video")

    def test_13_broll_record_dataclass(self):
        rec = BrollValidationRecord(job_id="j1", scene_id="s1", search_query="ai server")
        d = rec.to_dict()
        self.assertEqual(d["job_id"], "j1")
        self.assertEqual(d["validation_status"], "PENDING")


if __name__ == "__main__":
    unittest.main()
