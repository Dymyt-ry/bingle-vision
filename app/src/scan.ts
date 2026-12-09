import './scan.css';

// ---- data ------------------------------------------------------------------------------

const RARITIES = ['COMMON', 'UNCOMMON', 'RARE', 'EPIC', 'LEGENDARY', 'MYTHIC'] as const;
type Rarity = typeof RARITIES[number];
type Box = { x: number; y: number; width: number; height: number };
type Card = {
  id: string;
  serial: string;
  createdAt: number;
  item: string;
  rarity: Rarity;
  roast: string;
  box?: Box;
  photo: string;
  source: 'photo' | 'video';
};
type ScanCard = { id: string; serial: string; createdAt: number; item: string; rarity: string; roast: string; box?: Box };
type AuditEntry = { id: string; createdAt: number; reveal: { item: string | null; rarity: string | null; roast: string | null } | null };
type JobStatus = 'queued' | 'normalizing' | 'detecting' | 'identifying' | 'complete' | 'error';

/** Game odds per tier. Part of the joke, shown as a loot-table stat. */
const ODDS: Record<Rarity, string> = {
  COMMON: '1 in 2',
  UNCOMMON: '1 in 8',
  RARE: '1 in 40',
  EPIC: '1 in 250',
  LEGENDARY: '1 in 5,000',
  MYTHIC: '1 in 700,000',
};
const TIER_COLOR: Record<Rarity, string> = {
  COMMON: '#9AA3AD',
  UNCOMMON: '#3FBF6B',
  RARE: '#3D8BFF',
  EPIC: '#A855F7',
  LEGENDARY: '#F59E0B',
  MYTHIC: '#F5C542',
};
const SCAN_LINES = [
  'Locking on target…',
  'Checking Santa’s loot table…',
  'Asking Grok what fell out…',
  'Estimating drop rate…',
  'Writing the roast…',
];
const VIDEO_LINES: Partial<Record<JobStatus, string>> = {
  queued: 'Queued behind another audit…',
  normalizing: 'Preparing footage…',
  detecting: 'VideoMAE is hunting the unwrap…',
  identifying: 'Grok is identifying the loot…',
};

// ---- dom -------------------------------------------------------------------------------

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
const screens = { scan: $('screen-scan'), result: $('screen-result'), collection: $('screen-collection') };
type ScreenName = keyof typeof screens;
const camera = $<HTMLVideoElement>('camera');
const still = $<HTMLImageElement>('still');
const viewfinder = $('viewfinder');
const vfStatus = $('vf-status');
const vfFallback = $('vf-fallback');
const shutter = $<HTMLButtonElement>('shutter');
const flip = $<HTMLButtonElement>('flip');
const pickFile = $<HTMLInputElement>('pick-file');
const captureFile = $<HTMLInputElement>('capture-file');
const scanError = $('scan-error');
const cardStage = $('card-stage');
const cardTemplate = $<HTMLTemplateElement>('card-template');

// ---- state -----------------------------------------------------------------------------

let stream: MediaStream | null = null;
let facing: 'environment' | 'user' = 'environment';
let busy = false;
let lineTimer = 0;
let cards: Card[] = [];
let current: Card | null = null;
let shareFile: File | null = null;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

// ---- helpers ---------------------------------------------------------------------------

function isRarity(value: unknown): value is Rarity {
  return typeof value === 'string' && (RARITIES as readonly string[]).includes(value);
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, { cache: 'no-store' });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function errorMessage(response: Response, fallback: string) {
  const body = await response.json().catch(() => null);
  return typeof body?.error === 'string' ? body.error : fallback;
}

