import './nvr.css';

// ---- config ----------------------------------------------------------------------------

const RARITIES = ['COMMON', 'UNCOMMON', 'RARE', 'EPIC', 'LEGENDARY', 'MYTHIC'] as const;
type Rarity = typeof RARITIES[number];
const TIER_COLOR: Record<Rarity, string> = {
  COMMON: '#D7DDE3',
  UNCOMMON: '#3FBF6B',
  RARE: '#3D8BFF',
  EPIC: '#A855F7',
  LEGENDARY: '#F59E0B',
  MYTHIC: '#F5C542',
};

/**
 * The four tiles run in sequence mode: each cycles through its own cameras.
 * `delay` staggers the feeds so the Pirate Token thefts land one after another.
 */
const WALL = [
  { delay: 0, clips: [
    { id: 'gen_raccoon_heist', cam: 'CAMERA 01', place: 'Living room' },
    { id: 'gen_ir_goat_pogo', cam: 'CAMERA 05', place: 'Front room' },
    { id: 'gen_ir_trex_hoverboard', cam: 'CAMERA 08', place: 'Lounge' },
  ] },
  { delay: 0.5, clips: [
    { id: 'gen_ir_cat_unicycle', cam: 'CAMERA 02', place: 'Hallway' },
    { id: 'gen_pirate_cat_token', cam: 'CAMERA 06', place: 'Window' },
  ] },
  { delay: 7, clips: [
    { id: 'gen_ir_capybara_skate', cam: 'CAMERA 03', place: 'Den' },
    { id: 'gen_ir_monkey_token', cam: 'CAMERA 07', place: 'Kitchen' },
  ] },
  { delay: 14, clips: [
    { id: 'gen_ir_penguin_skates', cam: 'CAMERA 04', place: 'Stairs' },
    { id: 'gen_bear_drums_token', cam: 'CAMERA 09', place: 'Basement' },
  ] },
];
const OFFLINE = ['CAMERA 10 · Porch', 'CAMERA 11 · Chimney'];
const listItems = new Map<string, HTMLLIElement>();

// ---- types -----------------------------------------------------------------------------

type Box = { x: number; y: number; width: number; height: number };
type Audit = {
  duration: number;
  timeline: { start: number; end: number; score: number }[];
  selection: { start: number; end: number } | null;
  reveal: { time: number; item: string | null; rarity: string | null; roast: string | null; box?: Box; suspect?: string } | null;
};
type Detection = { id: number; role: 'subject' | 'item' | 'gift' | 'paper'; label: string; score: number; box: [number, number, number, number] };
type Tracks = { frames: { t: number; dets: Detection[] }[] };
type Entry = { id: string; cam: string; place: string; audit: Audit; tracks: Tracks | null };
type Tile = {
  cam: string;
  place: string;
  root: HTMLElement;
  video: HTMLVideoElement;
  fx: HTMLVideoElement;
  box: HTMLElement;
  listItem: HTMLLIElement;
  playlist: Entry[];
  layer: HTMLElement;
  pool: Map<number, HTMLElement>;
  index: number;
  live: boolean;
  holding: boolean;
  unwrapFired: boolean;
  revealFired: boolean;
  history: number[];
};

// ---- state -----------------------------------------------------------------------------

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const started = performance.now();
const totals = { incidents: 0, gifts: 0, stolen: 0 };
let audio: AudioContext | null = null;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---- helpers ---------------------------------------------------------------------------

function isRarity(value: unknown): value is Rarity {
  return typeof value === 'string' && (RARITIES as readonly string[]).includes(value);
}

const pad = (n: number) => String(Math.floor(n)).padStart(2, '0');

/** Session clock: the recording starts at 03:00:00. */
function clock() {
  const total = 3 * 3600 + (performance.now() - started) / 1000;
  return `${pad(total / 3600 % 24)}:${pad(total / 60 % 60)}:${pad(total % 60)}`;
}

function scoreAt(audit: Audit, time: number) {
  let best = 0;
  for (const window of audit.timeline) {
    if (time >= window.start && time <= window.end) best = Math.max(best, window.score);
  }
  return best;
}

function validBox(box?: Box): box is Box {
  return !!box && [box.x, box.y, box.width, box.height].every(Number.isFinite)
    && box.width > 0 && box.height > 0 && box.x >= 0 && box.y >= 0
    && box.x + box.width <= 1.001 && box.y + box.height <= 1.001;
}

