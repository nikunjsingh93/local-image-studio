'use strict';
const byId = (id) => document.getElementById(id);
const labels = {turbo: 'Z-Image-Turbo', ideogram: 'Ideogram 4.6 dev', 'ideogram-fast': 'Ideogram 4.6 dev · Fast'};
const defaults = {turbo: 6, ideogram: 8, 'ideogram-fast': 2};
// Both models' steps run in a16 where the processor has SME (the server says), else in sd-cli on the GPU.
let sme = true;
// The owner's LoRAs as the server knows them, and for each one chosen on this page its strength.
let loras = [];
const chosenLoras = new Map(), strengths = new Map(), maxLoras = 4;
// Without SME: seconds on this laptop's GPU, fitted to measured renders. With m = megapixels, a step takes
// m * linear + m * m * square, and decoding takes m * decode (with fewer tiles above 1024 px).
// Decoding uses direct convolution, about half the time it took before (Z-Image at 1024: 66 s instead of 141).
const speed = {
  turbo: {linear: 18.7, square: 12.3, decode: 66, decodeLarge: 47},
  // sd-cli on the GPU, used without SME only: steps fitted to 512 and 1024 px (7.5 and 94 s); 2048 is calculated.
  ideogram: {linear: 8.67, square: 85.3, decode: 32, decodeLarge: 22},
};
// Editing: the photo shown in the editor (a canvas), and whether the brush erases.
let mode = 'create', photo = null, erasing = false, view = 'editor';
const photoLimit = 2048;
const sample = 'A candid 35mm wildlife photograph of a red fox at the edge of a misty pine forest. Soft sunrise light, damp fur, muted natural colors, documentary photography.';
// This page's name for the server, which stops once no page of the studio is open.
const page = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join('');
let currentSettings, displayedJob, imageList = null, busy = false, posting = false, failures = 0, shownName = null;
const stoppedMessage = 'Local Image Studio has stopped. Start it again with “Open Image Studio”; your pictures are saved.';

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'The studio could not complete the request.');
  return data;
}

function showError(message = '') {
  const error = byId('error');
  error.hidden = !message;
  error.textContent = message;
}

function refreshDimensions() {
  const editing = mode === 'edit';
  for (const option of byId('model').options) option.disabled = (editing && !option.value.startsWith('ideogram')) || option.dataset.missing === '1';
  if (byId('model').selectedOptions[0]?.disabled) {
    const next = [...byId('model').options].find((option) => !option.disabled);
    if (next) { byId('model').value = next.value; byId('steps').value = defaults[next.value]; }
  }
  const [w, h] = editing && photo ? [photo.width, photo.height] : byId('ratio').value.split(':').map(Number);
  const scale = Number(byId('size').value) / Math.max(w, h);
  const round = (side) => {
    const value = side * scale / 64;
    const floor = Math.floor(value);
    return (value % 1 === .5 && floor % 2 === 0 ? floor : Math.round(value)) * 64;
  };
  byId('dimensions').textContent = editing && !photo ? 'Choose a photo to edit' : `${round(w)} × ${round(h)} native`;
  const model = byId('model').value;
  const steps = byId('steps').valueAsNumber;
  const rate = speed[model];
  let hint = `${defaults[model]} steps recommended`;
  const m = round(w) * round(h) / 2 ** 20;
  if (model.startsWith('ideogram') && sme && steps > 0) {
    // a16, fitted to 512 and 1024 px: a step, and decoding the whole picture at once on the GPU (8 steps at 1024 took 111 s;
    // a prompt read before takes about 9 s less). An edit has a quarter more tokens (the photo's) and reads the photo first.
    // Above 1 megapixel attention costs more than its square (45 s a step at 3), and the picture and an edit's photo go through the GPU in tiles.
    const t = editing ? m * 1.25 : m;
    const step = t * 9.33 + t * t * 0.25 + (t > 1 ? 3.7 * (t - 1) ** 2 : 0);
    const large = Number(byId('size').value) > 1024;
    const seconds = 14 + steps * step + 3 + m * (large ? 22 : 16.5) + (editing ? 2 + m * (large ? 15 : 6) : 0);
    hint += seconds < 90 ? ` · about ${Math.round(seconds / 5) * 5} s` : ` · about ${(seconds / 60).toFixed(1)} min`;
  } else if (model === 'turbo' && sme && steps > 0) {
    // a16 too: 1.5 s a step at 512, 7.5 at 1024, 39 at 2048 x 1536, and the larger decoder.
    const step = m * 5.6 + m * m * 1.9 + (m > 1 ? 1.3 * (m - 1) ** 2 : 0);
    const seconds = 6 + steps * step + m * (m > 1 ? 36 : 30);
    hint += seconds < 90 ? ` · about ${Math.round(seconds / 5) * 5} s` : ` · about ${(seconds / 60).toFixed(1)} min`;
  } else if (rate && steps > 0) {
    const decode = Number(byId('size').value) > 1024 ? rate.decodeLarge : rate.decode;
    const seconds = 12 + steps * (m * rate.linear + m * m * rate.square) + m * decode;
    hint += ` · about ${Math.max(1, Math.round(seconds / 60))} min`;
  }
  byId('hint').textContent = hint;
  showLoras();
}

