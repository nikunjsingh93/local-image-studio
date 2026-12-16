import argparse
import base64
import ctypes
import hashlib
import os
import shutil
import json
import logging
import logging.handlers
import mimetypes
import re
import secrets
import socket
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'assets'
# The engines come with the app, in `engines` beside the `studio` folder (or `--engines`): sd-cli.exe (stable-diffusion.cpp,
# OpenCL on the Adreno) and a16.exe. The models are imported: the owner picks a folder, the studio finds these files in it
# (by name, any case, up to IMPORT_DEPTH folders down) and keeps where they are in settings.json. Nothing is copied.
FAMILIES = {
    'turbo': ('Z-Image-Turbo', {'model': 'z_image_turbo-Q4_K.gguf', 'encoder': 'Qwen3-4B-Instruct-2507-Q4_K_M.gguf',
                                'vae': 'ae.safetensors'}),
    'ideogram': ('Ideogram 4.6 dev', {'model': 'ideogram_4.6-Q4_K_M.gguf', 'encoder': 'Qwen3VL-8B-Instruct-Q4_K_M.gguf',
                                      'vae': 'full_encoder_small_decoder.safetensors'}),
}
# What the page offers: (the label, its family, whether it needs the fast add-on, default steps).
MODELS = {
    'turbo': ('Z-Image-Turbo', 'turbo', False, 6),
    'ideogram': ('Ideogram 4.6 dev', 'ideogram', False, 8),
    'ideogram-fast': ('Ideogram 4.6 dev, fast', 'ideogram', True, 2),
}
IMPORT_DEPTH = 4
# a16 (its `draw` command) does both models' steps on the processor: at 1024 px a step of Ideogram takes 10 s against 94 for
# sd-cli on the GPU, one of Z-Image 7.5 against 31. Without SME sd-cli does them, and there is no Fast, editing or LoRA.
# How sd-cli's scripts call each family, and its sigmas.
SCRIPTS = {'turbo': ('z_image', 'discrete'), 'ideogram': ('ideogram4_6', 'logit_normal')}
FAST_LORA = 'ideogram-4.6-dmd2-2steps.safetensors'
# sd-cli scripts: the first reads the prompt and makes the noise, the second decodes. @NAME@ is filled in by `script`.
PREPARE = '''# version: 0.0.0
fn main() {
    vae = load_vae(@VAE@, family = @FAMILY@, backend = @VAE_BACKEND@, conv_direct_mode = "on")
    model = load_dit(@MODEL@, family = @FAMILY@, attn_type = "flash", backend = "cpu")
    @READ@
    predict = predictor(model, c)
    @EDIT@
    base = tensor::zeros(latent_shape(vae, width = @WIDTH@, height = @HEIGHT@))
    sigmas = make_sigmas(predict, latent = base, steps = @STEPS@, scheduler = @SCHEDULER@)
    rng = make_rng("cuda", seed = @SEED@)
    tensor::save(@SIGMAS@, sigmas)
    tensor::save(@NOISE@, add_noise(predict, base, tensor::randn_like(base, rng = rng), sigma = sigmas[0]))
    return {}
}
'''
# Reading the prompt takes about 8 s; its result is kept (PROMPTS) and read back when the same prompt comes again at the
# same size, which gives the same bits. Making the noise without it takes 0.1 s.
READ = '''text = load_text_encoder(@ENCODER@, family = @FAMILY@, backend = "cpu")
    c = encode_prompt(text, @PROMPT@, width = @WIDTH@, height = @HEIGHT@)
    tensor::save(@COND@, c.crossattn)'''
READ_KEPT = '''c = {crossattn = tensor::load(@COND@)}'''
PROMPTS = Path(tempfile.gettempdir()) / 'image-studio-prompts'
KEEP_PROMPTS = 12
# sd-cli's CPU work (reading the prompt) on every core: 7.8 s instead of 12.6, the same result.
THREADS = ['-t', str(os.cpu_count() or 8)]
# For an edit, the photo at the picture's size goes to the model as a reference (its latent's mode).
EDIT = '''photo = tensor::interpolate(image::load(@PHOTO@, channels = 3), axes = [1, 2], size = [@WIDTH@, @HEIGHT@])
    tensor::save(@REF@, vae_to_dit_latents(vae, vae_encode(vae, photo, rng = make_rng("cuda", seed = 0), posterior = "mode"@TILING@)))'''
# Direct convolution: 1024 px decodes in 19 s instead of 72, the same pixels to within 1 in 255.
DECODE = '''# version: 0.0.0
fn main() {
    vae = load_vae(@VAE@, family = @FAMILY@, backend = "GPUOpenCL", conv_direct_mode = "on")
    image::save(@IMAGE@, vae_decode(vae, dit_to_vae_latents(vae, tensor::load(@LATENT@))@TILING@))
    return {}
}
'''


