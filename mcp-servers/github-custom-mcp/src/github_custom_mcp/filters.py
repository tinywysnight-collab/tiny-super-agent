"""Language detection, alias normalization, and directory-boundary path filtering."""

import posixpath
from collections.abc import Sequence

_BASENAME_LANGUAGES: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "gnumakefile": "makefile",
    "cmakelists.txt": "cmake",
    "build": "starlark",
    "build.bazel": "starlark",
    "workspace": "starlark",
    "workspace.bazel": "starlark",
}

_EXT_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".scala": "scala",
    ".sql": "sql",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".jsonc": "json",
    ".toml": "toml",
    ".md": "markdown",
    ".mdx": "markdown",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "css",
    ".less": "css",
    ".proto": "protobuf",
    ".tf": "terraform",
    ".tfvars": "terraform",
    ".graphql": "graphql",
    ".gql": "graphql",
    ".xml": "xml",
    ".vue": "vue",
    ".svelte": "svelte",
}

_LANGUAGE_ALIASES: dict[str, str] = {
    "py": "python",
    "python3": "python",
    "ts": "typescript",
    "tsx": "typescript",
    "js": "javascript",
    "jsx": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "golang": "go",
    "rs": "rust",
    "kt": "kotlin",
    "c++": "cpp",
    "cc": "cpp",
    "cxx": "cpp",
    "hpp": "cpp",
    "cs": "csharp",
    "c#": "csharp",
    "rb": "ruby",
    "sh": "shell",
    "bash": "shell",
    "zsh": "shell",
    "yml": "yaml",
    "md": "markdown",
    "mdx": "markdown",
    "htm": "html",
    "scss": "css",
    "less": "css",
    "proto": "protobuf",
    "tf": "terraform",
    "hcl": "terraform",
    "gql": "graphql",
    "docker": "dockerfile",
    "make": "makefile",
}


def normalize_prefix(prefix: str) -> str:
    cleaned = prefix.strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.strip("/")
    return cleaned


def matches_prefix(path: str, prefix: str) -> bool:
    norm_path = normalize_prefix(path)
    norm_prefix = normalize_prefix(prefix)
    if not norm_prefix:
        return True
    return norm_path == norm_prefix or norm_path.startswith(norm_prefix + "/")


def normalize_language(language: str) -> str:
    cleaned = language.strip().lower().lstrip(".")
    return _LANGUAGE_ALIASES.get(cleaned, cleaned)


def detect_language(path: str) -> str | None:
    norm_path = normalize_prefix(path)
    base = posixpath.basename(norm_path).lower()
    if base in _BASENAME_LANGUAGES:
        return _BASENAME_LANGUAGES[base]
    if base.startswith("dockerfile."):
        return "dockerfile"
    _, ext = posixpath.splitext(base)
    return _EXT_LANGUAGES.get(ext)


def normalize_filter_list(values: Sequence[str] | None, *, is_lang: bool = False) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    for item in values:
        val = normalize_language(item) if is_lang else normalize_prefix(item)
        if val and val not in result:
            result.append(val)
    return sorted(result)


def path_matches_filters(
    path: str,
    *,
    languages: Sequence[str] | None = None,
    path_prefixes: Sequence[str] | None = None,
    exclude_prefixes: Sequence[str] | None = None,
    files: Sequence[str] | None = None,
) -> bool:
    norm_path = normalize_prefix(path)
    if exclude_prefixes:
        for ex in exclude_prefixes:
            norm_ex = normalize_prefix(ex)
            if norm_ex and matches_prefix(norm_path, norm_ex):
                return False
    if files:
        allowed_files = {normalize_prefix(f) for f in files if normalize_prefix(f)}
        if norm_path not in allowed_files:
            return False
    if path_prefixes:
        inc = [normalize_prefix(p) for p in path_prefixes if normalize_prefix(p)]
        if inc and not any(matches_prefix(norm_path, p) for p in inc):
            return False
    if languages:
        allowed_langs = {normalize_language(lang) for lang in languages if lang.strip()}
        if allowed_langs:
            detected = detect_language(norm_path)
            if detected is None or detected not in allowed_langs:
                return False
    return True
