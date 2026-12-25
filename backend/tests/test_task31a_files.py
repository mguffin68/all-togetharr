"""Tests for Task 31a: import file helpers."""

import errno
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from all_togetharr.importer.files import (
    VIDEO_EXTENSIONS,
    ImportFailure,
    pick_main_video,
    place_file,
    recycle,
)


class TestImportFailure:
    """ImportFailure has a kind attribute and never includes other users' paths."""

    def test_has_kind_attribute(self):
        exc = ImportFailure("no_video")
        assert exc.kind == "no_video"

    def test_message_contains_kind_not_path(self):
        exc = ImportFailure("no_video")
        msg = str(exc)
        assert msg == "no_video"
        assert "/home/" not in msg

    def test_is_exception(self):
        with pytest.raises(ImportFailure, match="no_video"):
            raise ImportFailure("no_video")


class TestVideoExtensions:
    def test_contains_common_formats(self):
        for ext in ("mkv", "mp4", "avi", "m4v", "mov", "wmv", "ts", "m2ts", "webm"):
            assert ext in VIDEO_EXTENSIONS


class TestPickMainVideo:
    def test_single_video_file(self, tmp_path: Path):
        video = tmp_path / "movie.mp4"
        video.write_bytes(b"fake video content")
        assert pick_main_video(video) == video

    def test_single_non_video_file(self, tmp_path: Path):
        txt = tmp_path / "readme.txt"
        txt.write_bytes(b"readme")
        with pytest.raises(ImportFailure, match="no_video"):
            pick_main_video(txt)

    def test_single_file_uppercase_extension(self, tmp_path: Path):
        video = tmp_path / "movie.MKV"
        video.write_bytes(b"fake")
        assert pick_main_video(video) == video

    def test_directory_picks_largest_non_sample(self, tmp_path: Path):
        # Create a sample file that should be skipped
        sample = tmp_path / "sample.mkv"
        sample.write_bytes(b"x" * 1000)

        # Create a Sample/ directory with a file that should be skipped
        sample_dir = tmp_path / "Sample"
        sample_dir.mkdir()
        (sample_dir / "extra.mkv").write_bytes(b"y" * 1000)

        # Create two real videos of different sizes
        small = tmp_path / "small.mp4"
        small.write_bytes(b"small")

        large = tmp_path / "large.avi"
        large.write_bytes(b"l" * 10000)

        result = pick_main_video(tmp_path)
        assert result == large

    def test_directory_skips_sample_stem(self, tmp_path: Path):
        (tmp_path / "sample.mkv").write_bytes(b"sample")
        (tmp_path / "SAMPLE.mkv").write_bytes(b"sample upper")
        (tmp_path / "real.mkv").write_bytes(b"real")

        result = pick_main_video(tmp_path)
        assert result.stem == "real"

    def test_directory_no_video(self, tmp_path: Path):
        (tmp_path / "readme.txt").write_bytes(b"no video here")
        with pytest.raises(ImportFailure, match="no_video"):
            pick_main_video(tmp_path)

    def test_directory_only_sample_files(self, tmp_path: Path):
        (tmp_path / "sample.mkv").write_bytes(b"sample")
        sample_dir = tmp_path / "samples"
        sample_dir.mkdir()
        (sample_dir / "extra.mp4").write_bytes(b"extra")
        with pytest.raises(ImportFailure, match="no_video"):
            pick_main_video(tmp_path)

    def test_missing_source(self, tmp_path: Path):
        with pytest.raises(ImportFailure, match="source_missing"):
            pick_main_video(tmp_path / "nonexistent")

    def test_tie_break_by_sorted_path(self, tmp_path: Path):
        # Two files of the same size — pick by sorted path
        a = tmp_path / "a.mp4"
        a.write_bytes(b"same")
        b = tmp_path / "b.mp4"
        b.write_bytes(b"same")

        result = pick_main_video(tmp_path)
        assert result == a

    def test_sample_in_stem_and_sampler_not_matched(self, tmp_path: Path):
        # "Movie.2024.1080p-sample.mkv" has "sample" as a word in the stem
        # — it must be skipped even though it is the largest
        sample_file = tmp_path / "Movie.2024.1080p-sample.mkv"
        sample_file.write_bytes(b"x" * 50000)

        main_file = tmp_path / "Movie.2024.1080p.mkv"
        main_file.write_bytes(b"y" * 1000)

        result = pick_main_video(tmp_path)
        assert result == main_file

        # "Sampler" must NOT be treated as a sample (word-boundary)
        sampler_dir = tmp_path / "sampler_dir"
        sampler_dir.mkdir()
        sampler_file = sampler_dir / "Movie.Sampler.2024.mkv"
        sampler_file.write_bytes(b"z" * 5000)
        assert pick_main_video(sampler_dir) == sampler_file