def tiling(width, height):
    # Up to 1024 px a picture is decoded whole. More is too much for the Adreno (sd-cli ends with an assertion), so it is done in
    # tiles of at most 832 px that overlap by an eighth, as few as cover it. No seams to see; larger tiles took twice as
    # long (2048 x 1536 with Z-Image's decoder: 107 s, 215 s with tiles of 1024), tiles of 128 px left patches of colour.
    if max(width, height) <= 1024:
        return ''
    def side(length):
        count = next(n for n in range(1, 99) if length / (n - (n - 1) / 8) <= 832)
        return min(length, -int(-length / (count - (count - 1) / 8) // 64) * 64)
    return f', tiling = tiling(tile_size_w = {side(width)}, tile_size_h = {side(height)}, target_overlap = 0.125)'


# A brush edit: the new picture where the mask is white, the photo itself elsewhere. The mask is taken in cells of 16 px
# (a cell counts if any of it is painted) and then smoothed, so the edges blend over about 16 px.
DECODE_MASKED = '''# version: 0.0.0
fn main() {
    vae = load_vae(@VAE@, family = @FAMILY@, backend = "GPUOpenCL", conv_direct_mode = "on")
    made = vae_decode(vae, dit_to_vae_latents(vae, tensor::load(@LATENT@)), dtype = "f32"@TILING@)
    photo = image::to_f32(tensor::interpolate(image::load(@PHOTO@, channels = 3), axes = [1, 2], size = [@WIDTH@, @HEIGHT@]))
    cells = tensor::interpolate(image::load(@MASK@, channels = 3), axes = [1, 2], size = [@CELLS_W@, @CELLS_H@], mode = "nearest_max")
    weight = image::to_f32(tensor::interpolate(cells, axes = [1, 2], size = [@WIDTH@, @HEIGHT@]))
    image::save(@IMAGE@, image::to_u8(tensor::lerp(photo, made, weight)))
    return {}
}
'''
MAX_UPLOAD = 25 << 20
# The studio runs without a console (pythonw), so what it does goes to studio.log beside it (at most about 2 MB).
LOG = logging.getLogger('studio')
# a16 keeps the model loaded between renders (`a16 draw serve`), and ends itself after this many seconds without one,
# which frees its memory (about 9 GB; Z-Image less). The studio starts a new one a little before that.
KEEP_LOADED = 120
# The server stops by itself when no studio page is open: a page closing says so, and a page not heard from for
# PAGE_GONE seconds counts as closed (a background tab checks in about once a minute, but a browser may freeze it for
# longer). It waits CLOSE_GRACE seconds first, so that a reload or going back to the page does not stop it, START_GRACE
# when no page has opened yet, and never stops during a render: the picture is finished and saved first.
PAGE_GONE, CLOSE_GRACE, START_GRACE = 600, 60, 120
PAGE_ID = re.compile(r'[A-Za-z0-9]{8,40}\Z')
# The owner's LoRAs: at most this many in one picture, and how strong one may be.
MAX_LORAS, MAX_STRENGTH = 4, 2.0
SIZES = (512, 768, 1024, 2048)
RATIOS = {'1:1': (1, 1), '4:3': (4, 3), '3:4': (3, 4), '3:2': (3, 2),
          '2:3': (2, 3), '16:9': (16, 9), '9:16': (9, 16)}
FILE_NAME = re.compile(r'[A-Za-z0-9_-]+\.png\Z')
SCRATCH = ('.rendering.png', '.prompt.tmp', '.json.tmp')  # a render's files until it is done
# The owner's choices (the gallery folder), beside studio.py; not committed.
SETTINGS = HERE / 'settings.json'


def pictures_folder():
    # Windows' Pictures folder (wherever the owner moved it), else ~/Pictures.
    try:
        path = ctypes.c_wchar_p()
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID('33E28130-4E1E-4676-835A-98395C3BC3BB').bytes_le)
        if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(path)) == 0:
            folder = Path(path.value)
            ctypes.windll.ole32.CoTaskMemFree(path)
            return folder
    except (AttributeError, OSError):
        pass
    return Path.home() / 'Pictures'


def engine_job():
    # A Windows job object that ends the engines in it when this process ends, however it ends: the app kills this server
    # when its window closes, and a render would go on without it. None where that is not possible.
    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64), ('flags', ctypes.c_uint32),
                    ('min_set', ctypes.c_size_t), ('max_set', ctypes.c_size_t), ('processes', ctypes.c_uint32),
                    ('affinity', ctypes.c_size_t), ('priority', ctypes.c_uint32), ('scheduling', ctypes.c_uint32),
                    ('io', ctypes.c_uint64 * 6), ('memory', ctypes.c_size_t * 4)]
    try:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    except (AttributeError, OSError):
        return None
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    kernel.SetInformationJobObject.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    kernel.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        LOG.warning('no job object (error %d): an engine may outlive the studio', ctypes.get_last_error())
        return None
    return kernel, job