const familyOf = (model) => model.startsWith('ideogram') ? 'ideogram' : model;
const lorasInUse = () => loras.filter((entry) => entry.family === familyOf(byId('model').value) && chosenLoras.get(entry.id) && entry.ready);

// The LoRAs made for the chosen model, each with a tick, its strength and buttons that rename it and take it off the list.
function showLoras() {
  const family = familyOf(byId('model').value);
  const fitting = loras.filter((entry) => entry.family === family);
  const key = JSON.stringify([family, sme, fitting]);
  const used = lorasInUse().length;
  byId('lora-count').textContent = used ? `· ${used} in use` : '';
  byId('add-loras').disabled = !sme;
  if (byId('lora-list').dataset.key === key) return;
  byId('lora-list').dataset.key = key;
  byId('lora-list').replaceChildren(...fitting.map((entry) => {
    const item = document.createElement('li');
    const label = document.createElement('label'), tick = document.createElement('input'), name = document.createElement('span');
    tick.type = 'checkbox';
    tick.checked = Boolean(chosenLoras.get(entry.id)) && entry.ready;
    tick.disabled = !entry.ready || !sme;
    tick.onchange = () => {
      if (tick.checked && lorasInUse().length >= maxLoras) { tick.checked = false; loraNote(`At most ${maxLoras} at a time.`); return; }
      chosenLoras.set(entry.id, tick.checked);
      showLoras();
    };
    name.textContent = entry.name + (entry.ready ? '' : ' (file missing)');
    name.title = `${name.textContent}\n${entry.file}`;
    label.append(tick, name);
    const strength = document.createElement('input');
    strength.type = 'number';
    Object.assign(strength, {min: -2, max: 2, step: 0.05, required: true, value: strengths.get(entry.id) ?? 1, ariaLabel: `Strength of ${entry.name}`});
    strength.oninput = () => { if (Number.isFinite(strength.valueAsNumber)) strengths.set(entry.id, strength.valueAsNumber); };
    const rename = document.createElement('button');
    rename.type = 'button';
    rename.textContent = '✎';
    rename.title = rename.ariaLabel = `Rename ${entry.name} in this list (the file keeps its name)`;
    rename.onclick = () => renameLora(item, entry);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = '✕';
    remove.title = remove.ariaLabel = `Take ${entry.name} off the list (the file is kept)`;
    remove.onclick = async () => {
      try { loras = (await api('/api/forget-lora', {id: entry.id})).loras; showLoras(); } catch (error) { loraNote(error.message); }
    };
    item.append(label, strength, rename, remove);
    return item;
  }));
}

// Puts a box for the new name in the LoRA's place: Enter or leaving it saves, Escape does not, and an empty one gives the file's name back.
function renameLora(item, entry) {
  const box = document.createElement('input');
  let open = true;
  box.className = 'rename';
  Object.assign(box, {type: 'text', maxLength: 80, value: entry.name, placeholder: entry.file, ariaLabel: `New name for ${entry.name}`});
  const close = async (save) => {
    if (!open) return;
    open = false;
    try {
      if (save && box.value.trim() !== entry.name) loras = (await api('/api/rename-lora', {id: entry.id, name: box.value})).loras;
    } catch (error) { loraNote(error.message); }
    byId('lora-list').dataset.key = '';
    showLoras();
  };
  box.onkeydown = (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    event.preventDefault();  // Enter would start a picture.
    close(event.key === 'Enter');
  };
  box.onblur = () => close(true);
  item.replaceChildren(box);
  box.focus();
  box.select();
}

function loraNote(text) { byId('lora-note').textContent = text; }

