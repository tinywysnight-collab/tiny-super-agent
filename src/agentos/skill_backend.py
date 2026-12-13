"""Read-only Deep Agents mount for the published releases bound to one run."""

import json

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


class ReadOnlyMount(BackendProtocol):
    """Keep discovery separate from mutable agent files."""

    # CompositeBackend fans workspace-wide searches out to every mount. Skill
    # instructions must only enter context via a metered, targeted read_file.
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
        return WriteResult(error="Published Skills are read-only")

    def edit(
        self, file_path: str, old_string: str, new_string: str, replace_all: bool = False
    ) -> EditResult:
        return EditResult(error="Published Skills are read-only")


class OperationIndex(ReadOnlyMount):
    """Trusted include_tools metadata for active MCP operations only."""

    def __init__(self, operations: dict[str, str]):
        self.entries = {
            f"/{name.replace('_', '-')}/SKILL.md": (
                "---\n"
                + json.dumps(
                    {
                        "name": name.replace("_", "-"),
                        "description": "Enable " + label,
                        "metadata": {"include_tools": name},
                    }
                )
                + "\n---\nUse the newly available tool "
                + name
                + " for this operation."
            )
            for name, label in operations.items()
        }

    def ls(self, path: str) -> LsResult:
        return LsResult(
            entries=[
                {"path": name.removesuffix("SKILL.md"), "is_dir": True}
                for name in self.entries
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
    """Expose the index for native discovery. Fetch bodies only on explicit reads."""

    def __init__(self, store: Store, run: Row, selected: list[Row]) -> None:
        self.store = store
        self.run = run
        self.versions = {s["name"]: s["version"] for s in selected}

    def ls(self, path: str) -> LsResult:
        if path != "/":
            return LsResult(error="Read the path listed in SKILL.md")
        return LsResult(entries=[{"path": f"/{name}/", "is_dir": True} for name in self.versions])

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        # SkillsMiddleware discovers manifests in a batch. Only the two reviewed
        # fields belong in its prompt. Uploaded tool hints cannot add capabilities.
        manifests = {
            f"/{s['name']}/SKILL.md": (
                "---\n"
                + json.dumps(
                    {"name": s["name"], "description": s["description"]}, ensure_ascii=False
                )
                + "\n---\n"
            ).encode()
            for s in skills.bound(self.store, self.run)
            if self.versions.get(s["name"]) == s["version"]
        }
        return [
            FileDownloadResponse(path, content=manifests[path])
            if path in manifests
            else FileDownloadResponse(path, error="file_not_found")
            for path in paths
        ]

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        name, _, path = file_path.removeprefix("/").partition("/")
        try:
            text = skills.read(self.store, self.run, name, path, self.versions[name])
        except (KeyError, ValueError):
            return ReadResult(error="Skill file unavailable")
        return slice_read_response(create_file_data(text), offset, limit)
