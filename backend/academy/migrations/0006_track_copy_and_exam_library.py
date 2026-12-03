"""Approved content changes (Roee's review), applied to existing deployments.

* Track titles/descriptions: only these fields change, matched by slug -- no
  file, progress or setting is touched.
* The dedicated Certification Exam library (#5) only ever got created by
  seed_demo, so deployments seeded before it never had it. Create it, and if
  the exam link still points at the study guide (or nowhere), point it there.
Fresh, empty databases (no tracks yet) are left alone; seed_demo builds those.
"""

from django.db import migrations

TRACK_COPY = {
    "slide-decks": {"description": "Training modules for the operational training sessions"},
    "lab-guides": {"description": "Hands-on Training Materials"},
    "prompt-playbook": {"description": "Best practice guides for Wisery's users"},
    "sample-datasets": {"description": "Training dedicated sample data sets"},
    "admin-guide": {"title": "Troubleshooting Guide", "description": "FAQs and system troubleshooting"},
    "study-guide": {"description": "Focused review aligned to the certification and sanity process"},
}


def forwards(apps, schema_editor):
    Track = apps.get_model("academy", "Track")
    SiteSettings = apps.get_model("academy", "SiteSettings")

    for slug, fields in TRACK_COPY.items():
        Track.objects.filter(slug=slug).update(**fields)

    if not Track.objects.exists():
        return
    exam, _ = Track.objects.get_or_create(
        slug="certification-exam",
        defaults={
            "title": "Certification Exam",
            "description": "The certification exam and everything you need on exam day.",
            "sort_order": 8,
        },
    )
    site = SiteSettings.objects.filter(pk=1).select_related("exam_track").first()
    if site and (site.exam_track is None or site.exam_track.slug == "study-guide"):
        site.exam_track = exam
        site.save(update_fields=["exam_track"])


class Migration(migrations.Migration):

    dependencies = [
        ("academy", "0005_fileprogress_completed"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