async function addLoras(files) {
  const result = await api('/api/add-loras', {files});
  loras = result.loras;
  const names = (family) => loras.filter((entry) => result.added.includes(entry.id) && entry.family === family).map((entry) => entry.name);
  const here = familyOf(byId('model').value), other = here === 'turbo' ? 'ideogram' : 'turbo';
  for (const entry of loras) if (result.added.includes(entry.id) && entry.family === here && lorasInUse().length < maxLoras) chosenLoras.set(entry.id, true);
  loraNote([names(here).length && `Added ${names(here).join(', ')}.`,
    names(other).length && `Added for ${labels[other]}: ${names(other).join(', ')} (choose that model to see it).`,
    ...result.problems].filter(Boolean).join(' '));
  showLoras();
}

function preview(url, settings, name) {
  currentSettings = settings;
  const image = byId('image');
  image.hidden = false;
  image.src = url;
  image.alt = settings?.prompt || 'Locally generated image';
  byId('empty').hidden = true;
  const kind = settings?.edit ? ` · ${settings.edit === 'brush' ? 'Brush edit' : 'Edit'}` : '';
  const withLoras = settings?.loras?.length ? ` · ${settings.loras.map((lora) => `${lora.name} ${lora.strength}`).join(', ')}` : '';
  byId('caption').textContent = settings ? `${labels[settings.model]}${kind}${withLoras} · ${settings.width} × ${settings.height} · Seed ${settings.seed}` : name;
  byId('download').href = url;
  byId('download').download = name;
  byId('download').hidden = false;
  byId('reuse').hidden = !settings;
  byId('edit-this').hidden = false;
  shownName = url.startsWith('/images/') ? name : null;
  byId('delete-shown').hidden = !shownName;
  showView('result');
}

function showView(which) {
  view = which;
  const editor = mode === 'edit' && photo && which === 'editor';
  byId('editor').hidden = !editor;
  byId('image').style.display = editor ? 'none' : '';
  if (editor) byId('empty').hidden = true;
  byId('show-photo').hidden = !(mode === 'edit' && photo && !editor);
}

function setMode(next) {
  mode = next;
  byId('mode-create').setAttribute('aria-selected', String(mode === 'create'));
  byId('mode-edit').setAttribute('aria-selected', String(mode === 'edit'));
  byId('edit-tools').hidden = mode !== 'edit';
  byId('ratio-box').hidden = mode === 'edit';
  byId('generate-label').textContent = mode === 'edit' ? 'Edit image' : 'Generate image';
  byId('prompt').placeholder = mode === 'edit' ? 'Name the thing and the change, e.g. “Replace the white bus on the right with a yellow taxi” or “Make it snow”…'
    : 'Describe the subject, lighting, and composition…';
  showView(mode === 'edit' && photo ? 'editor' : 'result');
  refreshDimensions();
}

// Puts a picture (an <img> that has loaded) in the editor, at most photoLimit px on its long edge, with an empty mask.
function loadPhoto(image) {
  showError();
  const scale = Math.min(1, photoLimit / Math.max(image.naturalWidth, image.naturalHeight));
  const width = Math.max(1, Math.round(image.naturalWidth * scale)), height = Math.max(1, Math.round(image.naturalHeight * scale));
  for (const canvas of [byId('photo-canvas'), byId('mask-canvas')]) { canvas.width = width; canvas.height = height; }
  byId('photo-canvas').getContext('2d').drawImage(image, 0, 0, width, height);
  photo = {width, height, painted: false};
  setMode('edit');
  showView('editor');
}

function openPhoto(url) {
  const image = new Image();
  image.onload = () => loadPhoto(image);
  image.onerror = () => showError('That picture could not be opened. Choose a PNG or JPEG.');
  image.src = url;
}

// The painted area as a black-and-white PNG (white = change), or null if nothing is painted.
function maskData() {
  if (!photo?.painted) return null;
  const source = byId('mask-canvas'), out = document.createElement('canvas');
  out.width = source.width; out.height = source.height;
  const pixels = source.getContext('2d').getImageData(0, 0, source.width, source.height);
  let any = false;
  for (let i = 0; i < pixels.data.length; i += 4) {
    const on = pixels.data[i + 3] > 20;
    any ||= on;
    pixels.data[i] = pixels.data[i + 1] = pixels.data[i + 2] = on ? 255 : 0;
    pixels.data[i + 3] = 255;
  }
  if (!any) return null;
  out.getContext('2d').putImageData(pixels, 0, 0);
  return out.toDataURL('image/png');
}

