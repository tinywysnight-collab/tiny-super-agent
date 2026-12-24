"""Create an editable 16:9 briefing from a UTF-8 JSON outline."""

import argparse
import json
import math
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.slide import Slide
from pptx.text.text import Font
from pptx.util import Inches, Pt

INK = RGBColor.from_string("102F37")
TEAL = RGBColor.from_string("007467")
MINT = RGBColor.from_string("92E6C6")
PAPER = RGBColor.from_string("FAF9F5")
RULE = RGBColor.from_string("CDDBD7")
FONT = "Microsoft YaHei"


def set_face(font: Font) -> None:
    # python-pptx sets only a:latin. PowerPoint reads a:ea for Chinese text.
    font.name = FONT
    east = OxmlElement("a:ea")
    east.set("typeface", FONT)
    font._rPr.insert_element_before(
        east, "a:cs", "a:sym", "a:hlinkClick", "a:hlinkMouseOver", "a:extLst"
    )


def text(
    slide: Slide,
    value: str,
    x: float,
    y: float,
    width: float,
    height: float,
    size: int,
    color: RGBColor = INK,
    bold: bool = False,
    right: bool = False,
) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty text string")
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height))
    frame = box.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = frame.paragraphs[0]
    p.alignment = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
    run = p.add_run()
    run.text = value.strip()
    set_face(run.font)
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold


def rule(slide: Slide, y: float, color: RGBColor) -> None:
    shape = slide.shapes.add_textbox(Inches(0.78), Inches(y), Inches(11.77), Inches(0.019))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    shape.shadow.inherit = False


def chart(slide: Slide, spec: dict) -> None:
    labels, values, unit = spec["labels"], spec["values"], spec["unit"]
    if not (
        isinstance(labels, list)
        and isinstance(values, list)
        and 1 <= len(labels) == len(values) <= 6
        and all(isinstance(s, str) and s.strip() for s in labels)
        and all(type(n) in (int, float) and math.isfinite(n) for n in values)
    ):
        raise ValueError("A chart needs 1–6 labels and the same number of finite numeric values")
    text(slide, unit, 0.8, 1.92, 11.67, 0.38, 14, TEAL)
    data = CategoryChartData()
    data.categories = labels
    data.add_series(unit, values)
    obj = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(0.72),
        Inches(2.42),
        Inches(11.76),
        Inches(3.87),
        data,
    ).chart
    obj.has_legend = False
    obj.has_title = False
    for axis in (obj.value_axis, obj.category_axis):
        set_face(axis.tick_labels.font)
        axis.tick_labels.font.size = Pt(15)
        axis.tick_labels.font.color.rgb = INK
    if min(values) >= 0:
        obj.value_axis.minimum_scale = 0
    obj.value_axis.has_major_gridlines = False
    obj.series[0].format.fill.solid()
    obj.series[0].format.fill.fore_color.rgb = TEAL
    plot = obj.plots[0]
    plot.gap_width = 85
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.show_value = True
    dl.position = XL_LABEL_POSITION.OUTSIDE_END
    set_face(dl.font)
    dl.font.size = Pt(16)
    dl.font.bold = True
    dl.font.color.rgb = INK


def draw(slide: Slide, spec: dict, index: int, count: int) -> None:
    if not isinstance(spec, dict):
        raise TypeError("Expected a slide object")
    kinds = spec.keys() & {"subtitle", "points", "chart"}
    if len(kinds) != 1:
        raise ValueError("Choose exactly one of subtitle, points or chart")
    cover = "subtitle" in kinds
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = INK if cover else PAPER
    accent = MINT if cover else TEAL
    if "kicker" in spec:
        text(slide, spec["kicker"], 0.8, 0.42, 9.7, 0.4, 14, accent, True)
    text(slide, f"{index:02d}  /  {count:02d}", 10.6, 0.42, 1.9, 0.4, 13, accent, right=True)
    if cover:
        rule(slide, 1.14, TEAL)
        text(slide, spec["title"], 0.76, 2.0, 11.8, 1.98, 46, PAPER, True)
        text(slide, spec["subtitle"], 0.8, 3.98, 11.4, 1.04, 23, MINT)
    else:
        text(slide, spec["title"], 0.77, 0.94, 11.76, 0.87, 32, INK, True)
        if "chart" in kinds:
            chart(slide, spec["chart"])
        else:
            rows = spec["points"]
            if not isinstance(rows, list) or not 1 <= len(rows) <= 4:
                raise ValueError("Use 1–4 [heading, detail] pairs per slide")
            height = 4.46 / len(rows)
            for i, row in enumerate(rows):
                if not isinstance(row, list) or len(row) != 2:
                    raise ValueError("Each point must have a heading and detail")
                y = 2.03 + i * height
                rule(slide, y, RULE)
                text(slide, f"{i + 1:02d}", 0.8, y, 0.8, height, 18, TEAL)
                text(slide, row[0], 1.62, y, 3.1, height, 21, INK, True)
                text(slide, row[1], 4.92, y, 7.55, height, 18)
    if "source" in spec:
        text(slide, spec["source"], 0.8, 6.68, 11.68, 0.5, 12, accent)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path, help="JSON with a slides list, as shown in SKILL.md")
    parser.add_argument("-o", "--output", type=Path, required=True, help="New .pptx file")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".pptx":
        parser.error("Choose a .pptx output")
    try:
        slides = json.loads(args.brief.read_text(encoding="utf-8"))["slides"]
        if not isinstance(slides, list) or not slides:
            raise ValueError("Provide a nonempty slides list")
        deck = Presentation()
        deck.slide_width, deck.slide_height = Inches(40 / 3), Inches(7.5)
        for index, spec in enumerate(slides, 1):
            try:
                draw(deck.slides.add_slide(deck.slide_layouts[6]), spec, index, len(slides))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Slide {index} has invalid or missing data ({exc})") from exc
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as stream:
            deck.save(stream)
        print(f"Created {args.output} ({len(slides)} slides)")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
