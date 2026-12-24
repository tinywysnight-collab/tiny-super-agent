#!/bin/sh
# Run inside a disposable sandbox after installing the Skill's requirements.
set -eu
cd "${1:-/skills/main/pptx}"
libreoffice --version
fc-match -f '%{family}\n' 'Noto Sans CJK SC' | grep -F 'Noto Sans CJK SC'
python scripts/generate.py --help
python scripts/verify.py --help

work=$(mktemp -d)
cat > "$work/brief.json" <<'JSON'
{
  "slides": [
    {"title": "测试演示", "subtitle": "检查中文字体", "kicker": "QUALITY"},
    {"title": "文件生命周期", "points": [
      ["保留", "项目随工作区保留。"], ["销毁", "临时进程随实例退出。"]
    ]},
    {"title": "安装时间", "chart": {
      "unit": "秒", "labels": ["内存", "磁盘"], "values": [29.64, 29.73]
    }}
  ]
}
JSON
deck="$work/test.pptx"
python scripts/generate.py "$work/brief.json" -o "$deck"
python scripts/verify.py "$deck" --out "$work/proof" --pages 3 --expect '测试演示' --expect '29.73'
test -s "$work/proof/test.pdf"
test -s "$work/proof/slide-3.png"
pdffonts "$work/proof/test.pdf" | awk '
    NR > 2 {
        if ($1 !~ /NotoSansCJKsc-/ || $(NF-4) != "yes" || $(NF-3) != "yes") exit 1
        if ($1 ~ /-Regular$/) regular = 1
        if ($1 ~ /-Bold$/) bold = 1
    }
    END { if (!regular || !bold) exit 1 }
'
python - "$work" <<'PY'
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from pptx import Presentation

work = Path(sys.argv[1])
with ZipFile(work / "test.pptx") as archive:
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
          "c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
    styles = []
    for i in range(1, 4):
        slide = ET.fromstring(archive.read(f"ppt/slides/slide{i}.xml"))
        runs = slide.findall(".//a:r", ns)
        assert runs
        styles.extend(run.find("a:rPr", ns) for run in runs)
    chart_xml = ET.fromstring(archive.read("ppt/charts/chart1.xml"))
    for element in ("catAx", "valAx", "dLbls"):
        styles.append(chart_xml.find(f".//c:{element}/c:txPr/a:p/a:pPr/a:defRPr", ns))
    for style in styles:
        assert style is not None
        for face in ("latin", "ea"):
            font = style.find("a:" + face, ns)
            assert font is not None and font.get("typeface") == "Microsoft YaHei", ET.tostring(style)
deck = Presentation(work / "test.pptx")
assert len(deck.slides) == 3
assert any("测试演示" in shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
chart = next(shape.chart for shape in deck.slides[2].shapes if shape.has_chart)
assert list(chart.series[0].values) == [29.64, 29.73]
deck.slides[0].shapes[-1].left = deck.slide_width
deck.save(work / "bad.pptx")
(work / "truncated.pptx").write_bytes((work / "test.pptx").read_bytes()[:100])
PY

reject() {
    expected=$1
    shift
    if "$@" > "$work/error.log" 2>&1; then
        echo "Unexpected success with $*" >&2
        exit 1
    fi
    grep -F "$expected" "$work/error.log" || { cat "$work/error.log" >&2; exit 1; }
}
reject 'File exists' python scripts/generate.py "$work/brief.json" -o "$deck"
reject 'Expected 4 slides' python scripts/verify.py "$deck" --out "$work/wrong" --pages 4
reject 'extends past' python scripts/verify.py "$work/bad.pptx" --out "$work/invalid"
reject 'not a zip file' python scripts/verify.py "$work/truncated.pptx" --out "$work/partial"
reject 'Expected text missing' python scripts/verify.py "$deck" --out "$work/missing" --expect 'missing-123'
test ! -e "$work/missing"
echo "PPTX checks passed in $work"
