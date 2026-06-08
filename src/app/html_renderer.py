"""Self-contained HTML rendering for ``GET /v1/transcript?format=html``.

This is the *URL-bar* surface: paste a transcript URL (with ``?token=``) into
a browser and get a readable, mobile-first page with an optional LLM summary
above the transcript. Distinct from the browse-and-manage web UI served at
``/``.

Design constraints (per the format=html spec):

- **Pure functions, no I/O.** Callers fetch the transcript/summary; the
  renderer only formats. This keeps it trivially unit-testable.
- **Inline CSS, no JavaScript.** The page must work with JS disabled and in
  the most minimal browsers. The queued page auto-advances via a
  ``<meta http-equiv="refresh">`` tag rather than polling JS.
- **Escape everything.** Snippet text, summary prose, speaker labels and
  timestamp labels are all model/LLM-derived and must be HTML-escaped to
  prevent injection into the page.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from app.deep_links import compute_deep_link

if TYPE_CHECKING:  # avoid import cycles / heavy imports at module load
    from app.schemas import TranscriptResponse
    from app.tasks.summarize import SummaryResult

__all__ = ["render_queued_html", "render_transcript_html"]


_BASE_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.55;
  color: #1a1a1a;
  background: #fafafa;
}
.wrap { max-width: 760px; margin: 0 auto; padding: 1rem 1.1rem 4rem; }
header { padding: 0.5rem 0 1rem; border-bottom: 1px solid #e3e3e3; }
h1 { font-size: 1.15rem; margin: 0 0 0.25rem; word-break: break-word; }
.meta { font-size: 0.82rem; color: #666; }
.meta a { color: #1a6fdf; text-decoration: none; }
section.summary {
  background: #fff;
  border: 1px solid #e3e3e3;
  border-radius: 10px;
  padding: 0.9rem 1rem;
  margin: 1.1rem 0;
}
section.summary h2 { font-size: 0.95rem; margin: 0 0 0.5rem; color: #444; }
section.summary h2 { text-transform: uppercase; letter-spacing: 0.04em; }
section.summary p { margin: 0 0 0.6rem; }
ul.timestamps { list-style: none; margin: 0.4rem 0 0; padding: 0; }
ul.timestamps li { margin: 0.15rem 0; }
a.ts {
  display: inline-block;
  min-width: 4.2em;
  font-variant-numeric: tabular-nums;
  color: #1a6fdf;
  text-decoration: none;
  font-weight: 600;
}
ol.transcript { list-style: none; margin: 1.2rem 0 0; padding: 0; }
ol.transcript li { display: flex; gap: 0.6rem; padding: 0.18rem 0; align-items: baseline; }
.spk { font-weight: 600; color: #8a2be2; white-space: nowrap; }
.txt { flex: 1; }
@media (max-width: 480px) {
  ol.transcript li { flex-wrap: wrap; gap: 0.25rem 0.6rem; }
  .txt { flex-basis: 100%; }
}
.queued { text-align: center; padding: 3rem 1rem; }
.spinner {
  width: 2.2rem; height: 2.2rem; margin: 0 auto 1.2rem;
  border: 3px solid #d4d4d4; border-top-color: #1a6fdf; border-radius: 50%;
}
@media (prefers-color-scheme: dark) {
  body { color: #e8e8e8; background: #131313; }
  header { border-bottom-color: #2c2c2c; }
  .meta { color: #9a9a9a; }
  section.summary { background: #1c1c1c; border-color: #2c2c2c; }
  section.summary h2 { color: #bbb; }
}
""".strip()


def _format_timestamp(seconds: float) -> str:
    """Format ``seconds`` as ``M:SS`` (under an hour) or ``H:MM:SS``.

    Floors to whole seconds to match the deep-link convention (a snippet at
    49.9s links to ``t=49``), so the displayed time and the link target agree.
    """
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _esc(value: str) -> str:
    """HTML-escape including quotes (safe for both text and attribute context)."""
    return html.escape(value, quote=True)