function pick<T extends HTMLElement>(root: ParentNode, selector: string) {
  return root.querySelector(selector) as T;
}

function bump(key: keyof typeof totals) {
  totals[key] += 1;
  $(`s-${key}`).textContent = String(totals[key]);
}

function logEvent(kind: 'info' | 'warn' | 'loot' | 'alarm', cam: string, text: string) {
  const item = document.createElement('li');
  item.dataset.kind = kind;
  item.innerHTML = '<time></time><b></b><span></span>';
  pick(item, 'time').textContent = clock();
  pick(item, 'b').textContent = cam.replace('CAMERA ', 'CAM ');
  pick(item, 'span').textContent = text;
  const list = $('events');
  list.prepend(item);
  while (list.children.length > 60) list.lastElementChild!.remove();
}

// ---- audio -----------------------------------------------------------------------------

function setAudio(on: boolean) {
  if (on && !audio) {
    try {
      audio = new AudioContext();
    } catch {
      audio = null;
    }
  }
  if (audio) void (on ? audio.resume() : audio.suspend());
  const enabled = on && !!audio;
  $('audio').textContent = enabled ? 'Audio: on' : 'Audio: off';
  $('audio').setAttribute('aria-pressed', String(enabled));
  document.body.dataset.audio = String(enabled);
}

const audioOn = () => document.body.dataset.audio === 'true';

$('audio').addEventListener('click', event => {
  event.stopPropagation();
  setAudio(!audioOn());
});
// Browsers only allow sound after a click: the first click anywhere turns audio on.
window.addEventListener('pointerdown', () => { if (!audio) setAudio(true); }, { once: true });

/** Wailing siren, about four seconds. */
function siren() {
  if (!audio || !audioOn()) return;
  const now = audio.currentTime;
  const osc = audio.createOscillator();
  const filter = audio.createBiquadFilter();
  const gain = audio.createGain();
  osc.type = 'sawtooth';
  filter.type = 'lowpass';
  filter.frequency.value = 2400;
  for (let i = 0; i < 6; i++) {
    osc.frequency.setValueAtTime(620, now + i * 0.7);
    osc.frequency.linearRampToValueAtTime(1280, now + i * 0.7 + 0.35);
    osc.frequency.linearRampToValueAtTime(620, now + i * 0.7 + 0.7);
  }
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(0.09, now + 0.05);
  gain.gain.setValueAtTime(0.09, now + 3.9);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + 4.2);
  osc.connect(filter).connect(gain).connect(audio.destination);
  osc.start(now);
  osc.stop(now + 4.25);
}

/** Spoken announcement over the alarm, like a building PA. */
function announce(text: string, delayMs = 0) {
  if (!audioOn() || !('speechSynthesis' in window)) return;
  window.setTimeout(() => {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'en-US';
    utterance.rate = 0.95;
    utterance.pitch = 0.9;
    const voice = speechSynthesis.getVoices().find(v => /en-(US|GB)/.test(v.lang) && /Samantha|Daniel|Google UK|Google US/.test(v.name));
    if (voice) utterance.voice = voice;
    speechSynthesis.speak(utterance);
  }, delayMs);
}

function chime() {
  if (!audio || !audioOn()) return;
  [880, 1175].forEach((frequency, index) => {
    const osc = audio!.createOscillator();
    const gain = audio!.createGain();
    osc.type = 'sine';
    osc.frequency.value = frequency;
    const at = audio!.currentTime + index * 0.1;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(0.05, at + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.22);
    osc.connect(gain).connect(audio!.destination);
    osc.start(at);
    osc.stop(at + 0.25);
  });
}

// ---- tiles -----------------------------------------------------------------------------

function load(tile: Tile) {
  const { id, cam, place } = tile.playlist[tile.index];
  if (tile.listItem.dataset.state !== 'connecting') tile.listItem.dataset.state = 'standby';
  tile.cam = cam;
  tile.place = place;
  tile.listItem = listItems.get(cam)!;
  tile.listItem.dataset.state = 'live';
  pick(tile.root, '.tile-name').textContent = `${cam} · ${place}`;
  tile.unwrapFired = false;
  tile.revealFired = false;
  tile.holding = false;
  tile.root.classList.remove('is-active', 'is-theft');
  tile.box.hidden = true;
  tile.layer.replaceChildren();
  tile.pool.clear();
  pick(tile.root, '.theft').hidden = true;
  tile.video.src = `audits/${id}/clip.mp4`;
  void tile.video.play().catch(() => {});
}

