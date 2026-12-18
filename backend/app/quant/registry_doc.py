"""Render the capability registry document from the registry itself.

Only two sections are generated: the summary counts and the entry tables. The
reading guide, the checklist mapping and the notes are written by hand, because
they are judgement, not data. Everything generated here is derived from
``app.quant.registry``, so the document cannot claim a status the code does not
carry.
"""

from app.quant.registry import CAPABILITIES, Capability, Status

SUMMARY_HEADING = "## Summary"
ENTRIES_HEADING = "## Entries"


def _replace_section(document: str, heading: str, body: str) -> str:
    start = document.index(heading)
    following = document.find("\n## ", start + len(heading))
    end = len(document) if following == -1 else following + 1
    return document[:start] + heading + "\n\n" + body.strip("\n") + "\n\n" + document[end:]


def render_summary(capabilities: tuple[Capability, ...] = CAPABILITIES) -> str:
    by_status: dict[Status, int] = dict.fromkeys(Status, 0)
    by_group: dict[str, int] = {}
    for capability in capabilities:
        by_status[capability.status] += 1
        by_group[capability.group] = by_group.get(capability.group, 0) + 1

    lines = [
        f"Total capabilities: **{len(capabilities)}**",
        "",
        "| Status | Count |",
        "| --- | --- |",
    ]
    lines += [f"| `{status.value}` | {count} |" for status, count in by_status.items() if count]
    lines += ["", "| Group | Count |", "| --- | --- |"]
    lines += [f"| {group} | {by_group[group]} |" for group in sorted(by_group)]
    return "\n".join(lines)


def render_entries(capabilities: tuple[Capability, ...] = CAPABILITIES) -> str:
    groups = sorted({capability.group for capability in capabilities})
    blocks: list[str] = []
    for group in groups:
        rows = [
            "| Key | Capability | Status | Implementation | Evidence | Data requirement |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for capability in capabilities:
            if capability.group != group:
                continue
            rows.append(
                f"| `{capability.key}` | {capability.title} | `{capability.status.value}` | "
                f"`{capability.implementation}` | `{capability.evidence}` | "
                f"{capability.data_requirement} |"
            )
        blocks.append(f"### {group}\n\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def render(document: str, capabilities: tuple[Capability, ...] = CAPABILITIES) -> str:
    """Return ``document`` with the generated sections replaced."""

    rendered = _replace_section(document, SUMMARY_HEADING, render_summary(capabilities))
    return _replace_section(rendered, ENTRIES_HEADING, render_entries(capabilities))