def start_engine(args, **options):
    global ENGINE_JOB
    if ENGINE_JOB is False:
        ENGINE_JOB = engine_job()
    proc = subprocess.Popen([str(arg) for arg in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **options)
    if ENGINE_JOB:
        kernel, job = ENGINE_JOB
        if not kernel.AssignProcessToJobObject(job, int(proc._handle)) and proc.poll() is None:
            LOG.warning('engine %d is not in the job (error %d)', proc.pid, ctypes.get_last_error())
    return proc


ENGINE_JOB = False  # not made yet; then (kernel32, the job), or None


def recycle(paths):
    # To the Recycle Bin, so a deleted picture can be restored (SHFileOperation, FO_DELETE with FOF_ALLOWUNDO).
    class Op(ctypes.Structure):
        _fields_ = [('hwnd', ctypes.c_void_p), ('func', ctypes.c_uint), ('src', ctypes.c_wchar_p), ('dst', ctypes.c_wchar_p),
                    ('flags', ctypes.c_ushort), ('aborted', ctypes.c_int), ('maps', ctypes.c_void_p), ('title', ctypes.c_wchar_p)]
    files = [str(path) for path in paths if path.exists()]
    if not files:
        return
    op = Op(None, 3, '\0'.join(files) + '\0', None, 0x40 | 0x10 | 0x400 | 0x4, 0, None, None)
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.aborted:
        raise OSError('Windows could not move the picture to the Recycle Bin.')


def load_settings():
    try:
        saved = json.loads(SETTINGS.read_text(encoding='utf-8'))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    SETTINGS.write_text(json.dumps({**load_settings(), **changes}, indent=2), encoding='utf-8')


def engines_folder():
    # `engines` beside the `studio` folder in the app; in a working copy, `engines` inside it (not committed).
    for folder in (HERE.parent / 'engines', HERE / 'engines'):
        if (folder / 'sd-cli.exe').is_file():
            return folder
    return HERE.parent / 'engines'


def find_models(folder):
    # The model files under `folder`: {family: {role: path}} for each family with all its files, the fast add-on as 'lora'.
    wanted = {name.lower(): (family, role) for family, (_, files) in FAMILIES.items() for role, name in files.items()}
    wanted[FAST_LORA.lower()] = ('ideogram', 'lora')
    found = {}
    folder = Path(folder)
    for top, dirs, files in os.walk(folder):
        depth = len(Path(top).relative_to(folder).parts)
        dirs[:] = [] if depth >= IMPORT_DEPTH else [d for d in dirs if not d.startswith('.')]
        for name in files:
            if name.lower() in wanted:
                family, role = wanted[name.lower()]
                found.setdefault(family, {}).setdefault(role, str(Path(top) / name))
    return {family: roles for family, roles in found.items() if set(FAMILIES[family][1]) <= set(roles)}


def choose_folder(start, title):
    # Windows' folder picker (through Windows PowerShell, which every Windows has), in front of the studio. None if cancelled.
    script = ('[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; $o = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; '
              '$d = New-Object System.Windows.Forms.FolderBrowserDialog -Property @{Description=$env:STUDIO_TITLE; '
              'SelectedPath=$env:STUDIO_START; ShowNewFolderButton=$true}; '
              'if ($d.ShowDialog($o) -eq "OK") { [Console]::Out.Write($d.SelectedPath) }')
    env = {**os.environ, 'STUDIO_TITLE': title, 'STUDIO_START': str(start)}
    result = subprocess.run(['powershell.exe', '-NoProfile', '-STA', '-NonInteractive', '-Command', script], env=env,
                            capture_output=True, timeout=3600, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    chosen = result.stdout.decode('utf-8', 'replace').strip()
    return chosen or None


def choose_files(title):
    # Windows' file picker, as `choose_folder`: the .safetensors files chosen, or [].
    script = ('[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; $o = New-Object System.Windows.Forms.Form -Property @{TopMost=$true}; '
              '$d = New-Object System.Windows.Forms.OpenFileDialog -Property @{Title=$env:STUDIO_TITLE; Multiselect=$true; '
              'Filter="LoRA (*.safetensors)|*.safetensors"}; '
              'if ($d.ShowDialog($o) -eq "OK") { [Console]::Out.Write($d.FileNames -join "`n") }')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-STA', '-NonInteractive', '-Command', script],
                            env={**os.environ, 'STUDIO_TITLE': title}, capture_output=True, timeout=3600,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return [line for line in result.stdout.decode('utf-8', 'replace').splitlines() if line.strip()]


def lora_family(path):
    # The model a LoRA file was made for, by the width of what it changes; says so if a16 cannot use it.
    try:
        with path.open('rb') as stream:
            length = struct.unpack('<Q', stream.read(8))[0]
            if not 2 <= length <= 64 << 20:
                raise ValueError
            header = json.loads(stream.read(length))
        shapes = {name: entry['shape'] for name, entry in header.items() if name != '__metadata__'}
    except (OSError, ValueError, KeyError, TypeError, struct.error):
        raise ValueError(f'{path.name} is not a readable .safetensors file.') from None
    if any(kind in name for name in shapes for kind in ('lokr_', 'hada_', 'dora_scale')):
        raise ValueError(f'{path.name} is a LoKr, LoHa or DoRA file; only plain LoRA files work.')
    downs = [shape[-1] for name, shape in shapes.items() if ('lora_A' in name or 'lora_down' in name or 'lora.down' in name)
             and 'attention' in name and 'context' not in name and len(shape) == 2]
    for family, width in (('turbo', 3840), ('ideogram', 4608)):
        if downs and downs.count(width) * 2 > len(downs):
            return family
    raise ValueError(f'{path.name} is not a LoRA for {" or ".join(name for name, _ in FAMILIES.values())}.')


def has_sme():
    # a16 is built for processors with SME (Snapdragon X2); without it (X1) the steps run in sd-cli instead.
    try:
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(70))  # PF_ARM_SME_INSTRUCTIONS_AVAILABLE
    except (AttributeError, OSError):
        return False


SME = has_sme()
PROGRESS = re.compile(r'(?:\|\s*|^step )(\d+)/(\d+)')
LINE_END = re.compile(rb'\r|\n|\x1b\[K')


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} must be an integer from {low} to {high}.')
    return value


def engine_lines(stream):
    # A progress line ends with an erase code; its carriage return comes only with the next step.
    pending = b''
    while chunk := stream.read1(4096):
        *lines, pending = LINE_END.split(pending + chunk)
        yield from (line.decode('utf-8', 'replace') for line in lines if line.strip())
    if pending.strip():
        yield pending.decode('utf-8', 'replace')


class Code(str):
    # A piece of script, put in as it is rather than as a string.
    pass


def script(path, text, values):
    parts = text.split('@')
    for i in range(1, len(parts), 2):
        value = values[parts[i]]
        parts[i] = str(value) if isinstance(value, (int, Code)) else json.dumps(
            value.as_posix() if isinstance(value, Path) else value, ensure_ascii=False)
    path.write_text(''.join(parts), encoding='utf-8')
    return path