function next(tile: Tile) {
  tile.index = (tile.index + 1) % tile.playlist.length;
  load(tile);
}

function goLive(tile: Tile) {
  tile.live = true;
  tile.root.classList.add('is-live');
  tile.listItem.dataset.state = 'standby';
  load(tile);
  logEvent('info', tile.cam, 'Stream connected');
}

/** Map a normalized box onto the video, for object-fit cover (landscape) or contain (portrait). */
function mapBox(tile: Tile, box: Box, pad = 0) {
  const { video } = tile;
  const fw = video.clientWidth;
  const fh = video.clientHeight;
  const contain = video.videoHeight > video.videoWidth;
  const scale = (contain ? Math.min : Math.max)(fw / video.videoWidth, fh / video.videoHeight);
  const dx = (fw - video.videoWidth * scale) / 2;
  const dy = (fh - video.videoHeight * scale) / 2;
  const padX = box.width * pad;
  const padY = box.height * pad;
  return {
    left: `${dx + (box.x - padX) * video.videoWidth * scale}px`,
    top: `${dy + (box.y - padY) * video.videoHeight * scale}px`,
    width: `${(box.width + 2 * padX) * video.videoWidth * scale}px`,
    height: `${(box.height + 2 * padY) * video.videoHeight * scale}px`,
  };
}

function placeBox(tile: Tile, box: Box) {
  Object.assign(tile.box.style, mapBox(tile, box, 0.2));
}

/** Detections at `time`, linearly interpolated between sampled frames by track id. */
function detectionsAt(tracks: Tracks, time: number): Detection[] {
  const { frames } = tracks;
  if (!frames.length) return [];
  let i = 0;
  while (i < frames.length - 1 && frames[i + 1].t <= time) i++;
  const a = frames[i];
  const b = frames[i + 1];
  if (!b || time < a.t) return Math.abs(time - a.t) < 0.4 ? a.dets : [];
  const k = (time - a.t) / (b.t - a.t);
  return a.dets.map(det => {
    const other = b.dets.find(d => d.id === det.id);
    if (!other) return k < 0.5 ? det : null;
    const box = det.box.map((v, n) => v + (other.box[n] - v) * k) as Detection['box'];
    return { ...det, box, score: det.score + (other.score - det.score) * k };
  }).filter((d): d is Detection => d !== null);
}

/** Draw the tracked boxes for the current frame. Returns true when the item itself is tracked. */
function drawTracks(tile: Tile, entry: Entry, time: number) {
  const seen = new Set<number>();
  let itemTracked = false;
  const reveal = entry.audit.reveal;
  const rarity = reveal && isRarity(reveal.rarity) ? reveal.rarity : null;
  for (const det of entry.tracks ? detectionsAt(entry.tracks, time) : []) {
    // The wall draws people, items and gift boxes; other API signals stay in the data.
    if (det.role !== 'subject' && det.role !== 'item' && det.role !== 'gift') continue;
    // The item only appears once the gift has been opened.
    if (det.role === 'item' && (!reveal || time < reveal.time - 0.4)) continue;
    let node = tile.pool.get(det.id);
    if (!node) {
      node = document.createElement('div');
      node.className = 'trk';
      node.innerHTML = '<span></span>';
      tile.layer.append(node);
      tile.pool.set(det.id, node);
    }
    seen.add(det.id);
    node.hidden = false;
    node.dataset.role = det.role;
    const [x, y, width, height] = det.box;
    Object.assign(node.style, mapBox(tile, { x, y, width, height }));
    const score = det.score.toFixed(2);
    let label = `${det.label} ${score}`;
    if (det.role === 'subject') label = `ID ${det.id} · ${reveal?.suspect ?? 'Subject'} ${score}`;
    if (det.role === 'gift') label = `Gift box ${score}`;
    if (det.role === 'item') {
      itemTracked = true;
      node.style.setProperty('--tier', rarity ? TIER_COLOR[rarity] : '#D7DDE3');
      label = `${reveal!.item} · ${rarity ?? 'UNRATED'} ${score}`;
    }
    node.querySelector('span')!.textContent = label;
  }
  for (const [id, node] of tile.pool) if (!seen.has(id)) node.hidden = true;
  return itemTracked;
}

