"""Who may see what, shared by the file API, the track counts and the settings.

The certification-exam library (SiteSettings.exam_track) opens to a learner
only when BOTH hold:
  * the exam window an Editor set is open, and
  * an Editor has marked every must-read item the learner can see as
    completed -- not counting must-read items in the exam library itself.
Editors always have access.
"""

from .models import FileAsset, FileProgress, SiteSettings


def visible_published_for(user):
    """Published files the given user may see by role (draft/visibility rules),
    for any user -- so an Editor can work with a learner's view of the content."""
    qs = FileAsset.objects.filter(status="published").select_related("track")
    if user.is_editor:
        return qs
    if user.is_technical_or_above:
        return qs.exclude(visibility="editors_only")
    return qs.filter(visibility="all")


def required_reading(user, site_settings=None):
    """(completed, total) must-read items for this user, outside the exam library."""
    site_settings = site_settings or SiteSettings.load()
    files = visible_published_for(user).filter(must_read=True)
    if site_settings.exam_track_id:
        files = files.exclude(track_id=site_settings.exam_track_id)
    total = files.count()
    done = FileProgress.objects.filter(
        user=user, file__in=files, completed_at__isnull=False,
    ).count()
    return done, total


def exam_unlocked(user, site_settings=None):
    site_settings = site_settings or SiteSettings.load()
    if user.is_editor:
        return True
    if site_settings.exam_status() != "open":
        return False
    done, total = required_reading(user, site_settings)
    return done == total


def exam_access(request):
    """(site_settings, unlocked) for the requesting user, computed once per request
    -- the track list asks for every track, so this must not repeat the queries."""
    cached = getattr(request, "_exam_access", None)
    if cached is None:
        site_settings = SiteSettings.load()
        user = getattr(request, "user", None)
        unlocked = bool(user and user.is_authenticated and exam_unlocked(user, site_settings))
        cached = (site_settings, unlocked)
        request._exam_access = cached
    return cached