function brushHint() {
  byId('brush-hint').textContent = photo?.painted
    ? 'Only the painted parts change; the rest stays exactly as it is.'
    : 'Paint over what to change; the rest stays as it is. Paint nothing to change the whole photo by the prompt.';
}

function setupBrush() {
  const canvas = byId('mask-canvas'), context = canvas.getContext('2d');
  let last = null;
  const point = (event) => {
    const box = canvas.getBoundingClientRect();
    return [(event.clientX - box.left) * canvas.width / box.width, (event.clientY - box.top) * canvas.width / box.width];
  };
  const stroke = (from, to) => {
    const box = canvas.getBoundingClientRect();
    context.globalCompositeOperation = erasing ? 'destination-out' : 'source-over';
    context.strokeStyle = context.fillStyle = '#ff3b3b';
    context.lineCap = context.lineJoin = 'round';
    context.lineWidth = byId('brush').valueAsNumber * canvas.width / box.width;
    context.beginPath();
    context.moveTo(...from);
    context.lineTo(...to);
    context.stroke();
    if (!erasing && photo && !photo.painted) { photo.painted = true; brushHint(); }
  };
  canvas.addEventListener('pointerdown', (event) => {
    if (busy) return;
    canvas.setPointerCapture(event.pointerId);
    last = point(event);
    stroke(last, last);
  });
  canvas.addEventListener('pointermove', (event) => {
    if (!last) return;
    const next = point(event);
    stroke(last, next);
    last = next;
  });
  for (const name of ['pointerup', 'pointercancel']) canvas.addEventListener(name, () => { last = null; });
}

function updateGallery(images) {
  const key = images.map((entry) => entry.name).join('|');
  if (imageList === key) return;
  imageList = key;
  const cards = images.map((entry) => {
    const wrap = document.createElement('div');
    wrap.className = 'tile-wrap';
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'remove';
    remove.textContent = '✕';
    remove.title = remove.ariaLabel = 'Delete this picture';
    remove.onclick = () => deletePicture(entry.name);
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'tile';
    const image = document.createElement('img');
    image.loading = 'lazy';
    image.src = entry.url;
    image.alt = entry.settings?.prompt || entry.name;
    const title = document.createElement('span');
    title.textContent = entry.settings ? labels[entry.settings.model] : entry.name;
    card.append(image, title);
    card.onclick = () => {
      preview(entry.url, entry.settings, entry.name);
      byId('create').scrollIntoView({behavior: 'smooth'});
    };
    wrap.append(card, remove);
    return wrap;
  });
  byId('images').replaceChildren(...cards);
}

function renderState(job) {
  busy = job?.state === 'running';
  byId('generate').disabled = busy || posting;
  byId('stop').hidden = !busy;
  byId('stop').disabled = job?.phase === 'Cancelling';
  byId('progress').hidden = !job;
  if (!job) return;
  const status = byId('status');
  const time = `${Math.floor(job.elapsed / 60)}:${String(job.elapsed % 60).padStart(2, '0')}`;
  status.textContent = `${job.phase}${job.phase === 'Denoising' ? ` ${job.step}/${job.settings.steps}` : ''} · ${time}`;
  const bar = byId('bar');
  if (job.state === 'done') bar.value = 1;
  else if (job.phase === 'Denoising') bar.value = job.step / job.settings.steps;
  else if (busy) bar.removeAttribute('value');
  else bar.value = 0;
  if (job.state === 'error') showError(job.error);
  if (job.state === 'done' && displayedJob !== job.id) {
    displayedJob = job.id;
    preview(job.image, job.settings, job.image.split('/').pop());
  }
}

async function poll() {
  try {
    const state = await api(`/api/state?page=${page}`);
    renderState(state.job);
    updateGallery(state.images);
    failures = 0;
    if (byId('error').textContent === stoppedMessage) showError();
  } catch (error) {
    // One missed answer is not a stopped studio (it can be busy for a moment); three in a row are.
    if (++failures >= 3) showError(stoppedMessage);
  } finally {
    setTimeout(poll, busy ? 800 : 2400);
  }
}

