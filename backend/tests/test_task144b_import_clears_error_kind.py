"""Task 144b (Gitea #99): a successful import clears the download's error_kind."""
from all_togetharr.catalog.models import RootFolder, Title, TitleStatus, TitleType
from tests.test_task62c_series_import_download import (  # noqa: F401
    _create_download,
    _import,
    client_config,
    db_session,
    make_fake_client_with_content,
    secret_box,
    series_title,
)


def test_movie_success_clears_old_error_kind(
    db_session, client_config, secret_box, tmp_path,  # noqa: F811
):
    root = RootFolder(path=str(tmp_path / "movies"))
    db_session.add(root)
    db_session.flush()
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=root.id,
    )
    db_session.add(title)
    db_session.commit()

    content_dir = tmp_path / "downloads" / "Test.Movie.2024.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv").write_bytes(
        b"fake video content"
    )
    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")
    dl = _create_download(
        db_session, title, release_name="Test.Movie.2024.1080p.WEBRip.x264"
    )
    dl.client_tag = tag
    dl.error_kind = "import_no_root_folder"
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()
    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None


def test_series_success_clears_old_error_kind(
    db_session, series_title, client_config, secret_box, tmp_path,  # noqa: F811
):
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E02.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Breaking.Bad.S01E02.1080p.WEB.mkv").write_bytes(
        b"fake video content"
    )
    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")
    dl = _create_download(
        db_session, series_title, release_name="Breaking.Bad.S01E02.1080p"
    )
    dl.client_tag = tag
    dl.error_kind = "import_no_root_folder"
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()
    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None


def test_failure_still_sets_error_kind(
    db_session, client_config, secret_box, tmp_path,  # noqa: F811
):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=None,
    )
    db_session.add(title)
    db_session.commit()

    content_dir = tmp_path / "downloads" / "Test.Movie.2024.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv").write_bytes(
        b"fake video content"
    )
    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")
    dl = _create_download(
        db_session, title, release_name="Test.Movie.2024.1080p.WEBRip.x264"
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()
    db_session.refresh(dl)
    assert dl.error_kind == "import_no_root_folder"
    assert dl.imported_at is None


def test_retry_after_no_root_folder_clears_error_kind(
    db_session, client_config, secret_box, tmp_path,  # noqa: F811
):
    # First attempt: the title has no root folder, so the import fails.
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=None,
    )
    db_session.add(title)
    db_session.commit()

    content_dir = tmp_path / "downloads" / "Test.Movie.2024.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv").write_bytes(
        b"fake video content"
    )
    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")
    dl = _create_download(
        db_session, title, release_name="Test.Movie.2024.1080p.WEBRip.x264"
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()
    db_session.refresh(dl)
    assert dl.error_kind == "import_no_root_folder"

    # Now the title gets a root folder; the retry must clear the old error.
    root = RootFolder(path=str(tmp_path / "movies"))
    db_session.add(root)
    db_session.flush()
    title.root_folder_id = root.id
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()
    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None
