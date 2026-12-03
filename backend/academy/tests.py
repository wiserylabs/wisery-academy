import datetime
import hashlib

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from .models import AuditLog, FileAsset, SiteSettings, Track


@pytest.fixture
def track(db):
    return Track.objects.create(slug="slide-decks", title="Slide Decks", sort_order=1)


@pytest.fixture
def technical_track(db):
    return Track.objects.create(slug="technical-section", title="Technical Section", sort_order=7)


def make_upload(name="day1.pptx", content=b"fake-pptx-bytes"):
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


@pytest.mark.django_db
class TestFileAssetModel:
    def test_storage_key_follows_track_id_version_convention(self, track):
        fa = FileAsset(track=track, title="Day 1 deck", version="2.4.1")
        fa.file.save("day1.pptx", make_upload(), save=False)
        assert fa.file.name == f"{track.slug}/{fa.id}/2.4.1/day1.pptx"

    def test_new_file_defaults_to_draft_and_pending_scan(self, track):
        fa = FileAsset.objects.create(track=track, title="Day 1 deck")
        assert fa.status == "draft"
        assert fa.scan_status == "pending"
        assert fa.published_at is None

    def test_compute_checksum_matches_sha256_of_the_bytes(self, track):
        content = b"fake-pptx-bytes"
        fa = FileAsset(track=track, title="Day 1 deck")
        fa.file.save("day1.pptx", make_upload(content=content), save=False)
        fa.save()

        checksum = fa.compute_checksum()

        assert checksum == hashlib.sha256(content).hexdigest()
        assert fa.checksum_sha256 == checksum


@pytest.mark.django_db
class TestFileUploadAndPublishAPI:
    def test_editor_can_upload_a_file_as_draft(self, as_user, editor, track):
        client = as_user(editor)
        resp = client.post(
            "/api/files/",
            {"track": track.id, "title": "Day 1 deck", "version": "2.4.1", "file": make_upload()},
            format="multipart",
        )
        assert resp.status_code == 201, resp.data
        assert resp.data["status"] == "draft"
        assert len(resp.data["checksum_sha256"]) == 64  # computed synchronously on upload
        assert resp.data["download_url"] is None  # not published yet

    def test_student_cannot_upload_a_file(self, as_user, student, track):
        client = as_user(student)
        resp = client.post(
            "/api/files/",
            {"track": track.id, "title": "Day 1 deck", "file": make_upload()},
            format="multipart",
        )
        assert resp.status_code == 403

    def test_publish_sets_status_and_writes_an_audit_log_entry(self, as_user, editor, track):
        client = as_user(editor)
        upload = client.post(
            "/api/files/",
            {"track": track.id, "title": "Day 1 deck", "file": make_upload()},
            format="multipart",
        )
        file_id = upload.data["id"]

        resp = client.post(f"/api/files/{file_id}/publish/")

        assert resp.status_code == 200
        assert resp.data["status"] == "published"
        assert resp.data["published_at"] is not None
        assert resp.data["download_url"] is not None

        # perform_create() already logged "upload"; publish adds a second,
        # distinct row -- this is correct, so filter to the one we're
        # checking rather than assuming there's only one.
        entry = AuditLog.objects.get(target_id=file_id, action="publish")
        assert entry.action == "publish"
        assert entry.user.email == editor.email

    def test_student_cannot_publish_a_file(self, as_user, editor, student, track):
        upload = as_user(editor).post(
            "/api/files/",
            {"track": track.id, "title": "Day 1 deck", "file": make_upload()},
            format="multipart",
        )
        file_id = upload.data["id"]

        resp = as_user(student).post(f"/api/files/{file_id}/publish/")
        assert resp.status_code == 403

    def test_delete_writes_an_audit_log_entry_before_the_row_is_gone(self, as_user, editor, track):
        upload = as_user(editor).post(
            "/api/files/",
            {"track": track.id, "title": "Day 1 deck", "file": make_upload()},
            format="multipart",
        )
        file_id = upload.data["id"]

        resp = as_user(editor).delete(f"/api/files/{file_id}/")

        assert resp.status_code == 204
        assert not FileAsset.objects.filter(id=file_id).exists()
        entry = AuditLog.objects.get(target_id=file_id, action="delete")
        assert entry.user.email == editor.email

    def test_downloaded_flag_reflects_the_requesting_users_own_progress(self, as_user, editor, student, track):
        f = FileAsset.objects.create(track=track, title="Day 1 deck", status="published", visibility="all")

        before = as_user(student).get(f"/api/files/{f.id}/")
        assert before.data["downloaded"] is False

        as_user(student).post(f"/api/files/{f.id}/mark_downloaded/")
        after = as_user(student).get(f"/api/files/{f.id}/")
        assert after.data["downloaded"] is True

        # Someone else's download doesn't leak onto this file's flag for the editor.
        as_editor = as_user(editor).get(f"/api/files/{f.id}/")
        assert as_editor.data["downloaded"] is False


