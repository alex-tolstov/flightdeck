"""Safe local artifact resolution and directive formatting helpers (ADR 018)."""

from __future__ import annotations

import html
import mimetypes
import os
from pathlib import Path

from flightdeck.models import ArtifactRef, Directive, DirectiveKind, Run

ALLOWED_EXTENSIONS = frozenset(
    {
        ".html",
        ".htm",
        ".md",
        ".markdown",
        ".txt",
        ".json",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".pdf",
        ".log",
    }
)


class ArtifactAccessError(Exception):
    """Raised when a requested artifact cannot be safely served."""

    def __init__(self, detail: str, status_code: int = 403) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def resolve_artifact_path(
    artifact: ArtifactRef,
    run: Run,
    extra_roots: list[str],
) -> tuple[Path, str]:
    """Validate and resolve a registered local artifact file path.

    Only files explicitly registered on a stored Run, with an allowlisted
    extension, residing inside either the run's ``cwd`` or ``extra_roots`` are
    permitted. Symlinks are resolved before checking containment.
    """
    if artifact.kind != "file":
        raise ArtifactAccessError("artifact is not a local file", status_code=400)

    raw = Path(os.path.expanduser(artifact.target))
    if not raw.is_absolute():
        if not run.cwd:
            raise ArtifactAccessError("relative artifact path without run cwd", status_code=400)
        raw = Path(os.path.expanduser(run.cwd)) / raw

    try:
        resolved = raw.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ArtifactAccessError("artifact file not found", status_code=404) from exc
    except OSError as exc:
        raise ArtifactAccessError(f"cannot access artifact: {exc}", status_code=403) from exc

    if not resolved.is_file():
        raise ArtifactAccessError("artifact target is not a regular file", status_code=403)

    ext = resolved.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ArtifactAccessError(f"extension {ext!r} is not allowed", status_code=403)

    roots: list[Path] = []
    if run.cwd:
        roots.append(Path(os.path.expanduser(run.cwd)).resolve())
    for root in extra_roots:
        if root:
            roots.append(Path(os.path.expanduser(root)).resolve())

    if not any(resolved.is_relative_to(root) for root in roots):
        raise ArtifactAccessError("artifact path is outside allowed roots", status_code=403)

    media_type = artifact.media_type
    if not media_type:
        if ext in (".md", ".markdown"):
            media_type = "text/markdown"
        elif ext in (".html", ".htm"):
            media_type = "text/html"
        elif ext == ".log":
            media_type = "text/plain"
        else:
            media_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"

    return resolved, media_type


def render_markdown_html(title: str, content: str) -> str:
    """Wrap a Markdown artifact in a clean dark-cockpit HTML page for browser tabs."""
    escaped_title = html.escape(title)
    escaped_body = html.escape(content)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{escaped_title} — Flightdeck Artifact</title>
  <style>
    body {{
      margin: 0; padding: 24px; background: #0B0E12; color: #E6EAF0;
      font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      line-height: 1.6;
    }}
    .wrap {{
      max-width: 960px; margin: 0 auto; background: #12161C;
      border: 1px solid #1F2630; border-radius: 10px; padding: 20px 24px;
    }}
    .head {{
      font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 12px;
      color: #8A94A3; text-transform: uppercase; letter-spacing: 0.08em;
      padding-bottom: 12px; margin-bottom: 16px; border-bottom: 1px solid #1F2630;
    }}
    pre {{
      margin: 0; white-space: pre-wrap; word-break: break-word;
      font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 13px;
      color: #D5DDE8;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="head">Flightdeck Artifact · {escaped_title}</div>
    <pre>{escaped_body}</pre>
  </div>
</body>
</html>"""


def format_directives_for_agent(directives: list[Directive]) -> str:
    """Format claimed Hub->Agent directives into a concise context message."""
    lines: list[str] = []
    for d in directives:
        if d.kind == DirectiveKind.request_status:
            lines.append(
                "[Flightdeck] The user requested a status update. Call report_progress "
                "with a concise 3-6 word `title` summarizing the current session goal, "
                "top-level `phases`, distinct current-phase `checklist` steps (do not "
                "repeat `phases`), realistic `eta_minutes` (or omit if unsure), and blockers."
            )
        elif d.kind == DirectiveKind.reply:
            ref = f" (dialog {d.dialog_id})" if d.dialog_id else ""
            lines.append(f"[Flightdeck] User replied{ref}: {d.text}")
        else:
            lines.append(f"[Flightdeck] User note: {d.text}")
    return "\n".join(lines)