function formatDate(seconds: number) {
  const date = new Date(seconds * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getDate())}.${pad(date.getMonth() + 1)}.${date.getFullYear()}`;
}

function showError(message: string) {
  scanError.textContent = message;
  scanError.hidden = message === '';
}

function show(name: ScreenName) {
  for (const [key, screen] of Object.entries(screens)) screen.hidden = key !== name;
  if (name === 'scan') void startCamera();
  else stopCamera();
  window.scrollTo({ top: 0 });
}

// ---- camera ----------------------------------------------------------------------------

function cameraUnavailable(message: string) {
  vfFallback.hidden = false;
  $('vf-fallback-text').textContent = message;
  flip.hidden = true;
}

async function startCamera() {
  if (stream || busy) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraUnavailable(window.isSecureContext
      ? 'This browser has no camera access. Tap the shutter to take a photo.'
      : 'Live preview needs HTTPS. Tap the shutter to take a photo instead.');
    return;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: facing }, width: { ideal: 1920 }, height: { ideal: 1440 } },
      audio: false,
    });
    camera.srcObject = stream;
    vfFallback.hidden = true;
    flip.hidden = false;
    await camera.play().catch(() => {});
  } catch {
    stream = null;
    cameraUnavailable('Camera access is blocked. Tap the shutter to take a photo, or allow the camera and reload.');
  }
}

function stopCamera() {
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
  camera.srcObject = null;
}

function grabFrame(): Promise<Blob> {
  const canvas = document.createElement('canvas');
  canvas.width = camera.videoWidth;
  canvas.height = camera.videoHeight;
  const context = canvas.getContext('2d')!;
  if (facing === 'user') {
    context.translate(canvas.width, 0);
    context.scale(-1, 1);
  }
  context.drawImage(camera, 0, 0);
  return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('capture failed')), 'image/jpeg', 0.9));
}

// Running surveillance clock in the viewfinder.
window.setInterval(() => {
  const now = new Date();
  $('vf-clock').textContent = now.toTimeString().slice(0, 8);
}, 1000);

// ---- scanning --------------------------------------------------------------------------

function beginScan(preview: Blob | null, lines: string[]) {
  busy = true;
  showError('');
  if (preview) {
    still.src = URL.createObjectURL(preview);
    still.hidden = false;
  }
  stopCamera();
  viewfinder.dataset.state = 'scanning';
  shutter.disabled = true;
  $('scan-title').textContent = 'Scanning…';
  $('scan-sub').textContent = 'Hold tight. The auditor is inspecting your loot.';
  let index = 0;
  vfStatus.textContent = lines[0];
  window.clearInterval(lineTimer);
  lineTimer = window.setInterval(() => {
    index = Math.min(index + 1, lines.length - 1);
    vfStatus.textContent = lines[index];
  }, 2600);
}

function endScan() {
  busy = false;
  window.clearInterval(lineTimer);
  viewfinder.dataset.state = 'live';
  vfStatus.textContent = '';
  shutter.disabled = false;
  if (still.src) URL.revokeObjectURL(still.src);
  still.removeAttribute('src');
  still.hidden = true;
  $('scan-title').textContent = 'Scan your gift';
  $('scan-sub').textContent = 'Point the camera at what you just unwrapped.';
}

function failScan(message: string) {
  endScan();
  showError(message);
  void startCamera();
}

async function scanPhoto(photo: Blob) {
  beginScan(photo, SCAN_LINES);
  try {
    const response = await fetch('/api/scans', {
      method: 'POST',
      headers: { 'Content-Type': photo.type || 'application/octet-stream' },
      body: photo,
    });
    if (!response.ok) throw new Error(await errorMessage(response, 'The scan failed. Try again.'));
    const body = await response.json();
    if (!body.found) {
      failScan('No gift detected. Suspicious. Get the present into the frame and try again.');
      return;
    }
    const card = fromScan(body.card);
    if (!card) throw new Error('The scanner returned an unreadable card.');
    cards = [card, ...cards.filter(other => other.id !== card.id)];
    renderCollection();
    endScan();
    void revealCard(card);
  } catch (error) {
    failScan(error instanceof TypeError ? 'Could not reach the scanner. Check the Wi-Fi and try again.'
      : error instanceof Error ? error.message : 'The scan failed. Try again.');
  }
}

async function scanVideo(file: File) {
  beginScan(null, [VIDEO_LINES.queued!]);
  window.clearInterval(lineTimer);
  vfStatus.textContent = 'Uploading footage…';
  try {
    const response = await fetch('/api/audits', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Bingle-Title': encodeURIComponent(file.name.replace(/\.[^.]+$/, '') || 'Uploaded clip'),
      },
      body: file,
    });
    if (response.status !== 202) throw new Error(await errorMessage(response, 'Upload failed. Try another clip.'));
    const { id } = await response.json();
    while (true) {
      const job = await getJson<{ status: JobStatus; error?: string }>(`/api/audits/${encodeURIComponent(id)}`);
      if (job.status === 'error') throw new Error(job.error || 'The auditor could not process this clip.');
      if (job.status === 'complete') break;
      vfStatus.textContent = VIDEO_LINES[job.status] ?? 'Auditing…';
      await new Promise(resolve => window.setTimeout(resolve, 1000));
    }
    await loadCollection();
    const card = cards.find(candidate => candidate.id === id);
    if (!card) {
      failScan('The footage was audited, but no gift was visible. Suspicious.');
      return;
    }
    endScan();
    void revealCard(card);
  } catch (error) {
    failScan(error instanceof TypeError ? 'Could not reach the auditor. Check the Wi-Fi and try again.'
      : error instanceof Error ? error.message : 'The audit failed. Try again.');
  }
}

function handleFile(file: File | undefined) {
  if (!file || busy) return;
  if (file.type.startsWith('video/')) void scanVideo(file);
  else void scanPhoto(file);
}

shutter.addEventListener('click', async () => {
  if (busy) return;
  if (!stream || !camera.videoWidth) {
    captureFile.click();
    return;
  }
  try {
    viewfinder.classList.remove('flash');
    void viewfinder.offsetWidth;
    viewfinder.classList.add('flash');
    void scanPhoto(await grabFrame());
  } catch {
    showError('Could not take the photo. Try again.');
  }
});
flip.addEventListener('click', () => {
  facing = facing === 'environment' ? 'user' : 'environment';
  viewfinder.classList.toggle('mirrored', facing === 'user');
  stopCamera();
  void startCamera();
});
for (const input of [pickFile, captureFile]) {
  input.addEventListener('change', () => {
    const file = input.files?.[0];
    input.value = '';
    handleFile(file);
  });
}

// ---- cards -----------------------------------------------------------------------------

function fromScan(raw: ScanCard): Card | null {
  if (!raw?.id || !isRarity(raw.rarity) || !raw.item) return null;
  return {
    id: raw.id,
    serial: raw.serial || raw.id.slice(0, 4).toUpperCase(),
    createdAt: raw.createdAt,
    item: raw.item,
    rarity: raw.rarity,
    roast: raw.roast,
    box: raw.box,
    photo: `/api/scans/${encodeURIComponent(raw.id)}/photo.jpg`,
    source: 'photo',
  };
}

function fromAudit(entry: AuditEntry): Card | null {
  const reveal = entry.reveal;
  if (!reveal?.item || !isRarity(reveal.rarity)) return null;
  return {
    id: entry.id,
    serial: entry.id.slice(0, 4).toUpperCase(),
    createdAt: entry.createdAt,
    item: reveal.item,
    rarity: reveal.rarity,
    roast: reveal.roast ?? '',
    photo: `/api/audits/${encodeURIComponent(entry.id)}/reveal.jpg`,
    source: 'video',
  };
}

function validBox(box?: Box): box is Box {
  return !!box && [box.x, box.y, box.width, box.height].every(Number.isFinite)
    && box.x >= 0 && box.y >= 0 && box.width > 0 && box.height > 0
    && box.x + box.width <= 1.001 && box.y + box.height <= 1.001;
}

function buildCard(card: Card, compact = false) {
  const node = cardTemplate.content.firstElementChild!.cloneNode(true) as HTMLElement;
  node.dataset.rarity = card.rarity;
  node.style.setProperty('--tier', TIER_COLOR[card.rarity]);
  if (compact) node.classList.add('is-compact');
  const pick = <T extends HTMLElement>(selector: string) => node.querySelector(selector) as T;
  pick('.lc-serial').textContent = `#${card.serial}`;
  pick('.lc-rarity').textContent = card.rarity;
  pick('.lc-odds b').textContent = ODDS[card.rarity];
  pick('.lc-item').textContent = card.item;
  pick('.lc-roast').textContent = card.roast;
  pick('.lc-roast').hidden = !card.roast;
  pick('.lc-date').textContent = formatDate(card.createdAt);
  pick('.lc-source').textContent = card.source === 'video' ? 'VideoMAE + Grok' : 'Grok vision';
  const image = pick<HTMLImageElement>('.lc-photo img');
  image.src = card.photo;
  const target = pick('.lc-target');
  if (validBox(card.box)) {
    image.addEventListener('load', () => placeTarget(image, target, card.box!), { once: true });
  }
  return node;
}