byId('settings').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy || posting) return;
  posting = true;
  byId('generate').disabled = true;
  showError();
  try {
    const request = {
      model: byId('model').value, ratio: byId('ratio').value, size: byId('size').valueAsNumber || Number(byId('size').value),
      steps: byId('steps').valueAsNumber, seed: byId('seed').value === '' ? null : byId('seed').valueAsNumber,
      prompt: byId('prompt').value,
      loras: lorasInUse().map((entry) => ({id: entry.id, strength: strengths.get(entry.id) ?? 1})),
    };
    if (mode === 'edit') {
      if (!photo) throw new Error('Choose a photo to edit first.');
      Object.assign(request, {mode: 'edit', image: byId('photo-canvas').toDataURL('image/png'), mask: maskData()});
    }
    renderState(await api('/api/generate', request));
  } catch (error) { showError(error.message); }
  finally { posting = false; byId('generate').disabled = busy; }
});
byId('stop').onclick = async () => {
  try { await api('/api/cancel', {}); byId('stop').disabled = true; }
  catch (error) { showError(error.message); }
};
addEventListener('pagehide', () => {
  navigator.sendBeacon('/api/closed', new Blob([JSON.stringify({page})], {type: 'application/json'}));
});
addEventListener('pageshow', (event) => { if (event.persisted) api(`/api/state?page=${page}`).catch(() => {}); });
byId('random').onclick = () => { byId('seed').value = ''; };
byId('model').onchange = () => { byId('steps').value = defaults[byId('model').value]; refreshDimensions(); };
byId('ratio').onchange = byId('size').onchange = byId('steps').oninput = refreshDimensions;
byId('reuse').onclick = () => {
  if (!currentSettings) return;
  for (const key of ['model', 'ratio', 'size', 'steps', 'seed', 'prompt']) {
    if (key !== 'ratio' || currentSettings.ratio !== 'photo') byId(key).value = currentSettings[key];
  }
  chosenLoras.clear();
  for (const lora of currentSettings.loras || []) { chosenLoras.set(lora.id, true); strengths.set(lora.id, lora.strength); }
  byId('lora-list').dataset.key = '';
  if (currentSettings.loras?.length) byId('loras').open = true;
  refreshDimensions();
  byId('prompt').focus();
};
byId('image').onerror = () => {
  byId('image').hidden = true; byId('empty').hidden = false; byId('download').hidden = true; byId('edit-this').hidden = true;
};
byId('mode-create').onclick = () => setMode('create');
byId('mode-edit').onclick = () => setMode('edit');
byId('photo').onchange = () => {
  const file = byId('photo').files[0];
  if (!file) return;
  const url = URL.createObjectURL(file);
  openPhoto(url);
  byId('photo').value = '';
};
byId('edit-this').onclick = () => {
  openPhoto(byId('image').src);
  byId('prompt').value = '';
  byId('prompt').focus();
};
byId('show-photo').onclick = () => showView('editor');

async function deletePicture(name) {
  if (!confirm('Delete this picture? It goes to the Recycle Bin, so you can restore it from there.')) return;
  try {
    await api('/api/delete', {name});
    if (shownName === name) {
      shownName = null;
      byId('image').hidden = true;
      byId('empty').hidden = false;
      for (const id of ['download', 'delete-shown', 'reuse', 'edit-this']) byId(id).hidden = true;
      byId('caption').textContent = 'Deleted';
    }
    imageList = null;
  } catch (error) {
    showError(error.message);
  }
}
byId('delete-shown').onclick = () => shownName && deletePicture(shownName);

