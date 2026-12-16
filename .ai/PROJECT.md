# Project Knowledge

Lasting knowledge. What is going on right now is in [HANDOFF.md](HANDOFF.md).

## Overview

Local Image Studio: a desktop app that makes and edits pictures on Snapdragon X laptops (Windows 11 on ARM) with local models,
built and tested on the owner's (Snapdragon X2 Elite Extreme, 18 cores, Adreno GPU, 48 GB). The app (Tauri) starts the server
`studio.py`, which serves the page on 127.0.0.1, runs the engines as child processes, and keeps a gallery. It ships with its
engines and a private Python; users import models (Settings, Import models), nothing is copied. Models: Z-Image-Turbo, and Ideogram 4.6 dev (with a Fast option and photo editing).
FLUX.2 Klein 4B was removed on 2026-12-14 (Z-Image was as fast and better).

## Technology Stack

- Python 3.14 arm64, standard library only (`http.server`, `subprocess`, `threading`).
- The page: HTML, CSS and JavaScript without a framework; the brush editor is two canvases.
- Engines: stable-diffusion.cpp's `sd-cli` (OpenCL on the Adreno; its DGL scripts), and `a16.exe draw serve` from the a16 engine (CPU, SME
  and NEON) for both models' transformers, at every size.
- Engines: `engines\sd-cli.exe` (both models use the same build) and `engines\a16.exe`, beside `studio\` in the app
  (`engines_folder()`, or `--engines`). a16 is built with `target-cpu=native` on an X2 and uses SME unconditionally, so the
  studio uses it only when `IsProcessorFeaturePresent(70)` (SME) is true; otherwise both run in sd-cli (`render_sd`), and Fast, editing and LoRAs are refused.
- Python: `desktop/bundle_python.py` copies the installed Python 3.14 ARM64 into the app's `python\` (interpreter, DLLs, the
  standard library compiled into `python314.zip` without tests, Tk, pip and site-packages, and a `._pth` that isolates it), 23 MB.
  The folder picker is Windows PowerShell's `FolderBrowserDialog` (no Tk needed).
- Desktop app: `desktop/`, Tauri 2 (Rust) with WebView2. `src/main.rs` finds `studio/studio.py` beside the program (or this
  repository while developing) and Python, picks a free port, runs `pythonw studio.py --port P --parent <its pid>`, waits for
  `/api/health`, then points its window there. Closing the window kills the server; `--parent` makes the server end itself
  (cancelling a render) when the app ends any other way. One copy (single-instance plugin). WebView2's data goes to `webview\`
  beside the program. `package.ps1` builds it and copies the program, `studio.py` and `assets\` into the app folder (default
  `Documents\Models\Local Image Studio`): after changing `studio.py` or `assets/`, run it again, or the installed app keeps the old copy.

## Project Structure

| | |
|---|---|
| `studio.py` | everything on the server: models table, request checks (`options`, `picture`), renders (`Studio`), routes (`Handler`), sd-cli scripts |
| `assets/index.html`, `studio.css`, `studio.js` | the page: settings, time estimates, editor and brush, progress, gallery |
| `desktop/` | the desktop app: `Cargo.toml`, `build.rs`, `tauri.conf.json`, `capabilities/`, `src/main.rs`, `dist/index.html` (shown while starting), `icons/`, `package.ps1` |
| `README.md` | how to start it and the folder layout |

Models are found by file name (`FAMILIES` and `FAST_LORA` in `studio.py`, any case, up to `IMPORT_DEPTH` = 4 folders down) in
a folder the user imports (`POST /api/import`); `settings.json` keeps `"models": {family: {model, encoder, vae[, lora]}}`.
`GET /api/models` says which are ready; the page greys out the rest. The first start with no `"models"` key imports from
`--models` (default `Documents\Models`) once, so the owner's layout kept working.
Pictures go to the gallery folder: `--gallery` (not saved; for tests), else `"gallery"` in `settings.json` (set on the page's
Settings), else Windows' Pictures folder + `Generated Images`. Each picture has a .json of its settings. `settings.json` and
`studio.log` sit beside `studio.py` and are not committed.

## Architecture

**Requests.** `POST /api/generate` (JSON; up to 80 MB for photo uploads, 32 KB otherwise) → `options()` checks every field and returns
`params` and `uploads`; `Studio.start` checks that the files exist and starts one render thread. `GET /api/state?page=<id>` gives the
job and gallery (the page polls every 0.8 s while busy, 2.4 s otherwise). `POST /api/cancel` kills the running engine.
`POST /api/closed` is the page closing. `GET/POST /api/settings` reads or sets the gallery folder (checked by writing a file in
it; refused during a render). `POST /api/choose-folder` opens Windows' folder picker (PowerShell, in front; `purpose: models` for import). `POST /api/delete`
`{name}` moves a picture and its .json to the Recycle Bin (`SHFileOperationW` with undo). The page shows "has stopped" only after
three missed answers in a row, and clears it when the server answers again.

**Without SME** (`render_sd`): one `sd-cli` run, everything on the GPU, `--conv-direct auto,vae=on`, VAE tiling of 512 from 768 px. This was
Z-Image's only way until 2026-12-16.

**Both models with SME** (`render_a16`; `SCRIPTS` has each family's name and scheduler in sd-cli's scripts), three processes in a temporary folder:
1. `PREPARE` (DGL): `READ` (Qwen3-VL 8B reads the prompt on the CPU, about 8 s) or `READ_KEPT`; then the sigmas (`logit_normal`)
   and the noise. A read prompt is kept in `%TEMP%\image-studio-prompts\<sha256 of encoder, prompt, width, height>.npy` (newest 12)
   and read back the next time: the same pixels (checked at 1024), and preparing takes 0.1 s. For an edit, `EDIT` is put in (as
   `Code`, not a string): the photo, resized to the picture's size, VAE-encoded (`posterior = "mode"`). Every sd-cli run gets
   `-t <cores>`: without it sd-cli used fewer threads (prompt reading 12.6 s instead of 7.8 s; the same result).
2. The steps in `a16.exe draw serve model= [lora= strength=]... idle=120`, which keeps the model loaded (`Studio.run_kept`, `self.kept`):
   a job is one tab-separated line `cond= start= sigmas= out= [ref=]`, answered by `done` or `error: ...`; progress lines
   `step n/m`. A new one starts when there is none, the settings differ (the model, Fast, the LoRAs), or the last job was more than 110 s ago;
   after 120 s without a job a16 ends itself and frees its memory (about 15 GB at 1024). Stop or the studio closing ends it too.
   Keeping it saves the load, about 2 s a render; the pixels are the same.
3. `DECODE` or `DECODE_MASKED` (DGL, GPU, `conv_direct_mode = "on"`).

Above 1024 px decoding, and an edit's photo, go in tiles (`tiling()`): at most 832 px, overlapping by an eighth, as few as cover the picture. Whole,
sd-cli ends with `GGML_ASSERT(dst->extra)`. For Z-Image at 2048 x 1536: 107 s, against 215 s in tiles of 1024 with 0.25 and 112 s in tiles of 576;
1152 did not finish in 400 s. Colours moved by at most 3 of 255 (blurred), no seams to see. Tiles of 128 px left patches of wrong colour.

**LoRAs.** `settings.json` keeps `"loras": {id: {name, path, family}}`. `POST /api/choose-loras` opens the file picker, `/api/add-loras` reads each
file's header and finds its model by the width of the attention it changes (3840 Z-Image, 4608 Ideogram; LoKr, LoHa and DoRA are refused),
`/api/rename-lora` changes the name shown (never the file's; adding the file again keeps it), `/api/forget-lora` takes one off the list, `GET /api/loras` lists them. A render sends `loras: [{id, strength}]` (at most 4, -2 to 2);
the picture's .json keeps them with their names, and Use settings brings them back. a16 works them into the weights when it loads, so
changing them costs a reload (2 to 3 s).

**Editing.** The photo goes to the model as a reference latent; there is no strength setting, the model draws a new picture from noise
that follows the reference. Ideogram's text encoder takes no images. With a brush mask, `DECODE_MASKED` keeps the photo's own pixels
outside the mask: the mask is reduced to cells of 16 px (`nearest_max`, so a touched cell counts), smoothed back up, and used to lerp
between the photo and the new picture. Outside the mask the result is the photo exactly (checked: max difference 0). Without a mask
the whole new picture is used. If the prompt does not contain "keep", " Keep everything else the same." is added (the saved settings
keep the user's prompt). The page sends the photo as PNG at most 2048 px on its long edge; the server reads the size from the PNG or
JPEG header and takes the picture's aspect from it, sides rounded to 64.

**Shutting down.** Each page has a random id. The server tracks the pages that polled; a page closing sends `/api/closed`
(`sendBeacon` on `pagehide`), and a page not heard from for 600 s counts as closed (a browser may freeze a background tab).
With no page left for 60 s (120 s after start, before any page), and no render running, the server stops. A photo dropped on
the page goes to the editor; without that, Chrome would leave the studio to show the file, which counts as closing it. A render is always finished and saved first. `Server` sets
`SO_EXCLUSIVEADDRUSE`: without it, Windows let several copies bind port 7868 and answer in turn.

## Measured times (on AC power, nothing else running)

| | time |
|---|---|
| Ideogram 8 steps, 1024 x 1024 | 111 s; 100 s with a kept prompt (about 170 s before 2026-12-15); 107 s on a hot laptop with a16 kept |
| Ideogram Fast, 1024 x 1024 | 40 to 42 s (prompt kept; 1 min 41 s on 2026-12-14) |
| Ideogram Fast, 1024 x 1024 | 1 min 41 s (with the old 70 s decoding) |
| Ideogram, 2048 x 1536 (2026-12-16, evening) | 45 s a step (57 before), 66 s to decode (111): 8 steps about 7 min 30 s, Fast about 3 min (calculated) |
| Ideogram Fast edit, 2048 x 1536 (2026-12-16) | 4 min 18 s; with the brush 4 min 16 s (reading photo and prompt 57 s, 65 s a step, 66 s to decode) |
| Z-Image 6 steps, 1024 x 1024, in the app (2026-12-16) | 77 s with a LoRA (steps 46.5 s, decoding whole 30.5 s) |
| Z-Image, 2048 x 1536 | 39 s a step, 107 s to decode: about 6 min (calculated) |
| Ideogram 12 steps, 1024 x 1024 | 3 min 34 s (with the old decoding) |
| Ideogram brush edit, 8 steps, 512 x 384 | 36 s |
| Ideogram brush edit, 8 steps, 1024 x 768 | 1 min 55 s |
| Decoding Ideogram 1024 on the GPU | 72 s, 19 s with direct convolution (pixels within 1 in 255) |
| Decoding Z-Image 1024 (tiled 512) | 141 s, 66 s with direct convolution (within 3 in 255) |

| Z-Image 6 steps, 512 x 512 | 48 s |

The page's a16 estimates, m = megapixels. Ideogram: `14 + steps * (t * 9.33 + t^2 * 0.25 + 3.7 * (t - 1)^2 if t > 1) + 3 + m * 16.5` seconds (22 for 16.5
above 1024 px), t = m (an edit: 1.25 m, plus 2 + 6 m for reading the photo, 15 for 6 above 1024 px). Z-Image: `6 + steps * (m * 5.6 + m^2 * 1.9 +
1.3 * (m - 1)^2 if m > 1) + m * 30` (36 above 1024 px). The sd-cli ones are in `speed` in `studio.js`; their decode figures were scaled, not all measured.

## Development Commands

    python studio.py --port 7871 --gallery <scratch> --engines <app>\engines   # a test copy beside the owner's
    python -c "import ast; ast.parse(open('studio.py', encoding='utf-8').read())"
    powershell -File desktop\package.ps1 [-Engines <folder>] [-Zip <file>]   # install the app; -Zip for a release

There are no automated tests; test in the browser (the built-in browser pane works) and check the saved pictures.

## Important Decisions

- a16 for Ideogram at every size where there is SME: 2.3 to 2.7 s a step at 512, 10.2 s at 1024, against 7.5 and 94 s for sd-cli on the Adreno.
- Decoding whole with direct convolution. Tiles of 64, 256 and 512 were 47, 48 and 71 s with visible colour shifts; flash attention
  in the VAE: 71 s; the CPU: 239 s. Rejected.
- Edits name the thing to change. Tested on a street photo: "Replace the bus with a bright yellow taxi cab." came back unchanged
  (512 and 1024); "Replace the white bus on the right with a bright yellow taxi cab." worked at both; "Change the bus to a ... taxi"
  put a taxi elsewhere; "Make it snow heavily." worked. Passing the photo to the text encoder fails: "this text encoder accepts at
  most 0 media images".
- The sd-cli scripts are filled by `script()`: `@NAME@` becomes a JSON string (a path or text) or an int; `Code` values go in as they are.

## Known Issues and Pitfalls

- Not tried on a Snapdragon X1 (sd-cli's OpenCL on its Adreno, the no-SME path) or on any other laptop.
- Making a16 portable (detect SME and SVE at run time, build for a common target) would let X1 laptops use it; not done.
- The estimates without SME (`speed` in `studio.js`) are from this X2's GPU; its decode figures above 1024 are scaled, not measured.
- Above about 1024 px both models may repeat things (Z-Image at 2048 x 1536 drew a fox with two tails and two signs).
- A browser keeps a background tab's timers to about one a minute, or freezes it; the 600 s rule allows for that.
- `studio.log` (beside `studio.py`, not committed) records starts, renders, failures, pages opening and closing, and why the
  server stopped. Read it first when the studio "crashed".