def _summary_section(summary: SummaryResult, video_id: str) -> str:
    """Render the optional summary block placed above the transcript."""
    # Split prose into paragraphs on blank lines; escape each. Single newlines
    # inside a paragraph become <br> so the LLM's soft line breaks survive.
    paragraphs = [p.strip() for p in summary.summary.split("\n\n") if p.strip()]
    prose = "".join(
        "<p>" + _esc(p).replace("\n", "<br>") + "</p>" for p in paragraphs
    ) or "<p></p>"

    timestamps_html = ""
    if summary.key_timestamps:
        parts = []
        for kt in summary.key_timestamps:
            href = _esc(compute_deep_link(video_id, kt.t))
            ts = _esc(_format_timestamp(kt.t))
            label = _esc(kt.label)
            parts.append(f'<li><a class="ts" href="{href}">{ts}</a> {label}</li>')
        items = "".join(parts)
        timestamps_html = f'<ul class="timestamps">{items}</ul>'

    return (
        '<section class="summary">'
        "<h2>Summary</h2>"
        f"{prose}"
        f"{timestamps_html}"
        "</section>"
    )


def _transcript_list(transcript: TranscriptResponse) -> str:
    """Render the transcript snippets as a deep-linked, escaped list."""
    rows = []
    for snip in transcript.snippets:
        # Prefer the precomputed deep link; fall back to computing one so the
        # renderer never emits a bare timestamp without a link.
        link = snip.deep_link or compute_deep_link(transcript.video_id, snip.start)
        speaker = f'<span class="spk">{_esc(snip.speaker)}</span>' if snip.speaker else ""
        rows.append(
            "<li>"
            f'<a class="ts" href="{_esc(link)}">{_esc(_format_timestamp(snip.start))}</a>'
            f"{speaker}"
            f'<span class="txt">{_esc(snip.text)}</span>'
            "</li>"
        )
    return '<ol class="transcript">' + "".join(rows) + "</ol>"


def _document(title: str, body: str, *, head_extra: str = "") -> str:
    """Wrap a body fragment in a complete, self-contained HTML document."""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(title)}</title>\n"
        f"{head_extra}"
        f"<style>{_BASE_CSS}</style>\n"
        "</head>\n"
        f'<body><div class="wrap">{body}</div></body>\n'
        "</html>\n"
    )


def render_transcript_html(
    transcript: TranscriptResponse,
    summary: SummaryResult | None = None,
) -> str:
    """Render a full transcript page, with an optional summary block on top."""
    watch_url = f"https://youtu.be/{transcript.video_id}"
    header = (
        "<header>"
        f"<h1>Transcript — {_esc(transcript.video_id)}</h1>"
        '<div class="meta">'
        f"{_esc(transcript.source)} · {_esc(transcript.language)} · "
        f"{transcript.snippet_count} segments · "
        f'<a href="{_esc(watch_url)}">watch on YouTube</a>'
        "</div>"
        "</header>"
    )
    summary_html = _summary_section(summary, transcript.video_id) if summary else ""
    body = header + summary_html + _transcript_list(transcript)
    return _document(f"Transcript — {transcript.video_id}", body)


def render_queued_html(job_id: str, video_id: str, poll_url: str) -> str:
    """Render the 202 "transcription in progress" page.

    Uses a ``<meta http-equiv="refresh">`` so the browser re-requests the same
    transcript URL after a short delay (no JavaScript). Once the Whisper job
    completes, that re-request returns the finished transcript page.
    """
    # Refresh the *current* page (the transcript request) every 6s; when the
    # job finishes the same URL yields the transcript instead of this page.
    head_extra = '<meta http-equiv="refresh" content="6">\n'
    body = (
        '<div class="queued">'
        '<div class="spinner"></div>'
        f"<h1>Transcribing {_esc(video_id)}…</h1>"
        '<div class="meta">'
        "This page refreshes automatically. "
        f'Job <code>{_esc(job_id)}</code> · '
        f'<a href="{_esc(poll_url)}">check status</a>'
        "</div>"
        "</div>"
    )
    return _document(f"Transcribing {video_id}…", body, head_extra=head_extra)
