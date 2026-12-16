# AI Development Instructions

This project is developed using multiple AI coding agents, including Codex, Claude Code, OpenCode, and Pi Agent.

## Starting a session

Before making changes:

1. Read `.ai/PROJECT.md` for project architecture and historical decisions.
2. Read `.ai/HANDOFF.md` for recent work, open issues, and next steps.
3. Inspect relevant source files and `git status` to verify that the documented state is still accurate.
4. Continue from the latest confirmed project state instead of restarting work.

## During development

- Follow existing patterns and architecture.
- Prefer modifying existing code over unnecessary rewrites.
- Preserve unrelated user changes.
- Record important technical decisions, discoveries, and failed approaches in `.ai/PROJECT.md`.
- Treat actual source code and tests as the source of truth if documentation is outdated.

## Rules of this project

- No dependencies: Python's standard library only on the server, plain HTML, CSS and JavaScript on the page (no build step, no
  framework, no files from the internet).
  The one exception is the desktop app in `desktop/` (Tauri 2 and its single-instance plugin, Rust crates); it only starts
  `studio.py` and shows the page, so the studio itself keeps working without it.
- Test with a gallery of your own (`--gallery <scratch folder>`), never the owner's: test pictures in it are seen as theirs.
- The models, `sd-cli` and `a16.exe` are not in this repository. The engines ship in the app folder's `engines\` and in the
  release zip; models are imported by each user (see `.ai/PROJECT.md`).
  Never commit model files, engines or generated pictures.
- Build `sd-cli` with `engines-patches\ggml-opencl-short-queue.patch` (apply it in stable-diffusion.cpp's `ggml`): without it a whole
  step is queued on the GPU, and a killed `sd-cli` holds the GPU and its memory until that is done (12 minutes at 2K).
- Start engines with `start_engine` (studio.py), so they end with the server: the app kills the server when its window closes.
- The release zip must not hold the builder's user folder (`C:\Users\<name>`): `package.ps1 -Zip` checks it with
  `desktop\check_zip.py` and refuses. Build `sd-cli` with MSVC's `/d1trimfile:<build folder>` (both slashes), or it writes its
  sources' full paths in; the app is built with `--remap-path-prefix` and Tauri's `custom-protocol` for the same reason.
- The page only talks to its own server on 127.0.0.1. Keep the server's checks: the Host and Origin headers, JSON only, size limits,
  and file names it makes itself.
- One render at a time, and one model in memory at a time. Stop any server or render you started, by its process id or task, and no
  other. Before a test, check that no other copy of the studio is running (an old copy keeps serving old code).
- The owner wants a picture within about 3 minutes. Measure a change to rendering in the app, and update the page's time estimates
  (`studio.js`) when the times change.
- Test Ideogram at 512 first, then 1024. Ideogram above 1024 goes through `sd-cli` and takes about 107 minutes at 2048 x 1536 (8 steps): don't run it unless asked.
- `a16.exe` comes from the a16 engine (github.com/nikunjsingh93/a16-llm-engine, public). A change to `a16 ideogram run`'s settings
  needs a matching change in `render_a16`; copy a new build into the app's `engines\` (or pass `-Engines` to `desktop\package.ps1`).
- No passwords, keys, private notes, e-mail addresses or paths with the owner's user name in commits: the repository is
  public. Commit as the GitHub no-reply address (set in this clone's git config).

## Ending a session

After completing a substantial task, or when asked to hand off:

1. Update `.ai/HANDOFF.md`.
2. Record what was completed and what remains unfinished.
3. Note all important files changed.
4. Document any known bugs or blockers.
5. Record the commands run and their results.
6. Write the specific next step another agent should take.

Keep handoff notes concise, accurate, and useful.
Do not claim work was tested unless the tests actually ran.
Never overwrite important previous findings without checking whether they are still relevant.
Never put passwords, API keys or private notes in these files.
