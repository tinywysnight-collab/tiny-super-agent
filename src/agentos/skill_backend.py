"""Read-only Deep Agents mounts for published skill releases and lazy MCP catalogs."""

import json
import re

from deepagents.backends import BackendProtocol
from deepagents.backends.protocol import (
    EditResult,
    FileDownloadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.backends.utils import create_file_data, slice_read_response

from . import skills
from .store import Row, Store


def operation_slug(wire_tool_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", wire_tool_name.lower()).strip("-") or "op"


class ReadOnlyMount(BackendProtocol):
    """Keep read-only discovery mounts isolated from mutable virtual files."""

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
    ) -> GrepResult:
        return GrepResult(matches=[])

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        return GlobResult(matches=[])

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error="Published Skills and MCP catalogs are read-only")

    def edit(
        self, file_path: str, old_string: str, new_string: str, replace_all: bool = False
    ) -> EditResult:
        return EditResult(error="Published Skills and MCP catalogs are read-only")


class OperationIndex(ReadOnlyMount):
    """Trusted include_tools manifests for deferred MCP operations (>= 8 tools)."""

    def __init__(self, operations: dict[str, str]) -> None:
        self.entries = {
            f"/{operation_slug(name)}/SKILL.md": (
                "---\n"
                + json.dumps(
                    {
                        "name": operation_slug(name),
                        "description": "Enable " + label[:900],
                        "metadata": {"include_tools": name},
                    },
                    ensure_ascii=False,
                )
                + "\n---\nUse the newly available tool `"
                + name
                + "` for this operation."
            )
            for name, label in operations.items()
        }

    def ls(self, path: str) -> LsResult:
        return LsResult(
            entries=[
                {"path": entry.removesuffix("SKILL.md"), "is_dir": True}
                for entry in self.entries
                if path == "/"
            ]
        )

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return [
            FileDownloadResponse(path, content=self.entries[path].encode())
            if path in self.entries
            else FileDownloadResponse(path, error="file_not_found")
            for path in paths
        ]

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        if file_path not in self.entries:
            return ReadResult(error="Operation unavailable")
        return slice_read_response(create_file_data(self.entries[file_path]), offset, limit)


class SkillBackend(ReadOnlyMount):
    """Expose skill frontmatter for native discovery and fetch file bodies on read_file."""

    def __init__(self, store: Store, run: Row, selected: list[Row]) -> None:
        self.store = store
        self.run = run
        self.versions = {s["name"]: int(s["version"]) for s in selected}

    def ls(self, path: str) -> LsResult:
        if path != "/":
            return LsResult(error="Read the path listed in SKILL.md")
        return LsResult(entries=[{"path": f"/{name}/", "is_dir": True} for name in self.versions])

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        manifests = {
            f"/{s['name']}/SKILL.md": (
                "---\n"
                + json.dumps(
                    {"name": s["name"], "description": s["description"]}, ensure_ascii=False
                )
                + "\n---\n"
            ).encode()
            for s in skills.bound(self.store, self.run)
            if self.versions.get(s["name"]) == int(s["version"])
        }
        return [
            FileDownloadResponse(path, content=manifests[path])
            if path in manifests
            else FileDownloadResponse(path, error="file_not_found")
            for path in paths
        ]

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        name, _, path = file_path.removeprefix("/").partition("/")
        if not path:
            path = "SKILL.md"
        try:
            text = skills.read(self.store, self.run, name, path, self.versions[name])
        except (KeyError, ValueError):
            return ReadResult(error="Skill file unavailable")
        return slice_read_response(create_file_data(text), offset, limit)
