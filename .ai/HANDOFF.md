# Development Handoff

## Last Updated

Date: 2026-12-16
Agent: Claude Code (Opus 5.5)

## Current State

The studio works: Z-Image-Turbo, Ideogram 4.6 dev (8 steps by default, Fast with 2), photo editing with a brush or by prompt, and a
gallery. It is in this repository since 2026-12-15, public since that evening (recreated with the history on the no-reply address). Since that afternoon the owner uses only the desktop app, installed in
`Documents\Models\Local Image Studio`; the old working copy in the models folder (`Image Studio Web`) was removed at their request,
so clone this repository to work on it (for example into `Documents\Projects`), then run `desktop\package.ps1` to update the app.

## Recently Completed

- 2026-12-16, night (asked for): the "Create an image" heading and its line are gone, everything moved up, and the header stays while scrolling.
  LoRAs can be renamed in the list (✎, `/api/rename-lora`; only the name shown, the file is not touched). Checked in the page: rename, Escape,
  an empty name, adding the file again, Enter not starting a picture, the Gallery link, a 420 px window. Installed for the owner;
  in the v1.0.0 release zip (replaced again).

- 2026-12-16, evening (asked for): **Z-Image through a16** (1024 in 77 s in the app, about 4 min 25 s before), **LoRAs** for both models (a list on the
  page, files added with Windows' picker), **editing up to 2048 px**, faster 2K (decoding in smaller tiles, a16's attention). Needs the a16
  with `draw` (a16 of the same evening). Checked in the page or through the server with a scratch gallery: Z-Image 1024 with a LoRA; a whole-photo
  edit and a brush edit at 2048 x 1536 with Fast (outside the brush 0 difference); Stop while stepping and decoding; wrong LoRA files and
  requests refused; estimates for every size. Not tried: the file picker by hand, a LoRA downloaded from the internet (made-up ones were
  used), an Ideogram LoRA other than Fast's, edits at 2K with 8 steps, 2048 x 2048.
  Installed for the owner, and in the v1.0.0 release zip (replaced again). Build a release with an `-Engines` folder that also has the
  three license files: a folder with only the two programs gives a zip without them, and `package.ps1` does not complain.

- 2026-12-16: Ideogram above 1024 in a16 too, with Fast: 2048 x 1536 in about 10 minutes with 8 steps (sd-cli: about 107), 4 with Fast,
  decoded in tiles of 1024 px. Both pictures looked right (Fast misspelt a sign that 8 steps got right). Fast went through the studio
  itself; the 8 steps ran `a16 ideogram run` and the decoding script by hand. Not tried: 2048 x 2048, edits above 1024.
  Installed for the owner, and in the v1.0.0 release zip.

- 2026-12-16: Stop, and closing the window, end a render in about a second. The owner stopped an Ideogram 2048 x 1536 render and the
  killed `sd-cli` stayed 8 minutes more with 21 GB, unkillable, while the GPU finished the step queued on it (a driver restart with
  Win+Ctrl+Shift+B did not help). `sd-cli` (stable-diffusion.cpp 42c0a99, ggml 5db9ef6) now has `engines-patches\ggml-opencl-short-queue.patch`:
  at most two groups of 4 kernels queued. The engines are in a Windows job object that ends them with the server (`start_engine`): before,
  closing the window left `sd-cli` running. What an interrupted render leaves in the gallery is removed at a later start. Checked: Stop at
  Z-Image 1024 and Ideogram 2048 x 1536, and the server killed at the latter: no engine left after 1.5 s each; Z-Image 512 the same
  bytes, 59.3 and 58.4 s against 57.9 and 55.5. Not compared at 1024 (the owner skipped it; unpatched 324 s).

- 2026-12-15, night: the repository is public (recreated, every commit on the no-reply address) and the release zip rebuilt
  without the builder's user folder in it: Python's files compiled under their names in the zip, the app with
  `--remap-path-prefix` and Tauri's `custom-protocol` (a plain cargo build is a Tauri dev build, which writes `desktop`'s path
  in), `studio_folder` finding the repo by going up from the exe, `sd-cli` rebuilt with `/d1trimfile` (same sources), and
  `check_zip.py` run by `package.ps1 -Zip`. Checked unzipped: the window and server start, models imported, 512 renders:
  Z-Image the same bytes as with the old sd-cli (66 s), Ideogram fast 23-27 s (not the same bytes run to run, with either).