class TestPlaceFile:
    def test_hardlink_succeeds(self, tmp_path: Path):
        src = tmp_path / "src.mp4"
        src.write_bytes(b"video data")
        dest = tmp_path / "dest.mp4"

        result = place_file(src, dest)

        assert result == "hardlink"
        assert dest.exists()
        assert os.path.samefile(src, dest)
        # Source still exists
        assert src.exists()

    def test_same_inode_returns_existing(self, tmp_path: Path):
        src = tmp_path / "src.mp4"
        src.write_bytes(b"video data")
        dest = tmp_path / "dest.mp4"

        # Create dest as a hardlink of src
        os.link(src, dest)

        result = place_file(src, dest)
        assert result == "existing"

    def test_copy_fallback_when_hardlink_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        # Create two separate temp dirs so hardlink would fail cross-device
        src_dir = tmp_path / "src_dir"
        src_dir.mkdir()
        dest_dir = tmp_path / "dest_dir"
        dest_dir.mkdir()

        src = src_dir / "video.mkv"
        src.write_bytes(b"content for copy")
        dest = dest_dir / "video.mkv"

        # Monkeypatch os.link to always raise cross-device error
        def fake_link(*args, **kwargs):
            raise OSError(errno.EXDEV, "cross-device link not permitted")
        monkeypatch.setattr(os, "link", fake_link)

        result = place_file(src, dest)

        assert result == "copy"
        assert dest.exists()
        assert dest.read_bytes() == b"content for copy"
        # No partial file left
        assert not (dest.with_name(dest.name + ".partial")).exists()
        # Source still exists
        assert src.exists()

    def test_copy_failure_removes_partial(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from unittest.mock import patch

        src = tmp_path / "src.mp4"
        src.write_bytes(b"data")
        dest = tmp_path / "dest.mp4"
        partial = dest.with_name(dest.name + ".partial")

        # Force copy path: monkeypatch os.link to fail
        def fake_link(*args, **kwargs):
            raise OSError(errno.EXDEV, "cross-device link not permitted")
        monkeypatch.setattr(os, "link", fake_link)

        # Patch os.replace at the module level where it's used
        with patch("all_togetharr.importer.files.os.replace") as mock_replace:
            mock_replace.side_effect = OSError("replace failed")

            with pytest.raises(OSError, match="replace failed"):
                place_file(src, dest)

            # Partial file should be cleaned up
            assert not partial.exists()

    def test_destination_exists_different_file(self, tmp_path: Path):
        src = tmp_path / "src.mp4"
        src.write_bytes(b"source")
        dest = tmp_path / "dest.mp4"
        dest.write_bytes(b"existing different content")

        with pytest.raises(ImportFailure, match="destination_exists"):
            place_file(src, dest)

    def test_dest_parent_created(self, tmp_path: Path):
        src = tmp_path / "src.mp4"
        src.write_bytes(b"data")
        dest = tmp_path / "a" / "b" / "dest.mp4"

        place_file(src, dest)

        assert dest.exists()
        assert os.path.samefile(src, dest)


class TestRecycle:
    def test_basic_recycle(self, tmp_path: Path):
        now = datetime(2025, 6, 15, 10, 30, 0, tzinfo=UTC)
        src = tmp_path / "movie.mp4"
        src.write_bytes(b"video")
        recycle_dir = tmp_path / "recycle"

        result = recycle(src, recycle_dir, now=now)

        expected = recycle_dir / "20250615-103000" / "movie.mp4"
        assert result == expected
        assert result.exists()
        assert not src.exists()

    def test_recycle_name_collision(self, tmp_path: Path):
        now = datetime(2025, 6, 15, 10, 30, 0, tzinfo=UTC)
        recycle_dir = tmp_path / "recycle"

        # Pre-create the target
        (recycle_dir / "20250615-103000").mkdir(parents=True)
        existing = recycle_dir / "20250615-103000" / "movie.mp4"
        existing.write_bytes(b"existing")

        src = tmp_path / "movie.mp4"
        src.write_bytes(b"new video")

        result = recycle(src, recycle_dir, now=now)

        expected = recycle_dir / "20250615-103000" / "movie (1).mp4"
        assert result == expected
        assert result.read_bytes() == b"new video"

    def test_recycle_second_collision(self, tmp_path: Path):
        now = datetime(2025, 6, 15, 10, 30, 0, tzinfo=UTC)
        recycle_dir = tmp_path / "recycle"
        stamp_dir = recycle_dir / "20250615-103000"
        stamp_dir.mkdir(parents=True)

        # Pre-create both movie.mp4 and movie (1).mp4
        (stamp_dir / "movie.mp4").write_bytes(b"existing")
        (stamp_dir / "movie (1).mp4").write_bytes(b"existing2")

        src = tmp_path / "movie.mp4"
        src.write_bytes(b"newest")

        result = recycle(src, recycle_dir, now=now)

        expected = recycle_dir / "20250615-103000" / "movie (2).mp4"
        assert result == expected

    def test_recycle_no_extension_collision(self, tmp_path: Path):
        now = datetime(2025, 6, 15, 10, 30, 0, tzinfo=UTC)
        recycle_dir = tmp_path / "recycle"
        stamp_dir = recycle_dir / "20250615-103000"
        stamp_dir.mkdir(parents=True)
        (stamp_dir / "Makefile").write_bytes(b"existing")

        src = tmp_path / "Makefile"
        src.write_bytes(b"new makefile")

        result = recycle(src, recycle_dir, now=now)

        expected = recycle_dir / "20250615-103000" / "Makefile (1)"
        assert result == expected
        assert result.exists()

    def test_recycle_source_removed(self, tmp_path: Path):
        now = datetime(2025, 6, 15, 10, 30, 0, tzinfo=UTC)
        src = tmp_path / "video.mkv"
        src.write_bytes(b"content")
        recycle_dir = tmp_path / "recycle"

        recycle(src, recycle_dir, now=now)

        assert not src.exists()
