"""System admin: licence number cleaning, upload type detection, edit rules."""

import pytest

from backend.app.members.system_admin import (
    FILE_PART_BYTES, PAPERS_TYPES, PHOTO_TYPES, clean_license, required_uploads,
    sniff_file_type, split_parts,
)


@pytest.mark.parametrize("raw, cleaned", [
    ("DK0123456L00001", "DK0123456L00001"),
    ("dk 0123456 l00001", "DK0123456L00001"),
    ("CTG-1234/5678", "CTG-1234/5678"),
])
def test_license_accepts_and_tidies(raw, cleaned):
    assert clean_license(raw) == cleaned


@pytest.mark.parametrize("raw", ["", "AB12", "ABCDEFGH", "DK#0123456", "A" * 31, "দক১২৩৪৫৬"])
def test_license_rejects_bad_values(raw):
    with pytest.raises(ValueError):
        clean_license(raw)


@pytest.mark.parametrize("head, expected", [
    (b"\xff\xd8\xff\xe0\x00\x10JFIF", (".jpg", "image/jpeg")),
    (b"\x89PNG\r\n\x1a\n\x00\x00", (".png", "image/png")),
    (b"%PDF-1.7\n", (".pdf", "application/pdf")),
    (b"RIFF\x24\x00\x00\x00WEBPVP8 ", (".webp", "image/webp")),
])
def test_sniff_known_types(head, expected):
    assert sniff_file_type(head) == expected


@pytest.mark.parametrize("head", [b"", b"<html><script>", b"MZ\x90\x00", b"GIF89a", b"RIFF\x00\x00\x00\x00WAVE"])
def test_sniff_rejects_other_files(head):
    assert sniff_file_type(head) is None


def test_pdf_allowed_for_papers_but_not_photo():
    assert "application/pdf" in PAPERS_TYPES
    assert "application/pdf" not in PHOTO_TYPES


@pytest.mark.parametrize("has_documents, identity_changed, needed", [
    (True, False, set()),                         # only the licence no changed: no files needed
    (True, True, {"papers"}),                     # new plate or type: new papers
    (False, False, {"driver_photo", "papers"}),   # vehicle with no documents yet: both
    (False, True, {"driver_photo", "papers"}),
])
def test_edit_required_uploads(has_documents, identity_changed, needed):
    assert required_uploads(has_documents, identity_changed) == needed


@pytest.mark.parametrize("size", [1, 300, FILE_PART_BYTES - 1, FILE_PART_BYTES, FILE_PART_BYTES + 1,
                                  5 * 1024 * 1024])
def test_files_are_split_into_small_parts_and_rejoin_exactly(size):
    data = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
    parts = split_parts(data)
    assert b"".join(parts) == data
    assert all(0 < len(part) <= FILE_PART_BYTES for part in parts)
    assert len(parts) == -(-size // FILE_PART_BYTES)


def test_empty_file_is_one_empty_part():
    assert split_parts(b"") == [b""]