- 2026-12-15, evening: the app is self-contained for any Snapdragon X laptop: `engines\` (sd-cli, a16) and `python\` (bundled)
  in the app folder, models imported in Settings (found by name, nothing copied), a16 only with SME, a PowerShell folder picker,
  the browser launcher and the missing sample picture removed, an MIT license, the release zip from `package.ps1 -Zip` (28 MB).
  Checked: import (a folder without models refused; the owner's Models found both, with Fast), renders at 512 with the app's
  engines (Fast 18 s, Z-Image 50 s, Ideogram 8 steps 28 s with the bundled Python), the unzipped app starting on its own Python
  and importing by itself. The owner's working copy is now a clone outside the models folder.

- 2026-12-15, afternoon: a desktop app (`desktop/`, Tauri 2), installed with `package.ps1` into `Documents\Apps\Local Image Studio`
  (program 3 MB, `studio\`, `webview\`). The gallery moved to `Pictures\Generated Images`, with a Settings dialog to change the
  folder and delete buttons (Recycle Bin). Checked: the app starts its server in under a second and shows the page; closing the
  window ends the server; killing the app ends it too (`--parent`, 0.3 s); settings and delete in the page (a scratch gallery).
  The owner's studio had shown "Cannot reach" mid-render once more, on code from before the log; not reproduced (459 status checks
  during a render, none failed). One missed check showed that message for good; it now needs three, and clears.
  Mistake to avoid: test renders went into the owner's gallery, and they took them for broken edits; use `--gallery`.

- 2026-12-15: the owner's studio stopped after a photo edit (the edit itself was saved). No crash in Windows' logs, no log of its
  own then, and the same steps did not stop it again here, so the cause is not known for certain. Likely: the page was left (for
  example a photo dropped on it, which Chrome opens in the tab), and the server stopped 10 s later. Now: dropped photos go to the
  editor, the server waits 60 s after the last page closes and 600 s for a silent one, the page says plainly that the studio has
  stopped and how to start it, and `studio.log` records why it stopped.

- 2026-12-15, later: a16 stays loaded between Ideogram renders (`a16 ideogram serve`, a16 `638f127`) and ends itself after 2 idle
  minutes; a16's image products are another 4 to 5 % faster (NEON). Measured in the app: Fast at 1024 in 40 to 42 s; 8 steps at 1024
  in 107 s with the same pixels as that morning's 111 s render, on a laptop hot from an hour of tests (the steps were slower
  than in the morning). Checked: a16 ended 120 s after its last job; switching between normal and Fast starts a new one.
  sd-cli's models are still loaded each render (the prompt reader 1.3 s, the decoder a little); it has no mode that keeps them.

- 2026-12-15, faster without changing pictures: read prompts are kept and reused, sd-cli uses every core, and a16's image products
  are about 9 % faster (a16 `6562abe`, copied into `Ideogram-4.6-dev/engine/`). An 8-step 1024 picture: 111 s, 100 s with a kept
  prompt (about 170 s before). Checked: the same seed with a kept prompt gives the same pixels; Z-Image at 512 the same pixels with
  and without `-t`; a16 the same bytes as before on its references. Estimates in `studio.js` updated.

- 2026-12-15: photo editing (Edit a photo tab, brush, Erase, Clear; "Edit this image" on any picture), direct convolution for decoding,
  the server stops when its last tab closes, one copy per port, the repository with a README, the launcher's source, these docs.
- 2026-12-14: 2K sizes; Ideogram 4.6 dev added, through a16 up to 1024 with a Fast option; FLUX.2 Klein 4B removed.

## Files Changed (2026-12-15)

- `studio.py`: `picture`, edit fields in `options`, `EDIT`, `DECODE_MASKED`, `Code`, `render_a16` with uploads, `--conv-direct` in
  `render_sd`, page tracking (`seen`, `unused`, `/api/closed`, `watch` in `main`), `Server`.
- `assets/`: mode switch, editor canvases, brush, page id and `pagehide` beacon, estimates.
- `README.md`, `.gitignore`, `Launcher.cs`, `AGENTS.md`, `CLAUDE.md`, `.ai/`.

## Verification (2026-12-15)

- Brush edits in the app: 512 x 384 in 36 s, 1024 x 768 in 1 min 55 s; the taxi appeared with the specific wording; outside the mask
  the pixels equal the photo's (max difference 0).
- A test copy on port 7871 stopped 11 s after its page was left; a second copy on the same port failed with WinError 10048.
- Decoding at 1024: 72 s before, 19 s after (PSNR 69 against the old picture). Z-Image decode at 1024: 141 s before, 66 s after.
- Not run: a prompt-only edit in the app (the same path without a mask; tested with a16 directly: "Make it snow heavily" worked),
  Ideogram above 1024, and Z-Image at 1024 after the decoding change in the app.

## Known Issues

See `.ai/PROJECT.md`: the missing turbo sample, and estimates not all measured.

## Next Steps

- Measure a Z-Image picture at 1024 in the app and correct its estimate in `studio.js`.
- Measure the 8-step 1024 picture again on a cool laptop and adjust the estimate if needed.
- Maybe: a16's attention at 2K (33 of 57 s a step; 12.7 times its time at 1024 for 3 times the tokens, so it outgrows a cache).
- Maybe: more than one reference photo (Ideogram takes several, up to 20480 tokens; a16 takes one now), and a softer mask edge.
