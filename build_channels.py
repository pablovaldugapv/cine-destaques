"""Valida fontes públicas de canais ao vivo e gera canais-ativos.txt e canais-verificados.tsv."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import hashlib
import os
from pathlib import Path
import re
import ssl
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SAIMO_URL = 'https://canais-saimo.pages.dev/catalogo.txt'
IPTV_ORG_BR_URL = 'https://iptv-org.github.io/iptv/countries/br.m3u'
FREE_TV_BR_URL = 'https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_brazil.m3u8'
DEFAULT_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
REQUEST_TIMEOUT = 4.0
MAX_WORKERS = 24
MAX_SOURCES_PER_CHANNEL = 10

ALIASES = {
    'tv cultura': 'cultura fast',
    'futura': 'canal futura',
    'canal futura': 'canal futura',
    'record news': 'record news',
    'tv brasil': 'tv brasil',
    'tv brasil central': 'tv brasil',
    'sbt': 'sbt',
    'band': 'band',
    'band sp': 'band sp',
    'band rj': 'band rj',
    'band news': 'band news',
    'bandnews': 'band news',
    'cnn brasil': 'cnn brasil',
    'globo news': 'globonews',
    'globonews': 'globonews',
    'rede tv': 'redetv!',
    'redetv': 'redetv!',
    'jovem pan news': 'jovem pan news',
    'com brasil': 'com brasil',
    'agrobrasil tv': 'agro brasil',
    'canal do boi': 'canal do boi',
    'agro mais': 'agro mais',
    'cancao nova': 'cancao nova',
}

SSL_CTX = ssl.create_default_context()


def normalize(value: str) -> str:
    text = unicodedata.normalize('NFD', str(value or ''))
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')
    return re.sub(r'\s+', ' ', text).strip().lower()


def clean_field(value: str) -> str:
    return re.sub(r'[\r\n\t]+', ' ', str(value or '')).strip()


def valid_stream_url(url: str) -> bool:
    u = clean_field(url)
    if not u:
        return False
    try:
        p = urlparse(u)
    except ValueError:
        return False
    if p.scheme.lower() not in ('http', 'https') or not p.hostname:
        return False
    host = p.hostname.lower()
    if host.endswith('.invalid') or host in ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'):
        return False
    if p.username or p.password:
        return False
    path = (p.path or '').lower()
    if re.search(r'\.html?(?:[?#]|$)', path):
        return False
    if re.search(r'/live/[^/]+/[^/]+/', path):
        return False
    return True


def valid_http_url(url: str) -> bool:
    u = clean_field(url)
    if not u:
        return False
    try:
        p = urlparse(u)
        return p.scheme.lower() in ('http', 'https') and bool(p.hostname) and not p.hostname.lower().endswith('.invalid')
    except ValueError:
        return False


def fetch_text(url: str, timeout: float = 12.0) -> str:
    req = Request(url, headers={'User-Agent': DEFAULT_UA, 'Accept': '*/*'})
    with urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        raw = resp.read(16 * 1024 * 1024)
        return raw.decode('utf-8', errors='replace')


def infer_height(label: str) -> int:
    m_size = re.search(r'(\d{3,4})\s*[x×]\s*(\d{3,4})', label, re.I)
    if m_size:
        return min(int(m_size.group(1)), int(m_size.group(2)))
    m_h = re.search(r'(\d{3,4})\s*[pi]\b', label, re.I)
    if m_h:
        return int(m_h.group(1))
    up = label.upper()
    if re.search(r'\b(8K|4320)\b', up):
        return 4320
    if re.search(r'\b(4K|UHD|2160)\b', up):
        return 2160
    if re.search(r'\b(FHD|FULL[ -]?HD|1080)\b', up):
        return 1080
    if re.search(r'\b(HD|720)\b', up):
        return 720
    if re.search(r'\b(SD|480)\b', up):
        return 480
    return 0


def parse_saimo_format(text: str, origin: str, selected: dict[str, str], candidates: dict[str, list[dict]], channel_meta: dict[str, dict]):
    channel = None
    source = None

    def flush_source():
        nonlocal source
        if not channel or not source or source.get('chave'):
            source = None
            return
        url = clean_field(source.get('url', ''))
        if not valid_stream_url(url):
            source = None
            return
        ck = 'channel:' + normalize(channel['title'])
        if ck not in selected:
            source = None
            return
        meta = channel_meta.setdefault(ck, {'title': channel['title'], 'group': channel['group'], 'logo': channel['logo']})
        if origin == 'extra' and channel['logo']:
            meta['logo'] = channel['logo']
        if not meta['logo'] and channel['logo']:
            meta['logo'] = channel['logo']
        if (not meta['group'] or meta['group'] == 'Canais') and channel['group']:
            meta['group'] = channel['group']
        candidates[ck].append({
            'channel_key': ck,
            'title': meta['title'],
            'group': meta['group'] or 'Canais',
            'logo': meta['logo'],
            'url': url,
            'qualidade': clean_field(source.get('qualidade', '')),
            'nome': clean_field(source.get('nome', '')),
            'referer': clean_field(source.get('referer', '')) if valid_http_url(source.get('referer', '')) else '',
            'agente': clean_field(source.get('agente', '')),
            'origin': origin,
        })
        source = None

    for raw in text.splitlines():
        line = raw.lstrip('\ufeff').strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, v = line.split(':', 1)
        k = k.strip().lower()
        v = v.strip()
        if k == 'canal':
            flush_source()
            channel = {'title': v, 'group': 'Canais', 'logo': ''} if v else None
        elif channel is not None:
            if k == 'categoria' and v:
                channel['group'] = v
            elif k == 'logo' and valid_http_url(v):
                channel['logo'] = v
            elif k == 'fonte':
                flush_source()
                source = {'url': v}
            elif source is not None and k in ('nome', 'qualidade', 'referer', 'agente', 'chave'):
                source[k] = v
    flush_source()


def resolve_selected_key(raw_name: str, selected: dict[str, str]) -> str | None:
    norm = normalize(raw_name)
    if not norm:
        return None
    direct = 'channel:' + norm
    if direct in selected:
        return direct
    stripped = re.sub(r'\s+(?:fhd|uhd|hd|sd|4k|br|1080p|720p)$', '', norm).strip()
    if stripped and ('channel:' + stripped) in selected:
        return 'channel:' + stripped
    mapped = ALIASES.get(stripped or norm)
    if mapped and ('channel:' + mapped) in selected:
        return 'channel:' + mapped
    return None


def parse_m3u_format(text: str, origin: str, selected: dict[str, str], candidates: dict[str, list[dict]], channel_meta: dict[str, dict]):
    pending_title = ''
    pending_group = 'Canais'
    pending_logo = ''
    pending_ref = ''
    pending_ua = ''
    for raw in text.splitlines():
        line = raw.lstrip('\ufeff').strip()
        if not line:
            continue
        if line.startswith('#EXTINF:'):
            attrs = dict(re.findall(r'([A-Za-z0-9_-]+)="([^"]*)"', line))
            comma = line.rfind(',')
            raw_title = line[comma + 1:].strip() if comma >= 0 else ''
            pending_title = attrs.get('tvg-name', '').strip() or raw_title
            pending_group = attrs.get('group-title', '').strip() or 'Canais'
            logo = attrs.get('tvg-logo', '').strip()
            pending_logo = logo if valid_http_url(logo) else ''
            ref = attrs.get('http-referrer', '').strip()
            pending_ref = ref if valid_http_url(ref) else ''
            pending_ua = attrs.get('http-user-agent', '').strip()
        elif line.startswith('#EXTVLCOPT:'):
            opt = line[11:].strip()
            if opt.lower().startswith('http-referrer='):
                val = opt.split('=', 1)[1].strip()
                if valid_http_url(val):
                    pending_ref = val
            elif opt.lower().startswith('http-user-agent='):
                pending_ua = opt.split('=', 1)[1].strip()
        elif not line.startswith('#'):
            if pending_title and valid_stream_url(line):
                ck = resolve_selected_key(pending_title, selected)
                if ck:
                    meta = channel_meta.setdefault(ck, {'title': pending_title, 'group': pending_group, 'logo': pending_logo})
                    if not meta['logo'] and pending_logo:
                        meta['logo'] = pending_logo
                    candidates[ck].append({
                        'channel_key': ck,
                        'title': meta['title'],
                        'group': meta['group'] or 'Canais',
                        'logo': meta['logo'],
                        'url': clean_field(line),
                        'qualidade': 'HD' if 'hd' in pending_title.lower() else '',
                        'nome': f'{origin}',
                        'referer': pending_ref,
                        'agente': clean_field(pending_ua),
                        'origin': origin,
                    })
            pending_title = ''
            pending_group = 'Canais'
            pending_logo = ''
            pending_ref = ''
            pending_ua = ''


def http_get_bytes(url: str, referer: str, ua: str, max_bytes: int, extra_headers: dict | None = None) -> tuple[int, str, bytes]:
    headers = {'User-Agent': ua or DEFAULT_UA, 'Accept': '*/*', 'Connection': 'close'}
    if referer:
        headers['Referer'] = referer
    if extra_headers:
        headers.update(extra_headers)
    req = Request(url, headers=headers)
    with urlopen(req, timeout=REQUEST_TIMEOUT, context=SSL_CTX) as resp:
        code = getattr(resp, 'status', 200)
        ctype = (resp.headers.get('Content-Type') or '').lower()
        data = resp.read(max_bytes)
        return code, ctype, data


def is_html_payload(ctype: str, data: bytes) -> bool:
    if 'text/html' in ctype:
        return True
    head = data[:256].lstrip().lower()
    return head.startswith(b'<!doctype') or head.startswith(b'<html') or head.startswith(b'<?xml') and b'<error' in head


def parse_hls_variant(playlist_text: str, base_url: str) -> tuple[str | None, int]:
    best_url = None
    best_height = -1
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        if line.startswith('#EXT-X-STREAM-INF:'):
            m = re.search(r'RESOLUTION=\d+x(\d+)', line, re.I)
            h = int(m.group(1)) if m else 0
            nxt = lines[idx + 1] if idx + 1 < len(lines) else ''
            if nxt and not nxt.startswith('#') and h > best_height:
                best_height = h
                best_url = urljoin(base_url, nxt)
    return best_url, max(best_height, 0)


def first_hls_segment(playlist_text: str, base_url: str) -> str | None:
    if 'error.txt' in playlist_text.lower():
        return None
    for raw in playlist_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith('#EXT-X-MAP:'):
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                return urljoin(base_url, m.group(1))
        if not line.startswith('#'):
            return urljoin(base_url, line)
    return None


def verify_source(src: dict) -> dict | None:
    url = src['url']
    referer = src['referer']
    ua = src['agente']
    t0 = time.monotonic()
    try:
        code, ctype, data = http_get_bytes(url, referer, ua, 524288)
        if code not in (200, 206) or not data or is_html_payload(ctype, data):
            return None
        measured_height = infer_height(src.get('nome', '') + ' ' + src.get('qualidade', ''))
        text = data.decode('utf-8', errors='ignore') if b'#EXTM3U' in data[:512] else ''
        if text:
            media_url = url
            media_text = text
            if '#EXT-X-STREAM-INF:' in text:
                var_url, var_h = parse_hls_variant(text, url)
                if not var_url:
                    return None
                measured_height = max(measured_height, var_h)
                code2, ctype2, data2 = http_get_bytes(var_url, referer, ua, 524288)
                if code2 not in (200, 206) or not data2 or is_html_payload(ctype2, data2):
                    return None
                media_url = var_url
                media_text = data2.decode('utf-8', errors='ignore')
                if '#EXTM3U' not in media_text[:512]:
                    return None
            seg_url = first_hls_segment(media_text, media_url)
            if not seg_url or not valid_http_url(seg_url):
                return None
            sc, sctype, sdata = http_get_bytes(seg_url, referer, ua, 32768, {'Range': 'bytes=0-65535'})
            if sc not in (200, 206) or len(sdata) < 512 or is_html_payload(sctype, sdata):
                return None
        elif len(data) < 2048:
            return None
        latency_ms = int((time.monotonic() - t0) * 1000)
        host = (urlparse(url).hostname or '').lower()
        return {**src, 'latency_ms': latency_ms, 'height': measured_height, 'host': host}
    except (HTTPError, URLError, TimeoutError, ssl.SSLError, ValueError, OSError):
        return None


def round_robin_by_host(items: list[dict], limit: int) -> list[dict]:
    by_host: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        by_host[it['host']].append(it)
    for host in by_host:
        by_host[host].sort(key=lambda s: (s['height'] < 1080, -s['height'], s['latency_ms'], s['url']))
    hosts_sorted = sorted(
        by_host.keys(),
        key=lambda h: (by_host[h][0]['height'] < 1080, -by_host[h][0]['height'], by_host[h][0]['latency_ms'], h),
    )
    out = []
    idx = 0
    while len(out) < limit:
        added = False
        for h in hosts_sorted:
            if idx < len(by_host[h]):
                out.append(by_host[h][idx])
                added = True
                if len(out) >= limit:
                    break
        if not added:
            break
        idx += 1
    return out


def source_hash(src: dict) -> str:
    payload = f"{src['url']}\n{src['referer']}\n{src['agente']}"
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def main() -> None:
    selected_lines = (ROOT / 'selected-public-channels.txt').read_text(encoding='utf-8').splitlines()
    selected: dict[str, str] = {}
    for ln in selected_lines:
        s = ln.strip()
        if s.startswith('channel:') and len(s) > 8:
            selected[s] = s[8:]

    candidates: dict[str, list[dict]] = defaultdict(list)
    channel_meta: dict[str, dict] = {}

    extra_path = ROOT / 'extra-channel-sources.txt'
    if extra_path.is_file():
        parse_saimo_format(extra_path.read_text(encoding='utf-8'), 'extra', selected, candidates, channel_meta)

    for label, fetcher, parser in [
        ('saimo', lambda: fetch_text(SAIMO_URL, 12.0), parse_saimo_format),
        ('iptv-org', lambda: fetch_text(IPTV_ORG_BR_URL, 12.0), parse_m3u_format),
        ('free-tv', lambda: fetch_text(FREE_TV_BR_URL, 12.0), parse_m3u_format),
    ]:
        try:
            body = fetcher()
            parser(body, label, selected, candidates, channel_meta)
        except Exception as exc:
            print(f'Aviso: falha ao carregar {label}: {exc}')

    unique_candidates: list[dict] = []
    seen_sid: set[tuple[str, str, str, str]] = set()
    extra_fallbacks: dict[str, list[dict]] = defaultdict(list)
    for ck in sorted(selected):
        for src in candidates.get(ck, []):
            sid = (ck, src['url'], src['referer'], src['agente'])
            if sid in seen_sid:
                continue
            seen_sid.add(sid)
            unique_candidates.append(src)
            if src['origin'] == 'extra' and len(extra_fallbacks[ck]) < 2:
                extra_fallbacks[ck].append(src)

    verified_by_channel: dict[str, list[dict]] = defaultdict(list)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(verify_source, src) for src in unique_candidates]
        for fut in as_completed(futures):
            res = fut.result()
            if res is not None:
                verified_by_channel[res['channel_key']].append(res)

    approved_channels = len(verified_by_channel)
    if approved_channels < 20:
        raise SystemExit(f'Poucos canais aprovados ({approved_channels}); abortando para preservar arquivos atuais.')

    today_str = date.today().isoformat()
    active_lines = [
        f'# CINE TV AO VIVO — FONTES ATIVAS VERIFICADAS ({today_str})',
        f'# {approved_channels} canais aprovados de {len(unique_candidates)} candidatas testadas.',
        '',
    ]
    tsv_lines = [
        f'# Cine: live stream verification updated by GitHub Actions ({today_str})',
        '# Format: channel:<norm>\\tSHA-256(URL + LF + Referer + LF + User-Agent)',
    ]

    total_approved_sources = 0
    for ck in sorted(channel_meta):
        meta = channel_meta[ck]
        verified = round_robin_by_host(verified_by_channel.get(ck, []), MAX_SOURCES_PER_CHANNEL)
        if verified:
            total_approved_sources += len(verified)
            chosen = verified
            for src in verified:
                tsv_lines.append(f'{ck}\t{source_hash(src)}')
        elif extra_fallbacks.get(ck):
            chosen = extra_fallbacks[ck]
        else:
            continue

        active_lines.append(f"canal: {clean_field(meta['title'])}")
        if meta.get('group'):
            active_lines.append(f"categoria: {clean_field(meta['group'])}")
        if meta.get('logo'):
            active_lines.append(f"logo: {clean_field(meta['logo'])}")
        for src in chosen:
            active_lines.append(f"fonte: {src['url']}")
            q = src.get('qualidade') or (f"{src['height']}p" if src.get('height') else '')
            if q:
                active_lines.append(f'qualidade: {clean_field(q)}')
            if src.get('nome'):
                active_lines.append(f"nome: {clean_field(src['nome'])}")
            elif src.get('latency_ms'):
                active_lines.append(f"nome: Verificada ({src['latency_ms']} ms)")
            if src.get('referer'):
                active_lines.append(f"referer: {src['referer']}")
            if src.get('agente'):
                active_lines.append(f"agente: {src['agente']}")
        active_lines.append('')

    (ROOT / 'canais-ativos.txt').write_text('\n'.join(active_lines).rstrip() + '\n', encoding='utf-8')
    (ROOT / 'canais-verificados.tsv').write_text('\n'.join(tsv_lines) + '\n', encoding='utf-8')
    print(f'canais_aprovados={approved_channels} fontes_aprovadas={total_approved_sources} total_testadas={len(unique_candidates)}')


if __name__ == '__main__':
    main()
