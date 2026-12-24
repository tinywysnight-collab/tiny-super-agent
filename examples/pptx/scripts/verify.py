"""Check a PPTX and render its PDF, extracted text and slide PNGs for review."""

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from pptx import Presentation
from pptx.exc import PackageNotFoundError


def inspect(path: Path) -> int:
    with ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f"Damaged ZIP entry {bad}")
    deck = Presentation(path)
    if not deck.slides:
        raise ValueError("The deck has no slides")
    errors = []
    for number, slide in enumerate(deck.slides, 1):
        for shape in slide.shapes:
            x, y, w, h = shape.left, shape.top, shape.width, shape.height
            if None in (x, y, w, h):
                continue
            if x < 0 or y < 0 or x + w > deck.slide_width or y + h > deck.slide_height:
                errors.append(f"Slide {number}, {shape.name} extends past the canvas")
    if errors:
        raise ValueError("\n".join(errors))
    return len(deck.slides)


def run(*args: str | Path, **env: str) -> str:
    proc = subprocess.run(
        args,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "LC_ALL": "C.UTF-8", **env},
    )
    if proc.returncode:
        raise ValueError(
            f"{args[0]} failed ({proc.returncode}) {(proc.stderr or proc.stdout)[-600:]}"
        )
    return proc.stdout


def render(path: Path, dest: Path, count: int, expected: list[str]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp).resolve()
        result = work / "output"
        result.mkdir()
        # Give only the Linux renderer a fallback. Leave the editable Office file intact.
        fonts = {}
        if Path("/etc/fonts/fonts.conf").is_file():
            config = work / "fonts.conf"
            config.write_text(
                """<fontconfig>
  <include>/etc/fonts/fonts.conf</include>
  <alias binding="strong">
    <family>Microsoft YaHei</family>
    <accept><family>Noto Sans CJK SC</family></accept>
  </alias>
</fontconfig>""",
                encoding="utf-8",
            )
            fonts["FONTCONFIG_FILE"] = str(config)
        message = run(
            "libreoffice",
            "--headless",
            "--norestore",
            "-env:UserInstallation=" + (work / "profile").as_uri(),
            "--convert-to",
            "pdf:impress_pdf_Export",
            "--outdir",
            result,
            path,
            **fonts,
        )
        pdf = result / (path.stem + ".pdf")
        if not pdf.is_file() or not pdf.stat().st_size:
            raise ValueError(f"No PDF produced. {message[-300:]}")
        pages = re.search(r"^Pages:\s+(\d+)", run("pdfinfo", pdf), re.MULTILINE)
        if not pages or int(pages[1]) != count:
            raise ValueError(f"Rendered page count differs from {count}. Check for hidden slides.")
        text = run("pdftotext", "-enc", "UTF-8", "-layout", pdf, "-")
        (result / "rendered.txt").write_text(text, encoding="utf-8")
        compact = ["".join(page.split()) for page in text.split("\f")]
        for item in expected:
            if not item.strip() or not any("".join(item.split()) in page for page in compact):
                raise ValueError(f"Expected text missing from rendered PDF: {item!r}")
        run("pdftoppm", "-png", "-scale-to", "1440", pdf, result / "slide")
        images = list(result.glob("slide-*.png"))
        if len(images) != count or any(not png.stat().st_size for png in images):
            raise ValueError("Incomplete slide previews")
        result.rename(dest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pptx", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="New review directory")
    parser.add_argument("--pages", type=int, help="Required slide count, including the cover")
    parser.add_argument(
        "--expect", action="append", default=[], help="Required rendered text, repeatable"
    )
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Use a new review directory to avoid mixing revisions")
    try:
        path = args.pptx.resolve(strict=True)
        if path.suffix.lower() != ".pptx":
            raise ValueError("Supply a .pptx file")
        count = inspect(path)
        if args.pages is not None and args.pages != count:
            raise ValueError(f"Expected {args.pages} slides, found {count}")
        render(path, args.out, count, args.expect)
    except (
        OSError,
        BadZipFile,
        SyntaxError,
        PackageNotFoundError,
        ValueError,
        KeyError,
        subprocess.TimeoutExpired,
    ) as exc:
        parser.error(str(exc))
    print(f"Checked {count} slides. Review the PNGs in {args.out} for layout and font issues.")


if __name__ == "__main__":
    main()