@pytest.mark.django_db
class TestRoleBasedVisibility:
    """The part the whole portal hinges on: Student sees the general
    material, Technical also sees the Technical Section, Editor sees
    everything including drafts."""

    @pytest.fixture(autouse=True)
    def _files(self, track, technical_track, editor):
        self.public_file = FileAsset.objects.create(
            track=track, title="Day 1 deck", status="published", visibility="all", uploaded_by=editor,
        )
        self.technical_file = FileAsset.objects.create(
            track=technical_track, title="Runbook", status="published", visibility="technical_plus", uploaded_by=editor,
        )
        self.editors_only_file = FileAsset.objects.create(
            track=technical_track, title="Draft process notes", status="published", visibility="editors_only", uploaded_by=editor,
        )
        self.draft_file = FileAsset.objects.create(
            track=track, title="Unfinished deck", status="draft", visibility="all", uploaded_by=editor,
        )

    def test_student_sees_only_all_visibility_published_files(self, as_user, student):
        resp = as_user(student).get("/api/files/")
        titles = {f["title"] for f in resp.data["results"]}
        assert titles == {"Day 1 deck"}

    def test_technical_sees_technical_plus_but_not_editors_only(self, as_user, technical):
        resp = as_user(technical).get("/api/files/")
        titles = {f["title"] for f in resp.data["results"]}
        assert titles == {"Day 1 deck", "Runbook"}

    def test_editor_sees_everything_including_drafts(self, as_user, editor):
        resp = as_user(editor).get("/api/files/")
        titles = {f["title"] for f in resp.data["results"]}
        assert titles == {"Day 1 deck", "Runbook", "Draft process notes", "Unfinished deck"}

    def test_draft_file_is_invisible_to_non_editors_regardless_of_visibility(self, as_user, technical):
        resp = as_user(technical).get("/api/files/")
        titles = {f["title"] for f in resp.data["results"]}
        assert "Unfinished deck" not in titles

    def test_student_cannot_fetch_a_technical_file_directly_by_id(self, as_user, student):
        resp = as_user(student).get(f"/api/files/{self.technical_file.id}/")
        assert resp.status_code == 404  # filtered out of the queryset entirely, not a 403 leak


@pytest.mark.django_db
@pytest.mark.django_db
class TestMarkDownloaded:
    """A student recording their own progress is not the same thing as
    editing the file — this must stay allowed for anyone who can already
    see the file, even though it's a POST. (Regression test: CanViewFile
    used to blanket-deny every non-GET method to non-editors, which broke
    this for every Student and Technical user.)"""

    def test_student_can_mark_a_visible_file_as_downloaded(self, as_user, student, track):
        f = FileAsset.objects.create(track=track, title="Day 1 deck", status="published", visibility="all")
        resp = as_user(student).post(f"/api/files/{f.id}/mark_downloaded/")
        assert resp.status_code == 200
        f.refresh_from_db()
        assert f.progress.get(user=student).downloaded_at is not None

    def test_student_cannot_mark_a_hidden_technical_file_as_downloaded(self, as_user, student, technical_track):
        f = FileAsset.objects.create(
            track=technical_track, title="Runbook", status="published", visibility="technical_plus"
        )
        resp = as_user(student).post(f"/api/files/{f.id}/mark_downloaded/")
        assert resp.status_code == 404  # excluded from the queryset entirely


class TestTrackAPI:
    def test_tracks_require_authentication(self, api_client):
        resp = api_client.get("/api/tracks/")
        assert resp.status_code == 401

    def test_authenticated_user_can_list_tracks(self, as_user, student, track):
        resp = as_user(student).get("/api/tracks/")
        assert resp.status_code == 200
        assert any(t["slug"] == "slide-decks" for t in resp.data["results"])

    def test_published_and_downloaded_counts_are_real_not_fake(self, as_user, editor, student, track):
        published = FileAsset.objects.create(track=track, title="Day 1 deck", status="published", visibility="all")
        FileAsset.objects.create(track=track, title="Draft deck", status="draft", visibility="all")

        before = as_user(student).get("/api/tracks/")
        row = next(t for t in before.data["results"] if t["slug"] == "slide-decks")
        assert row["file_count"] == 2  # counts drafts too
        assert row["published_count"] == 1  # a draft was never downloadable
        assert row["downloaded_count"] == 0

        as_user(student).post(f"/api/files/{published.id}/mark_downloaded/")
        after = as_user(student).get("/api/tracks/")
        row = next(t for t in after.data["results"] if t["slug"] == "slide-decks")
        assert row["downloaded_count"] == 1


