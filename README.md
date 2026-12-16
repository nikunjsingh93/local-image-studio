# Local Image Studio

A desktop app that makes and edits pictures on a Snapdragon X laptop (Windows 11 on ARM) with local models: nothing leaves the
computer. It comes with its engines and its own Python; you bring the models and import them.

- **Z-Image-Turbo**, **Ideogram 4.6 dev**, and a **Fast** option of Ideogram with the 2-step add-on. On a Snapdragon X2 (which has SME), the
  image transformers run in [a16](https://github.com/nikunjsingh93/a16-llm-engine) on the processor, with stable-diffusion.cpp's `sd-cli` reading the prompt and decoding on the Adreno GPU. On a
  Snapdragon X1 (no SME) everything runs in `sd-cli`: much slower, and without Fast, editing and LoRAs.

  | on an X2 Elite Extreme | 1024 x 1024 | 2048 x 1536 |
  |---|---|---|
  | Z-Image-Turbo, 6 steps | 1 min 17 s | about 6 min |
  | Ideogram, 8 steps (spells best) | 1 min 50 s | about 7 min 30 s |
  | Ideogram Fast | 40 s | about 3 min |

  Above 1024 px the models sometimes repeat things (a fox with two tails).
- **LoRAs**: add your own `.safetensors` LoRA files for either model, up to four at once, each with a strength and a name of your choice (✎; the file keeps its own). Plain LoRA only (not LoKr,
  LoHa or DoRA). The files stay where they are.
- **Edit a photo** (Ideogram, up to 2048 px): paint with the brush to change only that part, or paint nothing to change the whole
  photo by the prompt. Name the thing and the change, e.g. "Replace the white bus on the right with a yellow taxi"; the studio adds
  "Keep everything else the same."
- A gallery (in `Pictures\Generated Images` by default; Settings changes it), with Download, Use settings, Edit this image and
  Delete (to the Recycle Bin).

## Install

1. Download `Local-Image-Studio-win-arm64.zip` from [Releases](../../releases) and unzip it anywhere, for example in
   `Documents`. It is one folder:

       Local Image Studio\
         Local Image Studio.exe    the app (a window using Windows' WebView2)
         studio\                   the studio's code; its settings.json and studio.log are written here
         engines\                  sd-cli.exe (stable-diffusion.cpp) and a16.exe, with their licenses
         python\                   a private Python 3.14 for ARM64, the standard library only
         webview\                  the window's cache, made on the first start

2. Download the model files (from Hugging Face; search for the file names). Only these exact files are used:

   | Model | Files |
   |---|---|
   | Z-Image-Turbo | `z_image_turbo-Q4_K.gguf`, `Qwen3-4B-Instruct-2507-Q4_K_M.gguf`, `ae.safetensors` |
   | Ideogram 4.6 dev | `ideogram_4.6-Q4_K_M.gguf`, `Qwen3VL-8B-Instruct-Q4_K_M.gguf`, `full_encoder_small_decoder.safetensors` |
   | Ideogram Fast (optional) | `ideogram-4.6-dmd2-2steps.safetensors` |

   Put them in any folder; sub-folders are fine.
3. Start `Local Image Studio.exe`, open **Settings**, choose **Import models…** and pick that folder. The studio finds the files
   (up to four folders down) and remembers where they are; nothing is copied. **Remove** forgets a model without deleting its files.

Needs about 16 GB of memory for Ideogram at 1024 px (more is better), and Windows 11 on a Snapdragon X. Tested on a Snapdragon X2
Elite Extreme; other Snapdragon X laptops should work but have not been tried.

Closing the window ends the studio and any render. Opening it twice brings the open window forward.

## Build it yourself

Needs Rust (cargo) and Python 3.14 for ARM64. `desktop\package.ps1` builds the app and fills its folder (by default
`Documents\Models\Local Image Studio`), copying Python from your install; `-Engines <folder>` copies `sd-cli.exe` and `a16.exe` in
(they are not in this repository), `-Zip <file>` also writes the release zip:

    powershell -File desktop\package.ps1 [-Destination <folder>] [-Engines <folder>] [-Zip <file>]

Without the app, the studio also runs in a browser: `python studio.py --open [--port 7868] [--gallery <folder>] [--engines <folder>]`.

## Files

| | |
|---|---|
| `studio.py` | the server: settings, model import, renders (one at a time), the gallery, sd-cli scripts (DGL) |
| `assets/` | the page: `index.html`, `studio.css`, `studio.js` (estimates, the editor and brush, Settings) |
| `desktop/` | the app (Tauri 2): `src/main.rs`, `tauri.conf.json`, the icon, the starting page, `package.ps1`, `bundle_python.py` |

## License

MIT (see `LICENSE`). The engines keep their own licenses (in `engines\`): stable-diffusion.cpp and ggml (MIT), a16 (MIT).
Python is under the PSF license (`python\LICENSE.txt`). The models have their own licenses; check them before you use the pictures.