// Imported models: the menu offers only those the studio can run; Settings lists them and their files.
let models = {};
async function loadModels() {
  const data = await api('/api/models');
  models = data;
  sme = data.sme;
  loras = (await api('/api/loras')).loras;
  for (const option of byId('model').options) {
    const entry = data.models[option.value];
    option.dataset.missing = entry && !entry.ready ? '1' : '';
    option.textContent = labels[option.value] + (entry && !entry.ready ? ' (not imported)' : '');
  }
  const list = Object.entries(data.families).map(([family, info]) => {
    const item = document.createElement('li');
    const name = document.createElement('strong');
    name.textContent = info.name;
    const state = document.createElement('span');
    state.className = 'state' + (info.files ? ' ready' : '');
    state.textContent = info.files ? (family === 'ideogram' && !info.files.lora ? 'Imported (no Fast add-on)' : 'Imported') : 'Not imported';
    item.append(name, state);
    if (info.files) {
      const forget = document.createElement('button');
      forget.type = 'button';
      forget.textContent = 'Remove';
      forget.title = 'Forget this model (its files are not deleted)';
      forget.onclick = async () => { await api('/api/forget', {family}); await loadModels(); };
      const files = document.createElement('span');
      files.className = 'files';
      files.textContent = Object.values(info.files).join(' · ');
      item.append(files, forget);
    } else {
      const files = document.createElement('span');
      files.className = 'files';
      files.textContent = 'Needs: ' + (family === 'turbo'
        ? 'z_image_turbo-Q4_K.gguf, Qwen3-4B-Instruct-2507-Q4_K_M.gguf, ae.safetensors'
        : 'ideogram_4.6-Q4_K_M.gguf, Qwen3VL-8B-Instruct-Q4_K_M.gguf, full_encoder_small_decoder.safetensors (Fast: ideogram-4.6-dmd2-2steps.safetensors)');
      item.append(files);
    }
    return item;
  });
  byId('model-list').replaceChildren(...list);
  if (!data.engines_ready) showError(`The engines are missing from ${data.engines}. Download the studio again.`);
  else if (!Object.values(data.models).some((m) => m.ready)) showError('No model imported yet: open Settings and choose Import models.');
  refreshDimensions();
}
byId('import-models').onclick = async () => {
  const note = byId('import-note');
  note.hidden = true;
  try {
    const chosen = await api('/api/choose-folder', {purpose: 'models'});
    if (!chosen.gallery) return;
    note.hidden = false;
    note.textContent = 'Looking for model files…';
    const result = await api('/api/import', {folder: chosen.gallery});
    note.textContent = `Imported: ${result.imported.join(', ')}.`;
    await loadModels();
    if (byId('error').textContent.startsWith('No model imported')) showError();
  } catch (error) {
    note.hidden = false;
    note.textContent = error.message;
  }
};

byId('add-loras').onclick = async () => {
  byId('add-loras').disabled = true;
  try {
    const {files} = await api('/api/choose-loras', {});
    if (files.length) await addLoras(files);
  } catch (error) { loraNote(error.message); }
  finally { byId('add-loras').disabled = !sme; }
};

async function loadFolder() {
  const prefs = await api('/api/settings');
  byId('gallery-folder').textContent = `Saved in ${prefs.gallery}`;
  return prefs;
}
byId('open-prefs').onclick = async () => {
  byId('prefs-error').hidden = true;
  try { byId('gallery-path').value = (await loadFolder()).gallery; await loadModels(); } catch (error) { showError(error.message); return; }
  byId('prefs').showModal();
};
byId('choose-folder').onclick = async () => {
  try {
    const chosen = await api('/api/choose-folder', {});
    if (chosen.gallery) byId('gallery-path').value = chosen.gallery;
  } catch (error) {
    byId('prefs-error').hidden = false;
    byId('prefs-error').textContent = error.message;
  }
};
byId('prefs-form').addEventListener('submit', async (event) => {
  if (event.submitter?.value !== 'save') return;
  event.preventDefault();
  try {
    await api('/api/settings', {gallery: byId('gallery-path').value});
    await loadFolder();
    imageList = null;
    byId('prefs').close();
  } catch (error) {
    byId('prefs-error').hidden = false;
    byId('prefs-error').textContent = error.message;
  }
});
loadFolder().catch(() => {});
loadModels().catch(() => {});
// A photo dropped anywhere on the page goes to the editor (otherwise the browser would leave the studio to show it).
addEventListener('dragover', (event) => { event.preventDefault(); });
addEventListener('drop', (event) => {
  event.preventDefault();
  const file = [...(event.dataTransfer?.files || [])].find((f) => /^image\/(png|jpeg)$/.test(f.type));
  if (!file) { showError('Drop a PNG or JPEG photo to edit it.'); return; }
  if (busy) { showError('Wait for the render to finish, then drop the photo again.'); return; }
  openPhoto(URL.createObjectURL(file));
});
byId('erase').onclick = () => { erasing = !erasing; byId('erase').setAttribute('aria-pressed', String(erasing)); };
byId('clear').onclick = () => {
  const canvas = byId('mask-canvas');
  canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
  if (photo) photo.painted = false;
  brushHint();
};
setupBrush();
byId('prompt').value = sample;
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  byId('theme').setAttribute('aria-pressed', String(theme === 'dark'));
  try { localStorage.setItem('studio-theme', theme); } catch { /* Storage can be disabled. */ }
}
try { setTheme(localStorage.getItem('studio-theme') === 'light' ? 'light' : 'dark'); } catch { setTheme('dark'); }
byId('theme').onclick = () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
refreshDimensions();
poll();