def _slide_row(client):
    resp = client.get("/api/tracks/")
    return next(t for t in resp.data["results"] if t["slug"] == "slide-decks")


@pytest.mark.django_db
class TestEditorConfirmedCompletion:
    """An item only counts as done for a learner once an Editor marks it
    completed for them -- downloading it is not enough."""

    @pytest.fixture
    def must_read(self, track):
        return FileAsset.objects.create(
            track=track, title="Day 1 deck", status="published", visibility="all", must_read=True,
        )

    def _mark(self, client, learner, file, completed=True):
        return client.patch(
            f"/api/learners/{learner.id}/progress/",
            {"file": str(file.id), "completed": completed},
            format="json",
        )

    def test_downloading_does_not_count_as_completion(self, as_user, student, must_read):
        client = as_user(student)
        client.post(f"/api/files/{must_read.id}/mark_downloaded/")
        row = _slide_row(client)
        assert row["must_read_count"] == 1
        assert row["must_read_completed_count"] == 0
        assert client.get(f"/api/files/{must_read.id}/").data["completed"] is False

    def test_editor_marks_completed_for_one_learner_only(self, as_user, editor, student, make_user, must_read):
        other = make_user("noa@wisery.test", role="student")
        resp = self._mark(as_user(editor), student, must_read)
        assert resp.status_code == 200, resp.data
        assert resp.data["completed"] == 1 and resp.data["total"] == 1
        assert resp.data["items"][0]["completed_by"] == editor.email

        student_client = as_user(student)
        row = _slide_row(student_client)
        assert row["must_read_completed_count"] == 1
        assert row["completed_count"] == 1
        assert student_client.get(f"/api/files/{must_read.id}/").data["completed"] is True

        assert _slide_row(as_user(other))["must_read_completed_count"] == 0

    def test_editor_can_unmark(self, as_user, editor, student, must_read):
        self._mark(as_user(editor), student, must_read, True)
        resp = self._mark(as_user(editor), student, must_read, False)
        assert resp.data["completed"] == 0
        assert _slide_row(as_user(student))["must_read_completed_count"] == 0

    def test_marking_is_audited_with_the_learner(self, as_user, editor, student, must_read):
        self._mark(as_user(editor), student, must_read)
        entry = AuditLog.objects.get(action="mark_completed")
        assert entry.user == editor
        assert entry.target_id == str(must_read.id)
        assert entry.metadata == {"learner": student.email}

    @pytest.mark.parametrize("who", ["student", "technical"])
    def test_only_editors_can_mark_or_view(self, request, as_user, who, student, must_read):
        client = as_user(request.getfixturevalue(who))
        assert self._mark(client, student, must_read).status_code == 403
        assert client.get(f"/api/learners/{student.id}/progress/").status_code == 403

    def test_checklist_lists_only_must_read_items_the_learner_can_see(
        self, as_user, editor, student, technical, track, technical_track, must_read,
    ):
        FileAsset.objects.create(track=track, title="Optional deck", status="published", visibility="all")
        FileAsset.objects.create(
            track=technical_track, title="Runbook", status="published",
            visibility="technical_plus", must_read=True,
        )
        client = as_user(editor)
        student_titles = [i["title"] for i in client.get(f"/api/learners/{student.id}/progress/").data["items"]]
        technical_titles = [i["title"] for i in client.get(f"/api/learners/{technical.id}/progress/").data["items"]]
        assert student_titles == ["Day 1 deck"]
        assert sorted(technical_titles) == ["Day 1 deck", "Runbook"]

    def test_cannot_mark_a_file_hidden_from_the_learner(self, as_user, editor, student, technical_track):
        hidden = FileAsset.objects.create(
            track=technical_track, title="Runbook", status="published",
            visibility="technical_plus", must_read=True,
        )
        assert self._mark(as_user(editor), student, hidden).status_code == 400

    def test_rejects_a_bad_file_id_or_flag(self, as_user, editor, student, must_read):
        client = as_user(editor)
        bad_id = client.patch(
            f"/api/learners/{student.id}/progress/", {"file": "nope", "completed": True}, format="json",
        )
        bad_flag = client.patch(
            f"/api/learners/{student.id}/progress/", {"file": str(must_read.id), "completed": "yes"}, format="json",
        )
        assert bad_id.status_code == 400
        assert bad_flag.status_code == 400


