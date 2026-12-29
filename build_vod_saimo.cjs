'use strict';
// Gera o vod-saimo.m3u a partir do catálogo no formato Saimo publicado em
// github.com/aandradem/Central (pasta vod/). A API do Saimo recebe o id TMDB,
// a temporada e o episódio; as fontes diretas ficam como fallback para títulos
// sem id TMDB. Saída: vod-saimo.m3u no diretório atual (ou argv[2]).
//
// Uso: node build_vod_saimo.cjs [saida.m3u]
// Cache local opcional: VOD_CACHE_DIR=<pasta> para reaproveitar os .txt baixados.
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');

const REPO = 'aandradem/Central';
const RAW = 'https://raw.githubusercontent.com/' + REPO + '/main/';
const cacheDir = process.env.VOD_CACHE_DIR || path.join(os.tmpdir(), 'central-vod-cache');
const outFile = path.resolve(process.argv[2] || 'vod-saimo.m3u');
const API = 'https://saimo-tv.com.br/api/stream';
const LETTERS = ['#', ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ'];
// Hosts testados sem resposta em 29/12/2026. Fontes em hosts desconhecidos
// continuam entrando; as conhecidas por funcionar ficam como fallback.
const DEAD_HOSTS = new Set([
  '4t75eg.cloud', '64.31.23.207', 'dbonline.tech-cdn.top', 'encontreaquix.org',
  'husky-denny-fenixflixaddon-ec8e842b.koyeb.app', 'megaembed.com', 'nixplay.lat',
  'passing-melinda-onomed1-d0cbec40.koyeb.app', 'saimo-tv.pages.dev', 'stg.gigaclass.top'
]);

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function readRemote(rel, optional) {
  const cachePath = path.join(cacheDir, rel.replace(/\//g, '_'));
  if (fs.existsSync(cachePath)) {
    const cached = fs.readFileSync(cachePath, 'utf8');
    if (cached.trim()) return cached.replace(/^\uFEFF/, '');
  }
  let lastError = null;
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    try {
      const response = await fetch(RAW + rel.split('/').map(encodeURIComponent).join('/'), {
        headers: { 'User-Agent': 'CineVODBuilder/1.0' },
        signal: AbortSignal.timeout(90000)
      });
      if (optional && response.status === 404) return '';
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const text = await response.text();
      fs.mkdirSync(cacheDir, { recursive: true });
      fs.writeFileSync(cachePath, text);
      return text.replace(/^\uFEFF/, '');
    } catch (error) {
      lastError = error;
      await delay(attempt * 1500);
    }
  }
  throw new Error('Falha ao baixar ' + rel + ': ' + (lastError && lastError.message));
}
async function mapLimit(items, limit, worker) {
  const results = new Array(items.length);
  let next = 0;
  async function run() {
    while (next < items.length) {
      const index = next++;
      results[index] = await worker(items[index]);
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, run));
  return results;
}

const esc = (value) => String(value || '').replace(/[\r\n]+/g, ' ').replace(/"/g, "'").trim();
const pad = (number) => String(number).padStart(2, '0');
const langLabel = (version) => version === 'leg' ? 'Legendado' : version === 'dub' ? 'Dublado' : version;

(async () => {
  const [fichasText, indiceText] = await Promise.all([
    readRemote('vod/fichas.txt'),
    readRemote('vod/indice.txt')
  ]);
  if (!/^f\t/m.test(fichasText) || !indiceText.includes('base:')) {
    throw new Error('Catálogo Saimo inválido: fichas.txt/indice.txt sem o formato esperado.');
  }

  const fichas = new Map();
  let imageBase = 'https://image.tmdb.org/t/p/w342';
  for (const line of fichasText.split(/\r?\n/)) {
    if (line.startsWith('capa:')) { imageBase = line.slice(5).trim() || imageBase; continue; }
    const fields = line.split('\t');
    if (fields.length >= 5 && /^[fs]$/.test(fields[0])) {
      fichas.set(fields[0] + '|' + fields[1], {
        id: Number(fields[2]) || 0,
        poster: fields[3] || '',
        genres: fields[4] || ''
      });
    }
  }
  const bases = new Map();
  for (const line of indiceText.split(/\r?\n/)) {
    const match = line.match(/^base:\s*(\d+)\s+(\S+)/);
    if (match) bases.set(match[1], match[2]);
  }
  if (!fichas.size || !bases.size) throw new Error('Catálogo Saimo vazio.');

  // Arquivos de filmes e índices de séries (um por letra).
  const movieFiles = await mapLimit(LETTERS, 6, async (letter) => ({
    letter, text: await readRemote('vod/filmes-' + letter + '.txt', true)
  }));
  const seriesIndex = await mapLimit(LETTERS, 6, async (letter) => ({
    letter, text: await readRemote('vod/series-' + letter + '.txt', true)
  }));
  if (!movieFiles.some((file) => file.text) || !seriesIndex.some((file) => file.text)) {
    throw new Error('Partições de filmes/séries indisponíveis.');
  }
  const partLetters = [];
  for (const { letter, text } of seriesIndex) {
    const parts = new Set();
    for (const raw of text.split(/\r?\n/)) {
      const fields = raw.trim().split('\t');
      if (fields.length >= 4 && /^\d+$/.test(fields[2])) parts.add(fields[2]);
    }
    for (const part of parts) partLetters.push(letter + '-' + part);
  }
  const seriesParts = await mapLimit(partLetters, 6, async (id) => ({
    id, text: await readRemote('vod/series-' + id + '.txt')
  }));

  function expand(value) {
    value = String(value || '').trim();
    const match = value.match(/^(\d+):(.*)$/);
    let address = value;
    if (match) {
      const base = bases.get(match[1]);
      if (!base) return '';
      address = base + match[2] + (match[2].includes('.') ? '' : '.mp4');
    }
    try {
      const parsed = new URL(address);
      if (!/^https?:$/.test(parsed.protocol) || parsed.hostname.endsWith('.invalid')) return '';
      return parsed.href;
    } catch (_) { return ''; }
  }
  function directSources(refs) {
    const seen = new Set(), result = [];
    for (const ref of String(refs || '').split(',')) {
      const address = expand(ref);
      if (!address || seen.has(address)) continue;
      seen.add(address);
      let host = '';
      try { host = new URL(address).hostname; } catch (_) { continue; }
      if (DEAD_HOSTS.has(host)) continue;
      result.push({ address, host });
    }
    return result;
  }
  function apiUrl(item, kind, version, season, episode) {
    if (!item || !(item.id > 0) || (version !== 'dub' && version !== 'leg')) return '';
    if (kind === 'movie') return API + '?tipo=movie&id=' + item.id + '&versao=' + version;
    return API + '?tipo=series&id=' + item.id + '&s=' + season + '&e=' + episode + '&versao=' + version;
  }
  const parts = ['#EXTM3U'];
  const counts = { movies: 0, series: 0, movieVersions: 0, episodes: 0, api: 0, direct: 0, skipped: 0 };
  function emit(kind, title, display, item, group, year, version, direct, season, episode, full) {
    const api = apiUrl(item, kind, version, season, episode);
    if (!api && !direct.length) { counts.skipped += 1; return false; }
    const minimal = kind === 'series' && !full;
    const common = minimal
      ? '#EXTINF:-1' + (item && item.id ? ' tmdb-id="' + item.id + '"' : '')
      : '#EXTINF:-1 type="' + kind + '" tvg-name="' + esc(title) + '"' +
        (item && item.poster ? ' tvg-logo="' + esc(imageBase + item.poster) + '"' : '') +
        ' group-title="' + esc(group) + '"' + (year ? ' year="' + esc(year) + '"' : '') +
        (item && item.genres ? ' genre="' + esc(item.genres) + '"' : '') +
        (item && item.id ? ' tmdb-id="' + item.id + '"' : '');
    if (api) {
      counts.api += 1;
      parts.push(common + (minimal ? '' : ' source-name="Saimo API · ' + langLabel(version) + '"') + ' stream-format="mp4",' + display);
      parts.push(api);
    }
    // Com URL da API, não repetimos fontes diretas: quase todas estão mortas,
    // e o player já tenta a próxima fonte/versão da lista. Sem TMDB, mantemos as diretas.
    if (!api) {
      for (const source of direct) {
        counts.direct += 1;
        const format = /(?:\.m3u8|\.txt)(?:[?#]|$)/i.test(source.address) ? 'hls'
          : /\.(?:mp4|m4v|mov)(?:[?#]|$)/i.test(source.address) ? 'mp4' : '';
        parts.push(common + (minimal ? '' : ' source-name="Saimo · ' + langLabel(version) + ' · ' + source.host + '"') +
          (format ? ' stream-format="' + format + '"' : '') +
          ',' + display);
        parts.push(source.address);
      }
    }
    return true;
  }

  for (const { text } of movieFiles) {
    if (!text) continue;
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim(); if (!line) continue;
      const fields = line.split('\t'), title = fields[0];
      const item = fichas.get('f|' + title);
      const year = title.match(/\b((?:19|20)\d{2})\b/);
      for (const field of fields.slice(1)) {
        const eq = field.indexOf('='); if (eq < 1) continue;
        const version = field.slice(0, eq).trim().toLowerCase();
        const direct = directSources(field.slice(eq + 1));
        counts.movieVersions += 1;
        emit('movie', title + ' (' + langLabel(version) + ')', title + ' (' + langLabel(version) + ')', item, 'Filmes', year ? year[1] : '', version, direct, 0, 0, true);
      }
      counts.movies += 1;
    }
  }

  const seriesSeen = new Set();
  for (const { id, text } of seriesParts) {
    let current = null;
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim(); if (!line) continue;
      if (line.startsWith('@')) {
        const heading = line.slice(1).split('\t');
        current = { title: heading[0], year: heading[1] || '', key: id.split('-')[0] + '|' + heading[0] + '|' + (heading[1] || '') };
        current.item = fichas.get('s|' + current.title) || null;
        if (!seriesSeen.has(current.key)) {
          seriesSeen.add(current.key);
          counts.series += 1;
        }
        continue;
      }
      if (!current) continue;
      const fields = line.split('\t'); if (fields.length < 4) continue;
      const season = Number(fields[0]), episode = Number(fields[1]);
      if (!Number.isInteger(season) || !Number.isInteger(episode)) continue;
      const version = fields[2].trim().toLowerCase();
      const direct = directSources(fields[3]);
      counts.episodes += 1;
      const display = current.title + ' S' + pad(season) + 'E' + pad(episode) + ' (' + langLabel(version) + ')';
      const riskyTitle = /\b\d{1,3}\s*[xX]\s*\d{1,4}\b|\b[Ss]\d{1,3}\s*[Ee]\d{1,4}\b/.test(current.title);
      if (emit('series', current.title + ' S' + pad(season) + 'E' + pad(episode) + ' (' + langLabel(version) + ')', display, current.item, 'Séries', current.year, version, direct, season, episode, riskyTitle || !current.firstDone)) {
        if (current.firstDone === undefined) current.firstDone = true;
      }
    }
  }

  const text = parts.join('\n') + '\n';
  const bytes = Buffer.byteLength(text);
  // GitHub não aceita arquivo comum acima de 100 MB; o catálogo atual fica em ~80 MB.
  if (bytes > 99 * 1024 * 1024) throw new Error('Lista grande demais para raw GitHub: ' + bytes + ' bytes.');
  if (counts.api < 200000 || counts.movies < 20000 || counts.series < 8000 || counts.episodes < 300000) {
    throw new Error('Catálogo gerado parece incompleto: ' + JSON.stringify(counts));
  }
  fs.writeFileSync(outFile, text);
  console.log(JSON.stringify({ file: outFile, bytes, entries: counts, fichas: fichas.size, bases: bases.size }, null, 2));
})().catch((error) => {
  console.error(error && error.stack || error);
  process.exit(1);
});
