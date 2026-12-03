from rest_framework import serializers

from .access import exam_access, required_reading
from .models import FileAsset, FileProgress, SiteSettings, Track


class FileAssetSerializer(serializers.ModelSerializer):
    # .url on an S3Boto3Storage-backed FileField is a presigned URL that
    # expires in AWS_QUERYSTRING_EXPIRE seconds (see settings.py) — nobody
    # ever gets a permanent link to the bucket.
    download_url = serializers.SerializerMethodField()
    uploaded_by_email = serializers.CharField(source="uploaded_by.email", read_only=True)
    # Whether the CURRENT user has downloaded this file before -- backs the
    # small "already downloaded" indicator in the file table. Always False
    # for an anonymous/missing request context (e.g. serialized outside a view).
    downloaded = serializers.SerializerMethodField()
    # Whether an Editor has marked this file completed for the CURRENT user.
    completed = serializers.SerializerMethodField()

    class Meta:
        model = FileAsset
        # "file" is the multipart upload field, write-only — clients never
        # get a raw storage path back, only the presigned "download_url".
        fields = [
            "id", "track", "title", "version", "file", "download_url",
            "size_bytes", "mime_type", "visibility", "status", "must_read",
            "checksum_sha256", "scan_status", "annotation",
            "uploaded_by_email", "downloaded", "completed", "created_at", "published_at",
        ]
        read_only_fields = [
            "id", "size_bytes", "checksum_sha256", "scan_status",
            "status", "uploaded_by_email", "downloaded", "completed", "created_at", "published_at",
        ]
        extra_kwargs = {"file": {"write_only": True}}

    def get_download_url(self, obj):
        if obj.status != "published":
            return None
        request = self.context.get("request")
        if request and not request.user.is_editor:
            # A draft's storage key still resolves, but only editors ever
            # get a URL for a non-published file.
            pass
        return obj.file.url if obj.file else None

    def get_downloaded(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return FileProgress.objects.filter(
            user=request.user, file=obj, downloaded_at__isnull=False
        ).exists()

    def get_completed(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return FileProgress.objects.filter(
            user=request.user, file=obj, completed_at__isnull=False
        ).exists()


class TrackSerializer(serializers.ModelSerializer):
    file_count = serializers.IntegerField(source="files.count", read_only=True)
    # Real numbers behind the portal's "N of M downloaded" progress —
    # sourced from FileProgress, not a fake per-track counter. Both scoped
    # to published files only, since a draft was never downloadable.
    published_count = serializers.SerializerMethodField()
    downloaded_count = serializers.SerializerMethodField()
    # Required-reading progress: how many published must-read files this user
    # can see, and how many of those they've downloaded. Drives the "X of Y"
    # progress panel.
    must_read_count = serializers.SerializerMethodField()
    must_read_downloaded_count = serializers.SerializerMethodField()
    # Editor-confirmed completion for the requesting user. These — not
    # downloads — drive the progress panel ("X of Y must-read done") and the
    # per-track done/total on the home cards.
    completed_count = serializers.SerializerMethodField()
    must_read_completed_count = serializers.SerializerMethodField()
    # Most-recent publish in the track — backs the "Updated <date>" line on
    # each home card. Null for a track with nothing published yet.
    updated_at = serializers.SerializerMethodField()

    class Meta:
        model = Track
        fields = [
            "id", "slug", "title", "description", "sort_order",
            "file_count", "published_count", "downloaded_count",
            "must_read_count", "must_read_downloaded_count",
            "completed_count", "must_read_completed_count", "updated_at",
        ]

    def _completed_for_user(self, files):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return 0
        return FileProgress.objects.filter(
            user=request.user, file__in=files, completed_at__isnull=False,
        ).count()

    def get_completed_count(self, obj):
        return self._completed_for_user(self._visible_published(obj))

    def get_must_read_completed_count(self, obj):
        return self._completed_for_user(self._visible_published(obj).filter(must_read=True))

    def _visible_published(self, obj):
        # Published files in this track that the requesting user may see,
        # mirroring FileAssetViewSet.get_queryset's visibility rules so a
        # Student's required-reading total never includes files hidden from
        # them.
        qs = obj.files.filter(status="published")
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return qs.filter(visibility="all")
        if user.is_editor:
            return qs
        site_settings, unlocked = exam_access(request)
        if obj.id == site_settings.exam_track_id and not unlocked:
            return qs.none()  # a locked exam library counts for nothing
        if user.is_technical_or_above:
            return qs.exclude(visibility="editors_only")
        return qs.filter(visibility="all")

    def get_must_read_count(self, obj):
        return self._visible_published(obj).filter(must_read=True).count()

    def get_must_read_downloaded_count(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return 0
        return FileProgress.objects.filter(
            user=request.user,
            file__track=obj,
            file__status="published",
            file__must_read=True,
            downloaded_at__isnull=False,
        ).count()

    def get_updated_at(self, obj):
        latest = (
            obj.files.filter(status="published", published_at__isnull=False)
            .order_by("-published_at")
            .values_list("published_at", flat=True)
            .first()
        )
        return latest.isoformat() if latest else None

    def get_published_count(self, obj):
        return obj.files.filter(status="published").count()

    def get_downloaded_count(self, obj):
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return 0
        return FileProgress.objects.filter(
            user=request.user,
            file__track=obj,
            file__status="published",
            downloaded_at__isnull=False,
        ).count()


class SiteSettingsSerializer(serializers.ModelSerializer):
    # The exam link needs the target track's slug/title for the frontend, plus
    # a server-computed status so "open" doesn't drift with the client clock.
    exam_track_slug = serializers.CharField(source="exam_track.slug", read_only=True, default=None)
    exam_track_title = serializers.CharField(source="exam_track.title", read_only=True, default=None)
    exam_status = serializers.SerializerMethodField()
    exam_is_open = serializers.SerializerMethodField()
    # For the requesting user: can they open the exam library now, and how far
    # along is the required reading that unlocks it.
    exam_unlocked = serializers.SerializerMethodField()
    required_completed = serializers.SerializerMethodField()
    required_total = serializers.SerializerMethodField()

    class Meta:
        model = SiteSettings
        fields = [
            "exam_opens_at", "exam_closes_at", "exam_track",
            "exam_track_slug", "exam_track_title", "exam_status", "exam_is_open",
            "exam_unlocked", "required_completed", "required_total",
        ]

    def _user(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return user if user and user.is_authenticated else None

    def _reading(self, obj):
        if not hasattr(self, "_reading_cache"):
            user = self._user()
            self._reading_cache = required_reading(user, obj) if user else (0, 0)
        return self._reading_cache

    def get_exam_status(self, obj):
        return obj.exam_status()

    def get_exam_unlocked(self, obj):
        user = self._user()
        if not user:
            return False
        if user.is_editor:
            return True
        done, total = self._reading(obj)
        return obj.exam_status() == "open" and done == total

    def get_required_completed(self, obj):
        return self._reading(obj)[0]

    def get_required_total(self, obj):
        return self._reading(obj)[1]

    def get_exam_is_open(self, obj):
        return self.get_exam_status(obj) == "open"

    def validate(self, attrs):
        opens = attrs.get("exam_opens_at", getattr(self.instance, "exam_opens_at", None))
        closes = attrs.get("exam_closes_at", getattr(self.instance, "exam_closes_at", None))
        if opens and closes and closes < opens:
            raise serializers.ValidationError("The close date must be on or after the open date.")
        return attrs