/** Map the normalized box onto the object-fit: cover image. */
function placeTarget(image: HTMLImageElement, target: HTMLElement, box: Box) {
  const frame = image.parentElement!;
  const fw = frame.clientWidth;
  const fh = frame.clientHeight;
  const scale = Math.max(fw / image.naturalWidth, fh / image.naturalHeight);
  const dx = (fw - image.naturalWidth * scale) / 2;
  const dy = (fh - image.naturalHeight * scale) / 2;
  const left = Math.max(0, dx + box.x * image.naturalWidth * scale);
  const top = Math.max(0, dy + box.y * image.naturalHeight * scale);
  const right = Math.min(fw, dx + (box.x + box.width) * image.naturalWidth * scale);
  const bottom = Math.min(fh, dy + (box.y + box.height) * image.naturalHeight * scale);
  if (right - left < 24 || bottom - top < 24) return;
  Object.assign(target.style, { left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px` });
  target.hidden = false;
}

async function revealCard(card: Card) {
  current = card;
  shareFile = null;
  const node = buildCard(card);
  cardStage.replaceChildren(node);
  $('drop-banner').textContent = card.rarity === 'MYTHIC' ? 'Pirate Token detected' : `${card.rarity} drop`;
  $('drop-banner').style.setProperty('--tier', TIER_COLOR[card.rarity]);
  screens.result.dataset.rarity = card.rarity;
  show('result');
  if (!reducedMotion.matches) {
    node.classList.add('is-entering');
    if (card.rarity === 'MYTHIC') document.body.classList.add('shake');
    window.setTimeout(() => document.body.classList.remove('shake'), 500);
  }
  // Pre-render the share image so the share tap keeps its user gesture.
  try {
    shareFile = await renderShareImage(card);
  } catch {
    shareFile = null;
  }
}

$('scan-again').addEventListener('click', () => show('scan'));

// ---- share image -----------------------------------------------------------------------

function loadImage(src: string) {
  return new Promise<HTMLImageElement>((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = reject;
    image.src = src;
  });
}

function wrapLines(context: CanvasRenderingContext2D, text: string, width: number, maxLines: number) {
  const words = text.split(/\s+/);
  const lines: string[] = [];
  let line = '';
  for (const word of words) {
    const next = line ? `${line} ${word}` : word;
    if (context.measureText(next).width > width && line) {
      lines.push(line);
      line = word;
    } else {
      line = next;
    }
  }
  if (line) lines.push(line);
  if (lines.length > maxLines) {
    lines.length = maxLines;
    lines[maxLines - 1] = `${lines[maxLines - 1].replace(/\s+\S*$/, '')}…`;
  }
  return lines;
}

function brackets(context: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, size: number, color: string, weight: number) {
  context.strokeStyle = color;
  context.lineWidth = weight;
  context.lineCap = 'square';
  context.beginPath();
  for (const [cx, cy, sx, sy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
    context.moveTo(cx, cy + sy * size);
    context.lineTo(cx, cy);
    context.lineTo(cx + sx * size, cy);
  }
  context.stroke();
}

/** 1080 × 1920 story-sized PNG of the card. */
async function renderShareImage(card: Card): Promise<File> {
  await Promise.all([document.fonts.load('80px Bungee'), document.fonts.load('700 30px "JetBrains Mono"')]);
  const [photo, mark] = await Promise.all([loadImage(card.photo), loadImage(`${import.meta.env.BASE_URL}brand/logo-mark.svg`).catch(() => null)]);
  const W = 1080;
  const H = 1920;
  const tier = TIER_COLOR[card.rarity];
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const c = canvas.getContext('2d')!;

  c.fillStyle = '#0B1020';
  c.fillRect(0, 0, W, H);
  c.fillStyle = 'rgba(244, 241, 234, 0.035)';
  for (let y = 0; y < H; y += 6) c.fillRect(0, y, W, 2);

  // Header
  if (mark) c.drawImage(mark, 80, 92, 64, 64);
  c.fillStyle = '#F4F1EA';
  c.font = '56px Bungee';
  c.textBaseline = 'middle';
  c.fillText('BINGLE', mark ? 160 : 80, 126);
  c.font = '700 28px "JetBrains Mono"';
  c.fillStyle = '#9AA3AD';
  c.textAlign = 'right';
  c.fillText(`LOOT AUDIT · #${card.serial}`, W - 80, 126);
  c.textAlign = 'left';

  // Card frame
  const cx = 80, cy = 220, cw = W - 160, ch = 1440;
  c.fillStyle = '#141B33';
  c.fillRect(cx, cy, cw, ch);
  c.strokeStyle = tier;
  c.lineWidth = 10;
  c.strokeRect(cx + 5, cy + 5, cw - 10, ch - 10);

  // Photo, cover-cropped
  const px = cx + 40, py = cy + 40, pw = cw - 80, ph = 760;
  const scale = Math.max(pw / photo.naturalWidth, ph / photo.naturalHeight);
  const sw = pw / scale, sh = ph / scale;
  const sx = (photo.naturalWidth - sw) / 2, sy = (photo.naturalHeight - sh) / 2;
  c.drawImage(photo, sx, sy, sw, sh, px, py, pw, ph);
  brackets(c, px + 16, py + 16, pw - 32, ph - 32, 44, 'rgba(244, 241, 234, 0.85)', 5);
  if (validBox(card.box)) {
    const bx = px + (card.box.x * photo.naturalWidth - sx) * scale;
    const by = py + (card.box.y * photo.naturalHeight - sy) * scale;
    const bw = card.box.width * photo.naturalWidth * scale;
    const bh = card.box.height * photo.naturalHeight * scale;
    const left = Math.max(px + 8, bx), top = Math.max(py + 8, by);
    const right = Math.min(px + pw - 8, bx + bw), bottom = Math.min(py + ph - 8, by + bh);
    if (right - left > 60 && bottom - top > 60) {
      brackets(c, left, top, right - left, bottom - top, 40, '#E5243B', 7);
      c.font = '700 26px "JetBrains Mono"';
      const label = `${card.item.toUpperCase()} · LOCKED`;
      const lw = Math.min(c.measureText(label).width + 28, pw - 16);
      const lx = Math.min(left, px + pw - 8 - lw);
      const ly = bottom + 56 < py + ph ? bottom + 10 : Math.max(py + 8, top - 54);
      c.fillStyle = '#E5243B';
      c.fillRect(lx, ly, lw, 44);
      c.fillStyle = '#FFFFFF';
      c.fillText(label, lx + 14, ly + 23, lw - 28);
    }
  }

  // Tier + odds
  let y = py + ph + 90;
  c.fillStyle = tier;
  c.font = '112px Bungee';
  c.fillText(card.rarity, px, y, pw * 0.62);
  c.textAlign = 'right';
  c.fillStyle = '#9AA3AD';
  c.font = '700 26px "JetBrains Mono"';
  c.fillText('DROP RATE', px + pw, y - 30);
  c.fillStyle = '#F4F1EA';
  c.font = '40px Bungee';
  c.fillText(ODDS[card.rarity].toUpperCase(), px + pw, y + 22);
  c.textAlign = 'left';

  // Item
  y += 110;
  c.fillStyle = '#F4F1EA';
  c.font = '68px Bungee';
  for (const line of wrapLines(c, card.item.toUpperCase(), pw, 2)) {
    c.fillText(line, px, y);
    y += 76;
  }

  // Roast
  y += 14;
  c.font = '500 36px "JetBrains Mono"';
  c.fillStyle = '#D6D1C6';
  for (const line of wrapLines(c, card.roast ? `“${card.roast}”` : '', pw, 4)) {
    c.fillText(line, px, y);
    y += 52;
  }

  // Card footer
  c.fillStyle = 'rgba(244, 241, 234, 0.15)';
  c.fillRect(px, cy + ch - 110, pw, 2);
  c.font = '700 26px "JetBrains Mono"';
  c.fillStyle = '#9AA3AD';
  c.fillText(formatDate(card.createdAt), px, cy + ch - 62);
  c.textAlign = 'right';
  c.fillText(card.source === 'video' ? 'VIDEOMAE + GROK' : 'IDENTIFIED BY GROK', px + pw, cy + ch - 62);
  c.textAlign = 'center';

  // Footer
  c.fillStyle = '#F5C542';
  c.font = '44px Bungee';
  c.fillText('EVERY PRESENT IS A LOOT BOX.', W / 2, 1770, W - 160);
  c.fillStyle = '#9AA3AD';
  c.font = '700 28px "JetBrains Mono"';
  c.fillText('Scan yours · Bingle', W / 2, 1830);

  const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(b => b ? resolve(b) : reject(new Error('render failed')), 'image/png'));
  return new File([blob], `bingle-${card.rarity.toLowerCase()}-${card.serial}.png`, { type: 'image/png' });
}

async function ensureShareFile() {
  if (!current) return null;
  shareFile ??= await renderShareImage(current);
  return shareFile;
}

function download(file: File) {
  const url = URL.createObjectURL(file);
  const link = Object.assign(document.createElement('a'), { href: url, download: file.name });
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 4000);
}

