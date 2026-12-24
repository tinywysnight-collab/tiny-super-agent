---
name: pptx
description: Create, revise, render and check editable PowerPoint presentations (.pptx), including Chinese slides, native charts, PDF proofs and slide previews. Use for PPT slides, slide decks, 演示文稿, 幻灯片 and PPT 制作或检查.
---

# PowerPoint authoring and review

Use the requested language, audience, scope and template. Establish the argument and verify figures, units, dates and sources before laying out the slides. Give each slide one clear takeaway. Preserve supplied originals and work in a fresh output path.

## Run in the sandbox

Run commands with `execute` from this Skill's directory. Use the actual directory containing this file, typically `/skills/main/pptx`. Keep the package read-only. Use absolute paths under the assigned project directory for inputs and results. The examples use `/workspace`.

The AgentOS Ubuntu image includes LibreOffice Impress, Noto Sans CJK SC, Poppler and a disposable Python environment. Check the Python dependency once per sandbox. Install it from the configured source when missing or mismatched.

```sh
python -c 'import pptx; assert pptx.__version__ == "1.0.2"' || python -m pip install -r requirements.txt
python scripts/generate.py --help
python scripts/verify.py --help
```

If the input is a protected attachment, use the authorized working copy. Keep restrictions on tools and network access. When execution or a dependency is unavailable, explain what remains unverified.

## Create an editable deck

For a concise briefing, write a UTF-8 JSON outline. Replace this illustrative content with the user's facts. Every slide has a title and one of the following layouts.

- `subtitle` gives a title or section page.
- `points` takes one to four pairs of short headings and their explanations.
- `chart` creates an editable column chart with a unit and one to six categories. Match every label to one numeric value. Use percentage points for percentage axes, e.g. 35 for 35%.

Optional `kicker` and `source` fields supply a section label and a short source line. Keep titles to one line on content pages. Split dense slides instead of shrinking the type.

```json
{
  "slides": [
    {"kicker": "PILOT", "title": "Delivery review", "subtitle": "A two-week trial"},
    {"title": "Handoffs moved earlier", "points": [
      ["Planning", "Reviewers joined before implementation."],
      ["Testing", "The team tested the same revision."]
    ]},
    {"title": "Median delivery time fell by two days", "chart": {
      "unit": "Days", "labels": ["Week 1", "Week 2"], "values": [5, 3]
    }, "source": "Illustrative data"}
  ]
}
```

```sh
python scripts/generate.py /workspace/brief.json -o /workspace/output/deck.pptx
```

The generator sets Microsoft YaHei for editable slide text, chart axes and data labels. The PPTX references this font without embedding it. On the AgentOS image, LibreOffice uses Noto Sans CJK SC as a fallback for the PDF and previews. Other clients may substitute fonts and wrap text differently. Supply the PDF with the editable file when consistent viewing matters. Check the target PowerPoint client before claiming an exact layout match.

For a branded template, a custom layout, imagery or an existing presentation, use a project-local Python script with `python-pptx`. Open the supplied deck with `Presentation(path)`, inspect slide layouts, text runs and chart series, and change only the requested elements. Save a new file. Preserve aspect ratios, editable content and source notes. Use the generator's text helper as a reference for East Asian fonts. If the request is only to check a deck, skip generation entirely.

## Check and deliver

```sh
python scripts/verify.py /workspace/output/deck.pptx --out /workspace/review-v1 \
  --pages 3 --expect 'Delivery review' --expect 'Week 2'
```

Use the actual expected slide count and distinctive text or data from the task. Omit optional assertions when unknown. The verifier checks the ZIP, slide count, top-level shape bounds and requested text in the rendered PDF. It creates a new directory with the PDF, `rendered.txt` and one `slide-*.png` per page. Hidden slides or intentional off-canvas objects can trigger errors. Investigate before changing source material.

Inspect every rendered slide when image viewing is available. Check missing glyphs, wrapped titles, clipped text, overlapping objects, crowded charts, contrast, factual accuracy and consistency with the original. Rebuild affected pages, rerender to a fresh directory and recheck. A successful command alone does not establish visual quality or native PowerPoint fidelity.

Deliver the editable PPTX. Include PDF or images when requested. Use `export_file` if the platform supports that file type and path. Otherwise give the actual output path and state which delivery step is unavailable. Report unperformed checks accurately.
