# Local Image Studio

A small web app that makes and edits pictures on this laptop (Snapdragon X2 Elite, Windows 11 on ARM) with local models.
It serves a page at http://127.0.0.1:7868 and stops by itself about 10 s after its last tab closes (never during a render).

- **Z-Image-Turbo**, through stable-diffusion.cpp's `sd-cli` on the Adreno (OpenCL).
- **Ideogram 4.6 dev** (and a Fast option with the 2-step add-on): up to 1024 px the image transformer runs in
  [a16](https://github.com/nikunjsingh93/a16-llm-engine) (`a16.exe ideogram run`), with `sd-cli` reading the prompt and decoding;
  above 1024 px, in `sd-cli` alone.
- **Edit a photo** (Ideogram, up to 1024 px): the photo goes to the model as a reference. Paint with the brush to change only that part
  (the rest stays the photo's own pixels), or paint nothing to change the whole photo by the prompt. Name the thing and the change,
  e.g. "Replace the white bus on the right with a yellow taxi"; the studio adds "Keep everything else the same."

## Start

**Desktop app** (its own window, no browser): `Local Image Studio.exe` in `Documents\Models\Local Image Studio`. That folder holds
everything the app needs: the program, `studio\` (this repository's `studio.py` and `assets\`, plus its `settings.json` and
`studio.log`) and `webview\` (WebView2's cache). It starts the server on a free port, and closing the window ends it and any
render. Opening it twice brings the open window forward. Build and install it, or update it after a change here:

    powershell -File desktop\package.ps1 [-Destination <folder>]

It needs Rust (cargo) to build; to run, Windows' WebView2 (part of Windows 11) and Python 3.14 arm64 (or a `python` folder
beside the program).

**In a browser:** double-click `Open Image Studio.exe` (it runs `pythonw.exe studio.py --open` with Python 3.14 arm64), or:

    python studio.py [--port 7868] [--models <folder>] [--gallery <folder>] [--open]

Pictures are saved in `Pictures\Generated Images`, each with a `.json` of its settings; **Settings** on the page changes the
folder (kept in `settings.json` beside `studio.py`). The ✕ on a picture, or **Delete** above it, moves it to the Recycle Bin.

## Folder layout it expects

The models folder is `--models`, else `"models"` in `settings.json`, else this folder's parent if it holds the model folders (the
working copy lives there), else `Documents\Models`. Model files are not in this repository.

    Z-Image-Turbo/engine-opencl-arm64/sd-cli.exe
    Z-Image-Turbo/weights/z_image_turbo-Q4_K.gguf, Qwen3-4B-Instruct-2507-Q4_K_M.gguf, ae.safetensors
    Ideogram-4.6-dev/engine/sd-cli.exe, a16.exe
    Ideogram-4.6-dev/weights/ideogram_4.6-Q4_K_M.gguf, Qwen3VL-8B-Instruct-Q4_K_M.gguf, full_encoder_small_decoder.safetensors
    Ideogram-4.6-dev/loras/ideogram-4.6-dmd2-2steps.safetensors

## Files

| | |
|---|---|
| `studio.py` | the server: settings, renders (one at a time), the gallery, sd-cli scripts (DGL) |
| `assets/` | the page: `index.html`, `studio.css`, `studio.js` (estimates, the editor and brush) |
| `Open Image Studio.exe`, `Launcher.cs` | the browser launcher and its source (C#, .NET Framework 4) |
| `desktop/` | the desktop app (Tauri 2): `src/main.rs`, `tauri.conf.json`, the icon, the starting page, `package.ps1` |

To rebuild the launcher (the .NET Framework's compiler comes with Windows):

    C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe -nologo -target:winexe -out:"Open Image Studio.exe" Launcher.cs