$('share').addEventListener('click', async () => {
  const file = await ensureShareFile().catch(() => null);
  if (!file || !current) return;
  const text = `I pulled a ${current.rarity} ${current.item} from Santa’s loot pool. Every present is a loot box.`;
  if (navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({ files: [file], title: 'Bingle loot card', text });
    } catch {
      // Closing the share sheet is not an error.
    }
  } else {
    download(file);
  }
});
$('save').addEventListener('click', async () => {
  const file = await ensureShareFile().catch(() => null);
  if (file) download(file);
});

// ---- collection ------------------------------------------------------------------------

function renderCollection() {
  $('collection-count').textContent = String(cards.length);
  $('collection-empty').hidden = cards.length > 0;

  const tally = new Map<Rarity, number>(RARITIES.map(rarity => [rarity, 0]));
  for (const card of cards) tally.set(card.rarity, tally.get(card.rarity)! + 1);
  const total = cards.length;
  const mythic = tally.get('MYTHIC')!;

  const verdict = $('verdict');
  if (!total) {
    verdict.dataset.state = 'empty';
    $('verdict-value').textContent = 'Pending';
    $('verdict-note').textContent = 'Scan a present to open the investigation.';
  } else if (mythic) {
    verdict.dataset.state = 'mythic';
    $('verdict-value').textContent = 'Pirate Token';
    $('verdict-note').textContent = `${mythic} found in ${total} ${total === 1 ? 'pull' : 'pulls'}. Santa’s servers are under review.`;
  } else {
    verdict.dataset.state = 'failed';
    $('verdict-value').textContent = 'Failed';
    const common = Math.round(tally.get('COMMON')! / total * 100);
    $('verdict-note').textContent = `${common} % Common, 0 Pirate Tokens in ${total} ${total === 1 ? 'pull' : 'pulls'}. Santa never disclosed his drop rates.`;
  }

  $('rate-strip').replaceChildren(...RARITIES.filter(rarity => tally.get(rarity)).map(rarity => {
    const segment = document.createElement('i');
    segment.style.flexGrow = String(tally.get(rarity));
    segment.style.background = TIER_COLOR[rarity];
    return segment;
  }));
  $('rate-legend').replaceChildren(...RARITIES.map(rarity => {
    const item = document.createElement('li');
    item.style.setProperty('--tier', TIER_COLOR[rarity]);
    item.innerHTML = '<i></i><span></span><b></b>';
    item.querySelector('span')!.textContent = rarity;
    item.querySelector('b')!.textContent = String(tally.get(rarity));
    return item;
  }));

  $('card-grid').replaceChildren(...cards.map(card => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'grid-card';
    button.setAttribute('aria-label', `${card.rarity} ${card.item}`);
    button.append(buildCard(card, true));
    button.addEventListener('click', () => void revealCard(card));
    item.append(button);
    return item;
  }));
}

async function loadCollection() {
  const [scans, audits] = await Promise.all([
    getJson<{ cards: ScanCard[] }>('/api/scans').then(body => body.cards).catch(() => []),
    getJson<{ audits: AuditEntry[] }>('/api/audits').then(body => body.audits).catch(() => []),
  ]);
  cards = [...scans.map(fromScan), ...audits.map(fromAudit)]
    .filter((card): card is Card => card !== null)
    .sort((a, b) => b.createdAt - a.createdAt);
  renderCollection();
}

$('open-collection').addEventListener('click', () => show('collection'));
$('home').addEventListener('click', () => { if (!busy) show('scan'); });

// ---- boot ------------------------------------------------------------------------------

viewfinder.dataset.state = 'live';
show('scan');
void loadCollection();
