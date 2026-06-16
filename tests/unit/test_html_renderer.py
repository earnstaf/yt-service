"""Unit tests for app.html_renderer (format=html rendering).

The renderer is pure (no I/O): it takes already-fetched schema/dataclass
objects and returns a self-contained HTML string. Tests assert on structure
(escaping, deep links, timestamp formatting) rather than exact markup so the
CSS/layout can evolve without churning the suite.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.html_renderer import (
    _format_timestamp,
    render_queued_html,
    render_transcript_html,
)
from app.schemas import TranscriptResponse, TranscriptSnippetOut
from app.tasks.summarize import KeyTimestamp, SummaryResult

VIDEO_ID = "OMhKgQmeMhI"


def _snippet(start: float, text: str, *, speaker: str | None = None) -> TranscriptSnippetOut:
    return TranscriptSnippetOut(
        start=start,
        duration=3.0,
        text=text,
        speaker=speaker,
        deep_link=f"https://youtu.be/{VIDEO_ID}?t={int(start)}",
    )


def _transcript(snippets: list[TranscriptSnippetOut]) -> TranscriptResponse:
    return TranscriptResponse(
        video_id=VIDEO_ID,
        source="youtube_captions",
        language="en",
        is_generated=True,
        duration_seconds=120.0,
        snippet_count=len(snippets),
        cached_at=datetime(2026, 6, 8, 12, 0, 0, tzinfo=timezone.utc),
        cache_hit=True,
        chapters=None,
        snippets=snippets,
        full_text=" ".join(s.text for s in snippets),
    )


def _summary(*, text: str, timestamps: list[KeyTimestamp]) -> SummaryResult:
    return SummaryResult(
        video_id=VIDEO_ID,
        style="exec_brief",
        audience="",
        summary=text,
        key_timestamps=timestamps,
        provider_used="anthropic/claude",
        tokens_in=10,
        tokens_out=20,
        cost_usd=Decimal("0.001"),
        cached=True,
    )


def test_render_without_summary_omits_summary_section() -> None:
    html = render_transcript_html(
        _transcript([_snippet(0.0, "Welcome to the keynote")]),
        summary=None,
    )
    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert VIDEO_ID in html
    assert "Welcome to the keynote" in html
    # The snippet deep link is present and clickable.
    assert f"https://youtu.be/{VIDEO_ID}?t=0" in html
    # No summary heading when summary is None.
    assert "Summary" not in html


def test_render_with_summary_includes_prose_and_deeplinked_timestamps() -> None:
    summary = _summary(
        text="The talk covers three pillars of the architecture.",
        timestamps=[
            KeyTimestamp(t=42, label="Pillar one: ingestion"),
            KeyTimestamp(t=3661, label="Pillar two: storage"),
        ],
    )
    html = render_transcript_html(
        _transcript([_snippet(0.0, "Intro"), _snippet(42.0, "Ingestion details")]),
        summary=summary,
    )
    assert "Summary" in html
    assert "The talk covers three pillars of the architecture." in html
    # Each key timestamp renders as a deep link with its formatted time + label.
    assert f"https://youtu.be/{VIDEO_ID}?t=42" in html
    assert f"https://youtu.be/{VIDEO_ID}?t=3661" in html
    assert "Pillar one: ingestion" in html
    assert "Pillar two: storage" in html
    # 42s -> "0:42", 3661s -> "1:01:01" (formatted, not raw seconds).
    assert "0:42" in html
    assert "1:01:01" in html


def test_render_queued_page_has_meta_refresh_and_context() -> None:
    html = render_queued_html(
        job_id="job_abc123",
        video_id=VIDEO_ID,
        poll_url="/v1/jobs/job_abc123",
    )
    assert html.lstrip().startswith("<!DOCTYPE html>")
    # Auto-refresh without JS.
    assert 'http-equiv="refresh"' in html
    assert "job_abc123" in html
    assert VIDEO_ID in html
    assert "/v1/jobs/job_abc123" in html
    # No script tags — strictly no-JS page.
    assert "<script" not in html.lower()


def test_snippet_text_is_html_escaped() -> None:
    malicious = '<script>alert("xss")</script> & "quotes"'
    html = render_transcript_html(
        _transcript([_snippet(0.0, malicious)]),
        summary=None,
    )
    # Raw tag must not survive into the document.
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html
    assert "&amp;" in html


def test_summary_text_and_labels_are_html_escaped() -> None:
    summary = _summary(
        text="Risk: <b>token</b> leakage & misuse",
        timestamps=[KeyTimestamp(t=10, label="<i>danger</i> zone")],
    )
    html = render_transcript_html(_transcript([_snippet(0.0, "x")]), summary=summary)
    assert "<b>token</b>" not in html
    assert "&lt;b&gt;token&lt;/b&gt;" in html
    assert "&lt;i&gt;danger&lt;/i&gt;" in html


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0, "0:00"),
        (5, "0:05"),
        (59, "0:59"),
        (60, "1:00"),
        (599, "9:59"),
        (600, "10:00"),
        (3599, "59:59"),
        (3600, "1:00:00"),
        (3661, "1:01:01"),
        (7325, "2:02:05"),
        (49.9, "0:49"),  # floors, matching deep-link integer-second behavior
    ],
)
def test_format_timestamp_across_hour_boundary(seconds: float, expected: str) -> None:
    assert _format_timestamp(seconds) == expected