def keep_prompt(cond, kept):
    # Keeps a read prompt for next time, and only the newest KEEP_PROMPTS of them (each some MB).
    try:
        PROMPTS.mkdir(exist_ok=True)
        part = kept.with_suffix('.part')
        shutil.copyfile(cond, part)
        part.replace(kept)
        for old in sorted(PROMPTS.glob('*.npy'), key=lambda path: path.stat().st_mtime, reverse=True)[KEEP_PROMPTS:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def picture(value, label, kinds=('png', 'jpeg')):
    # A data URL from the page: its bytes, kind and size in pixels.
    if not isinstance(value, str) or not value.startswith('data:image/') or ';base64,' not in value[:40]:
        raise ValueError(f'The {label} must be a PNG or JPEG picture.')
    try:
        data = base64.b64decode(value.split(',', 1)[1], validate=True)
    except ValueError:
        raise ValueError(f'The {label} could not be read.') from None
    if len(data) > MAX_UPLOAD:
        raise ValueError(f'The {label} is larger than 25 MB.')
    size = None
    if data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR':
        kind, size = 'png', struct.unpack('>II', data[16:24])
    elif data[:3] == b'\xff\xd8\xff':
        kind, at = 'jpeg', 2
        while at + 9 < len(data) and data[at] == 0xff:
            marker, length = data[at + 1], struct.unpack('>H', data[at + 2:at + 4])[0]
            if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
                height, width = struct.unpack('>HH', data[at + 5:at + 9])
                size = width, height
                break
            at += 2 + length
    else:
        kind = None
    if kind not in kinds or not size or not all(1 <= side <= 16384 for side in size) or size[0] * size[1] > 64 << 20:
        raise ValueError(f'The {label} must be a PNG{" or JPEG" if "jpeg" in kinds else ""} picture of at most 64 megapixels.')
    return data, kind, size


def options(payload):
    model, ratio, size = (payload.get(key) for key in ('model', 'ratio', 'size'))
    edit = payload.get('mode') == 'edit'
    if not isinstance(model, str) or model not in MODELS or (not edit and (not isinstance(ratio, str) or ratio not in RATIOS)):
        raise ValueError('Choose an installed model and aspect ratio.')
    if type(size) is not int or size not in SIZES:
        raise ValueError('Choose a resolution of 512, 768, 1024, or 2048.')
    prompt = payload.get('prompt')
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 4000 or '\0' in prompt:
        raise ValueError('Enter a prompt of up to 4,000 characters.')
    seed = payload.get('seed')
    uploads = {}
    if edit:
        if not model.startswith('ideogram'):
            raise ValueError('Editing works with Ideogram.')
        photo, kind, (width, height) = picture(payload.get('image'), 'photo')
        uploads['photo'] = (photo, kind)
        if payload.get('mask') is not None:
            uploads['mask'] = (picture(payload['mask'], 'mask', ('png',))[0], 'png')
        ratio = 'photo'
    else:
        width, height = RATIOS[ratio]
    scale = size / max(width, height)
    pixels = lambda side: max(64, round(side * scale / 64) * 64)
    params = dict(model=model, ratio=ratio, size=size, prompt=prompt.strip(), width=pixels(width),
                  height=pixels(height), steps=integer(payload.get('steps'), 1, 20, 'Steps'),
                  seed=secrets.randbelow(2**31) if seed is None else integer(seed, 0, 2**31 - 1, 'Seed'))
    loras = payload.get('loras') or []
    if not isinstance(loras, list) or len(loras) > MAX_LORAS:
        raise ValueError(f'Choose at most {MAX_LORAS} LoRAs.')
    for lora in loras:
        strength = lora.get('strength') if isinstance(lora, dict) else None
        if type(strength) not in (int, float) or not -MAX_STRENGTH <= strength <= MAX_STRENGTH or not isinstance(lora.get('id'), str):
            raise ValueError(f'A LoRA\'s strength must be from -{MAX_STRENGTH:g} to {MAX_STRENGTH:g}.')
    if loras:
        params['loras'] = [dict(id=lora['id'], strength=round(float(lora['strength']), 3)) for lora in loras]
    if edit:
        params['edit'] = 'brush' if 'mask' in uploads else 'prompt'
    return params, uploads


class Studio:
    def __init__(self, engines, gallery=None, scan=None):
        self.engines = engines
        # The first start imports what it finds in the old place, Documents\Models (or --models), once.
        if 'models' not in load_settings() and scan and scan.is_dir() and gallery is None:
            save_settings(models=find_models(scan))
            LOG.info('imported models from %s: %s', scan, ', '.join(load_settings()['models']) or 'none')
        # A gallery given on the command line (tests) is used but not saved.
        self.fixed = gallery is not None
        try:
            saved = load_settings().get('gallery')
        except AttributeError:
            saved = None
        self.gallery = Path(gallery or saved or pictures_folder() / 'Generated Images')
        self.gallery.mkdir(parents=True, exist_ok=True)
        # What a render leaves when the window closes on it. An hour old: not one of another studio, still at work.
        for left in (path for end in SCRATCH for path in self.gallery.glob(f'*-????????{end}')):
            try:
                if time.time() - left.stat().st_mtime > 3600:
                    left.unlink()
            except OSError:
                pass
        self.lock = threading.Lock()
        self.job = None
        self.process = None
        self.cancelled = False
        self.kept = None  # (its start arguments, the process, its lines, when it last finished a job)
        self.pages = {}
        self.empty_since = time.monotonic() + START_GRACE - CLOSE_GRACE

    def seen(self, page, closing=False):
        if not isinstance(page, str) or not PAGE_ID.fullmatch(page):
            return
        with self.lock:
            if closing:
                self.pages.pop(page, None)
                LOG.info('page %s closed; %d open', page[:6], len(self.pages))
            else:
                if page not in self.pages:
                    LOG.info('page %s opened', page[:6])
                self.pages[page] = time.monotonic()
            if not self.pages:
                self.empty_since = time.monotonic()

    def unused(self):
        # True when no page has been open for a while and nothing is rendering.
        now = time.monotonic()
        with self.lock:
            for page, last in list(self.pages.items()):
                if now - last > PAGE_GONE:
                    del self.pages[page]
                    LOG.info('page %s silent for %d s; %d open', page[:6], now - last, len(self.pages))
                    if not self.pages:
                        self.empty_since = now
            running = self.job and self.job['state'] == 'running'
            if running:
                self.empty_since = max(self.empty_since, now)
            return not self.pages and not running and now - self.empty_since > CLOSE_GRACE

    def info(self):
        with self.lock:
            if self.job is None:
                return None
            job = dict(self.job)
            job['elapsed'] = round(job.get('finished', time.monotonic()) - job['started'])
            return job

    def start(self, params, uploads=None):
        uploads = uploads or {}
        label, family, fast, _ = MODELS[params['model']]
        files = load_settings().get('models', {}).get(family)
        if not files:
            raise ValueError(f'{FAMILIES[family][0]} is not imported yet: choose Settings, then Import models.')
        if fast and not SME:
            raise ValueError('Fast needs a Snapdragon X2 (its SME unit); use Ideogram 4.6 dev without Fast.')
        if uploads and not SME:
            raise ValueError('Editing needs a Snapdragon X2 (its SME unit).')
        if fast and not files.get('lora'):
            raise ValueError(f'The fast add-on ({FAST_LORA}) was not found with {FAMILIES[family][0]}: import its folder too.')
        paths = [self.engines / 'sd-cli.exe', *(Path(files[role]) for role in ('model', 'encoder', 'vae'))]
        loras = [(Path(files['lora']), 1.0)] if fast else []
        for lora in params.get('loras', ()):
            entry = load_settings().get('loras', {}).get(lora['id'])
            if not SME:
                raise ValueError('LoRAs need a Snapdragon X2 (its SME unit).')
            if not entry or entry['family'] != family:
                raise ValueError(f'That LoRA is not one for {FAMILIES[family][0]}.')
            lora['name'] = entry['name']
            loras.append((Path(entry['path']), lora['strength']))
        if SME:
            paths += [self.engines / 'a16.exe', *(path for path, _ in loras)]
        paths = [path.resolve() for path in paths]
        strengths = [strength for _, strength in loras]
        for path in paths:
            if not path.is_file():
                where = 'the app\'s engines folder' if path.parent == self.engines.resolve() else str(path.parent)
                raise ValueError(f'Missing file: {path.name} (in {where}). Import the model again if it moved.')
        with self.lock:
            if self.job and self.job['state'] == 'running':
                raise RuntimeError('A render is already running.')
            self.cancelled = False
            self.job = dict(state='running', phase='Loading model', step=0, started=time.monotonic(),
                            settings=params, id=uuid.uuid4().hex)
            thread = threading.Thread(target=self.render, args=(paths, strengths, params, self.job['id'], uploads), daemon=True)
            thread.start()
        return self.info()

    def run(self, args, cwd, output, params):
        # Runs one engine to its end and follows its progress; False if the render was cancelled.
        with self.lock:
            if self.cancelled:
                return False
            self.process = start_engine(args, cwd=cwd)
            proc = self.process
        with proc.stdout:
            for line in engine_lines(proc.stdout):
                output.append(line.strip())
                step = PROGRESS.search(line)
                with self.lock:
                    if self.cancelled:
                        continue
                    if 'sampling started' in line:
                        self.job['phase'] = 'Denoising'
                    elif 'sample completed' in line:
                        self.job['phase'] = 'Decoding image'
                        self.job['step'] = params['steps']
                    elif step and self.job['phase'] == 'Denoising':
                        self.job['step'] = min(int(step[1]), params['steps'])
        code = proc.wait()
        with self.lock:
            if self.cancelled:
                return False
        if code:
            raise RuntimeError(next((line for line in reversed(output) if '[E]' in line),
                                    output[-1] if output and Path(args[0]).name == 'a16.exe' else f'The local engine failed (exit code {code}).'))
        return True

    def run_kept(self, start, cwd, job, output, params):
        # Like `run`, through the a16 process that keeps the model loaded: started when there is none, or none for these
        # settings, or it has been idle so long that it is about to end itself.
        with self.lock:
            if self.cancelled:
                return False
            kept = self.kept
            if kept and (kept[0] != start or kept[1].poll() is not None or time.monotonic() - kept[3] > KEEP_LOADED - 10):
                if kept[1].poll() is None:
                    kept[1].kill()
                kept = self.kept = None
            if kept is None:
                self.job['phase'] = 'Loading model'
                proc = start_engine([*start, f'idle={KEEP_LOADED}'], cwd=cwd, stdin=subprocess.PIPE)
                kept = self.kept = [start, proc, engine_lines(proc.stdout), time.monotonic()]
            self.process = kept[1]
        try:
            kept[1].stdin.write(('\t'.join(str(arg) for arg in job) + '\n').encode('utf-8'))
            kept[1].stdin.flush()
        except OSError:
            pass
        for line in kept[2]:
            line = line.strip()
            output.append(line)
            if line == 'ready':
                self.phase('Denoising')
            if line == 'done' or line.startswith('error:'):
                kept[3] = time.monotonic()
                with self.lock:
                    if self.cancelled:
                        return False
                if line == 'done':
                    return True
                raise RuntimeError(line.removeprefix('error: '))
            step = PROGRESS.search(line)
            with self.lock:
                if not self.cancelled and step and self.job['phase'] == 'Denoising':
                    self.job['step'] = min(int(step[1]), params['steps'])
        # it ended: cancelled (killed), or failed
        with self.lock:
            self.kept = None
            if self.cancelled:
                return False
        raise RuntimeError(output[-1] if output else 'The a16 engine stopped.')

    def phase(self, name, step=0):
        with self.lock:
            if not self.cancelled:
                self.job.update(phase=name, step=step)

    def render_a16(self, paths, strengths, params, image, output, uploads):
        cli, model, encoder, vae, engine, *loras = paths
        family, scheduler = SCRIPTS[MODELS[params['model']][1]]
        with tempfile.TemporaryDirectory(prefix='image-studio-', ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            values = {key.upper(): params[key] for key in ('prompt', 'width', 'height', 'steps', 'seed')}
            values |= dict(FAMILY=family, SCHEDULER=scheduler, MODEL=model, ENCODER=encoder, VAE=vae, IMAGE=image, COND=folder / 'cond.npy',
                           SIGMAS=folder / 'sigmas.npy', NOISE=folder / 'noise.npy', LATENT=folder / 'latent.npy',
                           REF=folder / 'ref.npy', CELLS_W=params['width'] // 16, CELLS_H=params['height'] // 16,
                           TILING=Code(tiling(params['width'], params['height'])),
                           EDIT=Code(''), VAE_BACKEND='GPUOpenCL' if 'photo' in uploads else 'cpu')
            if 'photo' in uploads and 'keep' not in params['prompt'].lower():
                # Ideogram follows an edit far better when told so (tested: a bus turned into a taxi only with it).
                values['PROMPT'] = params['prompt'].rstrip() + (' ' if params['prompt'].rstrip()[-1:] in '.!?' else '. ') \
                    + 'Keep everything else the same.'
            for name, (data, kind) in uploads.items():
                values[name.upper()] = folder / f'{name}.{"jpg" if kind == "jpeg" else "png"}'
                values[name.upper()].write_bytes(data)
            if 'photo' in uploads:
                values['EDIT'] = Code(script(folder / 'edit.part', EDIT, values).read_text(encoding='utf-8'))
            key = hashlib.sha256(json.dumps([str(encoder), values['PROMPT'], params['width'], params['height']]).encode()).hexdigest()
            kept = PROMPTS / f'{key}.npy'
            if kept.is_file():
                os.utime(kept)
                values['COND'] = kept
                values['READ'] = Code(script(folder / 'read.part', READ_KEPT, values).read_text(encoding='utf-8'))
            else:
                values['READ'] = Code(script(folder / 'read.part', READ, values).read_text(encoding='utf-8'))
            sd = lambda name, text: [cli, *THREADS, '-M', 'dgl', '--script', script(folder / name, text, values)]
            self.phase(('Reading photo' if 'photo' in uploads else 'Preparing') if kept.is_file()
                       else 'Reading photo and prompt' if 'photo' in uploads else 'Reading prompt')
            if not self.run(sd('prepare.dgl', PREPARE), cli.parent, output, params):
                return False
            if not kept.is_file():
                keep_prompt(values['COND'], kept)
            self.phase('Denoising')
            start = [engine, 'draw', 'serve', f'model={model}',
                     *(part for path, strength in zip(loras, strengths) for part in (f'lora={path}', f'strength={strength}'))]
            job = [f'cond={values["COND"]}', f'start={values["NOISE"]}', f'sigmas={values["SIGMAS"]}', f'out={values["LATENT"]}',
                   *([f'ref={values["REF"]}'] if 'photo' in uploads else [])]
            if not self.run_kept(start, engine.parent, job, output, params):
                return False
            self.phase('Decoding image', params['steps'])
            return self.run(sd('decode.dgl', DECODE_MASKED if 'mask' in uploads else DECODE), cli.parent, output, params)

    def render_sd(self, paths, params, image, prompt_file, output):
        prompt_file.write_text(params['prompt'], encoding='utf-8')
        cli, model, encoder, vae = paths
        args = [cli, *THREADS, '--backend', 'te=cpu,vae=GPUOpenCL,diffusion=GPUOpenCL',
                '--diffusion-model', model, '--llm', encoder, '--vae', vae,
                '--prompt-file', prompt_file, '--output', image, '--cfg-scale', '1.0',
                '--sampling-method', 'euler', '--attn-type', 'off,diffusion=flash', '--mmap',
                # about half the decoding time (Z-Image at 1024: 66 s instead of 141), within 3 in 255
                '--conv-direct', 'auto,vae=on']
        for key in ('width', 'height', 'steps', 'seed'):
            args += [f'--{key}', params[key]]
        if max(params['width'], params['height']) >= 768:
            args += ['--vae-tiling', '--vae-tile-size', '512x512']
        if max(params['width'], params['height']) > 1024:
            # About half the tiles to decode at 2K, compared with the default overlap of 0.5.
            args += ['--vae-tile-overlap', '0.25']
        return self.run(args, cli.parent, output, params)

    def render(self, paths, strengths, params, job_id, uploads):
        filename = f'{params["model"]}-{time.strftime("%Y%m%d-%H%M%S")}-{job_id[:8]}.png'
        target = self.gallery / filename
        image, prompt_file, record = (target.with_suffix(end) for end in SCRATCH)
        output = deque(maxlen=12)
        result = {}
        LOG.info('render %s: %s %dx%d, %d steps, %s', job_id[:8], params['model'], params['width'], params['height'],
                 params['steps'], ', '.join([params.get('edit', 'new picture'), *(f'{lora["name"]} at {lora["strength"]:g}' for lora in params.get('loras', ()))]))
        try:
            if SME:
                finished = self.render_a16(paths, strengths, params, image, output, uploads)
            else:
                finished = self.render_sd(paths, params, image, prompt_file, output)
            if not finished:
                return
            with self.lock:
                if self.cancelled:
                    return
                if not image.is_file():
                    raise RuntimeError(next((line for line in reversed(output) if '[E]' in line),
                                            'The local engine did not save an image.'))
                with image.open('rb') as stream:
                    header = stream.read(24)
                if len(header) != 24 or header[:8] != b'\x89PNG\r\n\x1a\n' or struct.unpack('>II', header[16:24]) != (params['width'], params['height']):
                    raise RuntimeError('The engine returned an image with unexpected dimensions.')
                record.write_text(json.dumps(params, ensure_ascii=False), encoding='utf-8')
                record.replace(target.with_suffix('.json'))
                image.replace(target)
                result = dict(state='done', phase='Saved', image=f'/images/{filename}')
        except (OSError, RuntimeError) as error:
            LOG.warning('render %s failed: %s; last engine lines: %s', job_id[:8], error, ' | '.join(output))
            result = dict(state='error', phase='Render failed', error=str(error))
        except Exception as error:
            LOG.exception('render %s failed', job_id[:8])
            result = dict(state='error', phase='Render failed', error=f'The studio failed: {error}')
        finally:
            for scratch in (image, prompt_file, record):
                try:
                    scratch.unlink(missing_ok=True)
                except OSError:
                    pass
            with self.lock:
                self.process = None
                self.job.update(result or dict(state='cancelled', phase='Cancelled'), finished=time.monotonic())
                LOG.info('render %s: %s', job_id[:8], self.job['state'])

    def cancel(self):
        with self.lock:
            if self.job and self.job['state'] == 'running' and not self.cancelled:
                self.cancelled = True
                self.job['phase'] = 'Cancelling'
                LOG.info('render %s: stopping', self.job['id'][:8])
                if self.process and self.process.poll() is None:
                    self.process.kill()

    def set_gallery(self, folder):
        folder = Path(str(folder or '').strip().strip('"')).expanduser()
        if not folder.is_absolute():
            raise ValueError('Choose a full folder path, like C:\\Users\\you\\Pictures\\Generated Images.')
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / '.studio-write-test'
            probe.write_bytes(b'')
            probe.unlink()
        except OSError as error:
            raise ValueError(f'The studio cannot save pictures there: {error.strerror or error}.')
        with self.lock:
            if self.job and self.job['state'] == 'running':
                raise RuntimeError('Change the folder when the render has finished.')
            self.gallery = folder
            if not self.fixed:
                save_settings(gallery=str(folder))
        LOG.info('gallery folder: %s', folder)
        return {'gallery': str(folder)}

    def delete(self, name):
        if not isinstance(name, str) or not FILE_NAME.fullmatch(name):
            raise ValueError('Unknown picture.')
        with self.lock:
            if self.job and self.job['state'] == 'running' and self.job.get('image', '').endswith(name):
                raise RuntimeError('That picture is being made.')
            target = self.gallery / name
        if not target.is_file():
            raise ValueError('That picture is already gone.')
        recycle([target, target.with_suffix('.json')])
        LOG.info('deleted %s (Recycle Bin)', name)
        return {'ok': True}

    def models(self):
        saved = load_settings().get('models', {})
        return {'models': {key: dict(label=label, ready=bool(saved.get(family)) and (not fast or (SME and bool(saved[family].get('lora')))))
                           for key, (label, family, fast, _) in MODELS.items()}, 'sme': SME,
                'families': {family: dict(name=name, files=saved.get(family)) for family, (name, _) in FAMILIES.items()},
                'engines': str(self.engines), 'engines_ready': all((self.engines / n).is_file() for n in ('sd-cli.exe', 'a16.exe'))}

    def import_models(self, folder):
        folder = Path(str(folder or '').strip().strip('"')).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError('Choose a folder that holds model files.')
        found = find_models(folder)
        if not found:
            names = ', '.join(name for _, files in FAMILIES.values() for name in files.values())
            raise ValueError(f'No complete model in that folder (looked {IMPORT_DEPTH} folders down for: {names}).')
        models = load_settings().get('models', {})
        for family, roles in found.items():
            # A later import without the add-on keeps the one already known.
            if 'lora' not in roles and models.get(family, {}).get('lora'):
                roles['lora'] = models[family]['lora']
            models[family] = roles
        save_settings(models=models)
        LOG.info('imported from %s: %s', folder, ', '.join(found))
        return {**self.models(), 'imported': [FAMILIES[family][0] for family in found]}

    def forget_model(self, family):
        if family not in FAMILIES:
            raise ValueError('Unknown model.')
        models = load_settings().get('models', {})
        models.pop(family, None)
        save_settings(models=models)
        LOG.info('forgot %s (its files are kept)', family)
        return self.models()

    def loras(self):
        return {'loras': [dict(id=key, name=entry['name'], file=Path(entry['path']).name, family=entry['family'], ready=Path(entry['path']).is_file())
                          for key, entry in load_settings().get('loras', {}).items()]}

    def add_loras(self, files):
        # LoRA files stay where they are, like the models; the studio keeps their names and which model they are for.
        if not isinstance(files, list) or not 1 <= len(files) <= 50:
            raise ValueError('Choose LoRA files.')
        loras, added, problems = load_settings().get('loras', {}), [], []
        for file in files:
            path = Path(str(file)).expanduser()
            try:
                if not path.is_absolute() or path.suffix.lower() != '.safetensors' or not path.is_file():
                    raise ValueError(f'{path.name} is not a .safetensors file.')
                if path.name.lower() == FAST_LORA.lower():
                    raise ValueError(f'{path.name} is what Ideogram\'s Fast already uses.')
                key = hashlib.sha256(str(path.resolve()).lower().encode()).hexdigest()[:12]
                loras[key] = dict(name=loras.get(key, {}).get('name', path.stem), path=str(path.resolve()), family=lora_family(path))
                added.append(key)
            except ValueError as error:
                problems.append(str(error))
        if not added:
            raise ValueError(' '.join(problems))
        save_settings(loras=loras)
        LOG.info('added LoRAs: %s', ', '.join(loras[key]['name'] for key in added))
        return {**self.loras(), 'added': added, 'problems': problems}

    def forget_lora(self, key):
        loras = load_settings().get('loras', {})
        if not isinstance(key, str) or key not in loras:
            raise ValueError('Unknown LoRA.')
        LOG.info('forgot LoRA %s (its file is kept)', loras.pop(key)['name'])
        save_settings(loras=loras)
        return self.loras()

    def rename_lora(self, key, name):
        # Only the name the studio shows: the file keeps its own. An empty name gives the file's back.
        loras = load_settings().get('loras', {})
        if not isinstance(key, str) or key not in loras:
            raise ValueError('Unknown LoRA.')
        if not isinstance(name, str) or len(name) > 80 or not name.isprintable():
            raise ValueError('Use a name of at most 80 characters.')
        loras[key]['name'] = name.strip() or Path(loras[key]['path']).stem
        save_settings(loras=loras)
        return self.loras()

    def images(self):
        entries = []
        paths = sorted(self.gallery.glob('*.png'), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in [path for path in paths if FILE_NAME.fullmatch(path.name)][:24]:
            try:
                settings = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                settings = None
            entries.append(dict(url=f'/images/{path.name}', name=path.name, settings=settings))
        return entries


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_data(self, data, media_type, code=200):
        self.send_response(code)
        self.send_header('Content-Type', media_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, code=200):
        self.send_data(json.dumps(data).encode(), 'application/json; charset=utf-8', code)

    def do_GET(self):
        if self.headers.get('Host') != self.server.host:
            return self.send_json({'error': 'Invalid host.'}, 403)
        route = unquote(urlsplit(self.path).path)
        studio = self.server.studio
        if route == '/api/health':
            return self.send_json({'service': 'local-image-studio'})
        if route == '/api/settings':
            return self.send_json({'gallery': str(studio.gallery), 'fixed': studio.fixed})
        if route == '/api/models':
            return self.send_json(studio.models())
        if route == '/api/loras':
            return self.send_json(studio.loras())
        if route == '/api/state':
            studio.seen(parse_qs(urlsplit(self.path).query).get('page', [''])[0])
            return self.send_json({'job': studio.info(), 'images': studio.images()})
        static = {'/': 'index.html', '/studio.css': 'studio.css', '/studio.js': 'studio.js'}
        if route in static:
            path = ASSETS / static[route]
        elif route.startswith('/images/') and FILE_NAME.fullmatch(route[8:]):
            path = studio.gallery / route[8:]
        else:
            return self.send_json({'error': 'File not found.'}, 404)
        try:
            self.send_data(path.read_bytes(), mimetypes.guess_type(path)[0] or 'application/octet-stream')
        except FileNotFoundError:
            self.send_json({'error': 'File not found.'}, 404)

    def do_POST(self):
        if (self.headers.get('Host') != self.server.host or self.headers.get('Origin') != self.server.url
                or self.headers.get_content_type() != 'application/json'):
            return self.send_json({'error': 'This action must originate from the local studio.'}, 403)
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 1 <= length <= (80 << 20 if self.path == '/api/generate' else 32000):
                raise ValueError('Invalid request size.')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('Invalid settings.')
            if self.path == '/api/generate':
                return self.send_json(self.server.studio.start(*options(payload)), 202)
            if self.path == '/api/closed':
                self.server.studio.seen(payload.get('page'), closing=True)
                return self.send_json({'ok': True})
            if self.path == '/api/settings':
                return self.send_json(self.server.studio.set_gallery(payload.get('gallery')))
            if self.path == '/api/import':
                return self.send_json(self.server.studio.import_models(payload.get('folder')))
            if self.path == '/api/forget':
                return self.send_json(self.server.studio.forget_model(payload.get('family')))
            if self.path == '/api/add-loras':
                return self.send_json(self.server.studio.add_loras(payload.get('files')))
            if self.path == '/api/forget-lora':
                return self.send_json(self.server.studio.forget_lora(payload.get('id')))
            if self.path == '/api/rename-lora':
                return self.send_json(self.server.studio.rename_lora(payload.get('id'), payload.get('name')))
            if self.path == '/api/choose-loras':
                try:
                    return self.send_json({'files': choose_files('LoRA files')})
                except Exception as error:
                    LOG.warning('file picker failed: %r', error)
                    raise RuntimeError('The file picker did not open.')
            if self.path == '/api/choose-folder':
                models = payload.get('purpose') == 'models'
                try:
                    chosen = choose_folder(Path.home() / 'Documents' if models else self.server.studio.gallery,
                                           'Folder with model files' if models else 'Folder for generated pictures')
                except Exception as error:  # no Tk, or it failed: the path can still be typed
                    LOG.warning('folder picker failed: %r', error)
                    raise RuntimeError('The folder picker did not open; type the folder path instead.')
                return self.send_json({'gallery': str(Path(chosen)) if chosen else None})
            if self.path == '/api/delete':
                return self.send_json(self.server.studio.delete(payload.get('name')))
            if self.path == '/api/cancel':
                self.server.studio.cancel()
                return self.send_json({'ok': True})
            self.send_json({'error': 'Unknown action.'}, 404)
        except (ValueError, UnicodeError) as error:
            LOG.info('refused %s: %s', self.path, error)
            self.send_json({'error': str(error)}, 400)
        except RuntimeError as error:
            self.send_json({'error': str(error)}, 409)


class Server(ThreadingHTTPServer):
    # One studio per port: Windows would otherwise let a second copy bind the same port and share its requests.
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(threadName)s %(message)s', handlers=[
        logging.handlers.RotatingFileHandler(HERE / 'studio.log', maxBytes=1 << 20, backupCount=1, encoding='utf-8')])
    threading.excepthook = lambda a: LOG.error('thread %s failed', a.thread.name if a.thread else '?',
                                               exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', type=Path, default=Path.home() / 'Documents' / 'Models',
                        help='where the first start looks for models to import (once)')
    parser.add_argument('--engines', type=Path, default=engines_folder())
    parser.add_argument('--port', type=int, default=7868)
    parser.add_argument('--open', action='store_true')
    parser.add_argument('--gallery', type=Path, help='a folder for pictures, not saved as the setting (for tests)')
    parser.add_argument('--parent', type=int, help='the desktop app\'s process: the studio ends with it, not with its pages')
    args = parser.parse_args()
    host = f'127.0.0.1:{args.port}'
    url = f'http://{host}'
    try:
        server = Server(('127.0.0.1', args.port), Handler)
    except OSError:
        if args.open:
            with urlopen(f'{url}/api/health', timeout=2) as response:
                if json.load(response).get('service') == 'local-image-studio':
                    webbrowser.open(url)
                    return
        raise
    with server:
        server.host, server.url, server.studio = host, url, Studio(args.engines.resolve(), args.gallery, args.models)
        if args.open:
            threading.Timer(0.35, lambda: webbrowser.open(url)).start()

        def watch():
            if args.parent:
                # SYNCHRONIZE access, then wait for the app to end, however it ends.
                handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, args.parent)
                if handle:
                    ctypes.windll.kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
                LOG.info('stopping: the desktop app ended')
                server.studio.cancel()
                server.shutdown()
                return
            while not server.studio.unused():
                time.sleep(2)
            LOG.info('stopping: no studio page open (pages closed or silent for %d s)', PAGE_GONE)
            server.shutdown()
        threading.Thread(target=watch, daemon=True).start()
        LOG.info('studio started at %s (pid %d)', url, os.getpid())
        try:
            server.serve_forever()
        finally:
            server.studio.cancel()
            LOG.info('studio stopped')


if __name__ == '__main__':
    main()