function theft(tile: Tile, audit: Audit) {
  const reveal = audit.reveal!;
  tile.root.classList.add('is-theft');
  tile.listItem.dataset.state = 'alarm';
  const banner = pick(tile.root, '.theft');
  pick(banner, '.theft-meta').textContent = `Suspect: ${reveal.suspect ?? 'unknown'} · ${tile.cam} ${tile.place}`;
  banner.hidden = false;

  document.body.classList.add('alarm');
  window.setTimeout(() => document.body.classList.remove('alarm'), 4200);
  siren();
  announce(`Alert. Pirate Token removed. ${tile.cam.toLowerCase()}, ${tile.place}. Suspect: ${reveal.suspect ?? 'unknown'}.`, 1200);

  // Freeze on the stolen token while the banner plays, then let the feed run on.
  tile.holding = true;
  tile.video.pause();
  const release = () => {
    tile.holding = false;
    tile.fx.hidden = true;
    tile.listItem.dataset.state = 'live';
    void tile.video.play().catch(() => {});
  };
  if (reducedMotion) {
    window.setTimeout(release, 4000);
    return;
  }
  tile.fx.src ||= 'fx/pirate-token-banner.mp4';
  tile.fx.hidden = false;
  tile.fx.currentTime = 0;
  tile.fx.muted = !audioOn();
  tile.fx.volume = 1;
  tile.fx.onended = release;
  tile.fx.play().catch(() => window.setTimeout(release, 4000));
}

function update(tile: Tile) {
  pick(tile.root, '.feed-time').textContent = `Time: ${clock()}`;
  if (!tile.live) {
    tile.history.push(0);
    return;
  }
  const entry = tile.playlist[tile.index];
  const { audit } = entry;
  const { video } = tile;
  if (!tile.holding && video.paused && !video.ended && video.readyState >= 2) void video.play().catch(() => {});
  video.classList.toggle('is-portrait', video.videoHeight > video.videoWidth);
  const time = video.currentTime;

  const score = scoreAt(audit, time);
  pick(tile.root, '.act-bar i').style.width = `${Math.min(1, score / 0.4) * 100}%`;
  pick(tile.root, '.act-value').textContent = score.toFixed(2);
  tile.history.push(score);

  const { selection, reveal } = audit;
  const unwrapping = !!selection && time >= selection.start && time < (reveal?.time ?? selection.end + 1);
  tile.root.classList.toggle('is-active', unwrapping);
  if (unwrapping && !tile.unwrapFired) {
    tile.unwrapFired = true;
    bump('incidents');
    logEvent('warn', tile.cam, `Unwrapping detected (${Math.max(...audit.timeline.map(w => w.score)).toFixed(2)})`);
  }

  const itemTracked = drawTracks(tile, entry, time);
  const state = pick(tile.root, '.feed-state');
  const showLoot = !!reveal && isRarity(reveal.rarity) && time >= reveal.time - 0.15;
  if (showLoot) {
    const rarity = reveal!.rarity as Rarity;
    if (!tile.revealFired) {
      tile.revealFired = true;
      tile.box.style.setProperty('--tier', TIER_COLOR[rarity]);
      pick(tile.box, '.det-tag b').textContent = `${reveal!.item} · ${rarity}`;
      pick(tile.box, '.det-tag em').textContent = reveal!.suspect ? `Suspect: ${reveal!.suspect}` : '';
      if (rarity === 'MYTHIC') {
        bump('stolen');
        logEvent('alarm', tile.cam, `PIRATE TOKEN STOLEN · ${reveal!.suspect ?? 'unknown suspect'}`);
        theft(tile, audit);
      } else {
        bump('gifts');
        logEvent('loot', tile.cam, `${reveal!.item} · ${rarity}${reveal!.suspect ? ` · ${reveal!.suspect}` : ''}`);
        chime();
        if (RARITIES.indexOf(rarity) >= RARITIES.indexOf('EPIC')) {
          announce(`${tile.cam.toLowerCase()}. ${rarity.toLowerCase()} item opened: ${reveal!.item}.`);
        }
      }
    }
    // Prefer the tracked, moving box; fall back to Grok's single-frame box.
    tile.box.hidden = itemTracked || !validBox(reveal!.box) || (!tile.holding && time > reveal!.time + 3.5);
    if (!tile.box.hidden) placeBox(tile, reveal!.box!);
    state.textContent = rarity === 'MYTHIC' ? 'ALARM · TOKEN STOLEN' : `GIFT · ${rarity}`;
    state.dataset.kind = rarity === 'MYTHIC' ? 'alarm' : 'loot';
  } else {
    tile.box.hidden = true;
    state.textContent = unwrapping ? 'MOTION · UNWRAPPING' : '';
    state.dataset.kind = unwrapping ? 'warn' : 'idle';
  }
}