@pytest.mark.django_db
class TestCertificationExamGate:
    """The exam library opens to a learner only when the window is open AND an
    Editor has completed every must-read item for them."""

    @pytest.fixture
    def exam_track(self, db):
        return Track.objects.create(slug="certification-exam", title="Certification Exam", sort_order=8)

    @pytest.fixture
    def setup(self, track, exam_track):
        today = timezone.localdate()
        site = SiteSettings.load()
        site.exam_opens_at = today - datetime.timedelta(days=1)
        site.exam_closes_at = today + datetime.timedelta(days=30)
        site.exam_track = exam_track
        site.save()
        reading = FileAsset.objects.create(
            track=track, title="Day 1 deck", status="published", visibility="all", must_read=True,
        )
        exam_file = FileAsset.objects.create(
            track=exam_track, title="The exam", status="published", visibility="all",
        )
        return reading, exam_file

    def _complete(self, as_user, editor, learner, file):
        resp = as_user(editor).patch(
            f"/api/learners/{learner.id}/progress/", {"file": str(file.id), "completed": True}, format="json",
        )
        assert resp.status_code == 200, resp.data

    def _exam_files(self, client, exam_track):
        return client.get(f"/api/files/?track={exam_track.id}").data["results"]

    def test_locked_until_required_reading_is_completed(self, as_user, editor, student, exam_track, setup):
        reading, exam_file = setup
        client = as_user(student)
        assert self._exam_files(client, exam_track) == []
        assert client.get(f"/api/files/{exam_file.id}/").status_code == 404
        s = client.get("/api/settings/").data
        assert (s["exam_unlocked"], s["required_completed"], s["required_total"]) == (False, 0, 1)

        self._complete(as_user, editor, student, reading)
        client = as_user(student)
        assert [f["title"] for f in self._exam_files(client, exam_track)] == ["The exam"]
        s = client.get("/api/settings/").data
        assert (s["exam_unlocked"], s["required_completed"], s["required_total"]) == (True, 1, 1)

    def test_closed_window_keeps_it_locked_even_when_complete(self, as_user, editor, student, exam_track, setup):
        reading, _ = setup
        self._complete(as_user, editor, student, reading)
        site = SiteSettings.load()
        site.exam_closes_at = timezone.localdate() - datetime.timedelta(days=1)
        site.exam_opens_at = site.exam_closes_at - datetime.timedelta(days=10)
        site.save()
        client = as_user(student)
        assert self._exam_files(client, exam_track) == []
        assert client.get("/api/settings/").data["exam_unlocked"] is False

    def test_editors_always_see_the_exam_library(self, as_user, editor, exam_track, setup):
        client = as_user(editor)
        assert [f["title"] for f in self._exam_files(client, exam_track)] == ["The exam"]
        assert client.get("/api/settings/").data["exam_unlocked"] is True

    def test_must_read_items_inside_the_exam_library_do_not_count(self, as_user, student, exam_track, setup):
        FileAsset.objects.create(
            track=exam_track, title="Exam rules", status="published", visibility="all", must_read=True,
        )
        assert as_user(student).get("/api/settings/").data["required_total"] == 1

    def test_locked_exam_library_counts_for_nothing_on_the_track_list(self, as_user, student, exam_track, setup):
        FileAsset.objects.create(
            track=exam_track, title="Exam rules", status="published", visibility="all", must_read=True,
        )
        rows = as_user(student).get("/api/tracks/").data["results"]
        exam_row = next(t for t in rows if t["slug"] == "certification-exam")
        assert exam_row["must_read_count"] == 0


@pytest.mark.django_db(transaction=True)
def test_migration_0006_updates_copy_and_moves_exam_link_off_the_study_guide():
    """Replays the live situation: tracks seeded with the old copy, and the
    exam link still pointing at the study guide (seeded before #5)."""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    before = [("academy", "0005_fileprogress_completed")]
    executor = MigrationExecutor(connection)
    executor.migrate(before)
    old_apps = executor.loader.project_state(before).apps
    OldTrack = old_apps.get_model("academy", "Track")
    study = OldTrack.objects.create(slug="study-guide", title="Certification Study Guide", sort_order=6)
    OldTrack.objects.create(slug="admin-guide", title="Administrator Guide", description="old", sort_order=5)
    old_apps.get_model("academy", "SiteSettings").objects.create(pk=1, exam_track_id=study.id)

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    admin = Track.objects.get(slug="admin-guide")
    assert (admin.title, admin.description) == ("Troubleshooting Guide", "FAQs and system troubleshooting")
    assert Track.objects.get(slug="study-guide").description == (
        "Focused review aligned to the certification and sanity process"
    )
    exam = Track.objects.get(slug="certification-exam")
    assert SiteSettings.objects.get(pk=1).exam_track_id == exam.id
