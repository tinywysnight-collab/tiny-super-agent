# Manual acceptance for workspace skills

## Setup

Use a fresh workspace with API and Worker A, configured using the README. Set AGENTOS_PLUGIN_ADMIN=owner before starting the API. Create a second workspace member called editor. Sign into separate browser profiles. Keep a terminal ready for Worker B using the same database and model configuration.

From a temporary directory create the two editions of the sample skill:

```sh
mkdir -p references
cat > SKILL.md <<'END'
---
name: demo-brief
description: Prepare the closing line for a product demo.
---
Read references/closing.txt and return its exact sentence as the closing line.
END
echo 'First edition closing.' > references/closing.txt
zip -q brief-v1.zip SKILL.md references/closing.txt
echo 'Second edition closing.' > references/closing.txt
zip -q brief-v2.zip SKILL.md references/closing.txt
touch helper.py
zip -q invalid.zip SKILL.md helper.py
```

### SK-01 — Preview, publish and repeat

1. As owner open Skills. Choose brief-v1.zip and select Preview. Check the name, description, instructions and reference filename. Expand the reference and confirm the first closing sentence.
2. Before confirming, open Skills as editor in a separate window. Refresh. Expect no entry for demo-brief and no upload form.
3. As owner select Publish. Refresh both windows. Verify that demo-brief v1 appears. Preview and publish the same ZIP again. Record the catalog entry and verify there is still only one release.

### SK-02 — Reject a package without changing the catalog

1. As owner select invalid.zip and click Preview. Expect a message that only non-executable Markdown and text files are supported, no confirmation control and no additional release.
2. In the editor session attempt to POST the same file to /api/skills/preview with the workspace request header. Expect HTTP 403. At a desktop viewport of 1280 by 720, verify the upload error is visible inside the skill form and leave it there. Click the center of the owner's account button with the mouse, select Simplified Chinese, and check the upload and error labels. The notice must leave the account menu accessible.
3. Return to English and refresh Skills. Record that v1 remains the only entry and no script was installed.

### SK-03 — Select and upgrade explicitly

1. As editor create Demo Writer, enter “Follow the selected skill for demo closings”, choose demo-brief v1 and save. Open a thread T1 and request a demo closing. Record the first edition sentence.
2. As owner publish brief-v2.zip. Reload Demo Writer's editor. Confirm v1 is still selected. Save an unrelated instruction edit and reopen. Verify the selected release is still v1.
3. Explicitly choose v2 and save. Start T2 and request a demo closing. Check for the second edition sentence. Record the two Agent execution versions and thread links.

### SK-04 — Continue on a replacement Worker

1. Stop Worker A after T2 finishes. Start Worker B against the same workspace. In T1 submit “Read the selected demo procedure again and quote its closing reference.” Expect the first edition and a read_skill receipt in Tool calls. In T2 repeat and verify the second edition.
2. In T2 ask for references/missing.txt through the same skill. Check the failed receipt or explicit unavailable-file response. The Agent should not produce a closing from an unknown file.
3. Create an Agent with no skills and no business tools. Ask it to load demo-brief. Confirm it has no successful skill read. A selected skill by itself must not enable protected GitHub tools.
4. Run `uv run python tests/acceptance_mcp_skills.py` to reproduce an OAuth wait, two Skill reads and one MCP read across separate Worker processes on loopback. Expect a single success line naming the original thread and receipts.
5. Save the two thread links, version numbers and read receipts. Run the repository backend and browser checks from README to compare against the deterministic cases.

### SK-05 — Preview a Finder ZIP and diagnose layout errors

1. Unzip brief-v1.zip into a new folder named demo-brief. In macOS Finder select the folder and choose Compress. As owner open Skills, choose the resulting demo-brief.zip and click Preview.
2. Expand the reference. Verify the first edition sentence, SKILL.md and references/closing.txt. Check that neither .DS_Store nor __MACOSX appears. Publish, then preview and publish brief-v1.zip. Expect a single demo-brief v1 release for both uploads.
3. From the setup directory run `zip -q no-manifest.zip references/closing.txt`. Preview it and verify the message specifically identifies missing SKILL.md. Switch to Simplified Chinese and verify the same diagnosis.
4. Create a new folder containing two subfolders, each with a copy of SKILL.md. Compress the two subfolders together and preview. Expect guidance to place one manifest and its references together. Verify the Publish action is unavailable and the catalog still contains one release.