// ---- activity graph --------------------------------------------------------------------

const LINE_COLORS = ['#7fd8ea', '#a7c4ff', '#9be3c3', '#e8d38a'];

function drawGraph(tiles: Tile[]) {
  const canvas = $<HTMLCanvasElement>('graph');
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const c = canvas.getContext('2d')!;
  c.setTransform(ratio, 0, 0, ratio, 0, 0);
  c.clearRect(0, 0, width, height);
  c.strokeStyle = 'rgba(160, 190, 205, 0.12)';
  c.lineWidth = 1;
  for (let y = 0; y <= 4; y++) {
    const row = Math.round(y * (height - 1) / 4) + 0.5;
    c.beginPath();
    c.moveTo(0, row);
    c.lineTo(width, row);
    c.stroke();
  }
  const samples = 240;
  const max = 0.4;
  tiles.forEach((tile, index) => {
    const data = tile.history.slice(-samples);
    c.strokeStyle = LINE_COLORS[index % LINE_COLORS.length];
    c.lineWidth = 1.5;
    c.beginPath();
    data.forEach((value, i) => {
      const x = width - (data.length - 1 - i) * (width / (samples - 1));
      const y = height - 2 - Math.min(1, value / max) * (height - 6);
      if (i === 0) c.moveTo(x, y);
      else c.lineTo(x, y);
    });
    c.stroke();
  });
}

// ---- boot ------------------------------------------------------------------------------

async function loadAudit(id: string) {
  try {
    const response = await fetch(`audits/${id}/audit.json`);
    return response.ok ? { id, audit: await response.json() as Audit } : null;
  } catch {
    return null;
  }
}

function listItem(label: string, state: string) {
  const item = document.createElement('li');
  item.dataset.state = state;
  item.innerHTML = '<i></i><span></span><em></em>';
  pick(item, 'span').textContent = label;
  pick(item, 'em').textContent = state === 'offline' ? 'offline' : '';
  if (state !== 'offline') listItems.set(label.split(' · ')[0], item);
  return item;
}

async function boot() {
  const template = $<HTMLTemplateElement>('tile-template');
  const tiles: Tile[] = [];
  const list = $('camera-list');
  for (const config of WALL) {
    for (const clip of config.clips) list.append(listItem(`${clip.cam} · ${clip.place}`, 'connecting'));
  }
  for (const config of WALL) {
    const playlist = (await Promise.all(config.clips.map(async clip => {
      const loaded = await loadAudit(clip.id);
      if (!loaded) return null;
      const tracks = await fetch(`audits/${clip.id}/tracks.json`).then(r => r.ok ? r.json() as Promise<Tracks> : null).catch(() => null);
      return { ...clip, audit: loaded.audit, tracks };
    }))).filter(c => c !== null);
    if (!playlist.length) continue;
    // importNode creates the tile in this document, so its media elements may autoplay.
    const root = document.importNode(template.content, true).firstElementChild as HTMLElement;
    const [video, fx] = root.querySelectorAll('video');
    video.muted = true;
    video.autoplay = true;
    video.playsInline = true;
    const first = playlist[0];
    pick(root, '.tile-name').textContent = `${first.cam} · ${first.place}`;
    const item = listItems.get(first.cam)!;
    const tile: Tile = {
      cam: first.cam, place: first.place, root, video, fx, box: pick(root, '.det-box'), listItem: item,
      playlist, index: 0, live: false, holding: false, unwrapFired: false, revealFired: false,
      history: [], layer: pick(root, '.tracks'), pool: new Map(),
    };
    video.addEventListener('ended', () => next(tile));
    video.addEventListener('error', () => next(tile));
    $('wall').append(root);
    tiles.push(tile);
    window.setTimeout(() => goLive(tile), config.delay * 1000);
  }
  list.replaceChildren(...[...list.children].sort((a, b) => a.textContent!.localeCompare(b.textContent!)));
  for (const label of OFFLINE) list.append(listItem(label, 'offline'));
  $('s-streams').textContent = String(tiles.length);
  logEvent('info', 'SYSTEM', 'Present detection engine started');

  window.setInterval(() => {
    $('session').textContent = `Session: ${clock()} GMT+1`;
    for (const tile of tiles) update(tile);
    drawGraph(tiles);
  }, 100);
}

void boot();
