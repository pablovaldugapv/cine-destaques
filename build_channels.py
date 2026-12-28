"""Valida fontes publicas de canais ao vivo e gera canais-ativos.txt, canais-verificados.tsv e canais-saude.json."""
import argparse
import base64
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SAIMO_URL = 'https://canais-saimo.pages.dev/catalogo.txt'
IPTV_ORG_BR_URL = 'https://iptv-org.github.io/iptv/countries/br.m3u'
IPTV_ORG_POR_URL = 'https://iptv-org.github.io/iptv/languages/por.m3u'
FREE_TV_BR_URL = 'https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_brazil.m3u8'
PLUTO_TV_BR_URL = 'https://raw.githubusercontent.com/BuddyChewChew/app-m3u-generator/main/playlists/plutotv_br.m3u'
IPTV_ORG_PLUTO_BR_URL = 'https://raw.githubusercontent.com/iptv-org/iptv/master/streams/br_pluto.m3u'
LG_CHANNELS_BR_URL = 'https://www.apsattv.com/brlg.m3u'
SAMSUNG_TV_PLUS_BR_URL = 'https://www.apsattv.com/ssungbra.m3u'
BRITO_ESSENCIAIS_URL = 'https://raw.githubusercontent.com/brito219/iptv-brasil/main/essenciais.m3u'
BRITO_BRASIL_URL = 'https://raw.githubusercontent.com/brito219/iptv-brasil/main/brasil.m3u'
LEANDRO_ABERTA_URL = 'https://raw.githubusercontent.com/leandrodts/iptv-brasil-funcionando/main/canais-tv-aberta.m3u'
LEANDRO_BRASIL_URL = 'https://raw.githubusercontent.com/leandrodts/iptv-brasil-funcionando/main/canais-brasil.m3u'
PEIXOTO_BRASIL_URL = 'https://raw.githubusercontent.com/PeixotoSilvastm/iptv-brasil-peixoto/main/brasil.m3u'
DEFAULT_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
REQUEST_TIMEOUT = 4.5
FFPROBE_BIN = shutil.which('ffprobe')
FFMPEG_BIN = shutil.which('ffmpeg')
MAX_WORKERS = 20
VISUAL_MAX_WORKERS = 2
MAX_SOURCES_PER_CHANNEL = 10
DECISIONS_URL = 'https://generativelanguage.googleapis.com/v1beta/decisions'
DECISION_MODEL = 'gemini-decision-2'
VISUAL_REJECT_THRESHOLD = 0.70

VISUAL_RUBRIC = {
    'context': (
        'Inspect this captured video frame from a live Brazilian TV channel stream. '
        'Determine whether it shows active broadcast content (normal programming, news, sports, commercials) '
        'versus a broken/unusable stream.'
    ),
    'questions': {
        'is_blank_or_solid_screen': {
            'type': 'noul',
            'instructions': 'Is the frame completely black, completely white, completely grey/green, or an empty solid color with no actual TV broadcast content?',
        },
        'is_test_pattern_or_offline_slate': {
            'type': 'noul',
            'instructions': "Does the frame show SMPTE color bars, a 'no signal' / 'sem sinal' / 'off air' / 'fora do ar' / 'transmissao encerrada' / 'geo-blocked' / 'indisponivel' / 'error' notice slate instead of actual TV programming?",
        },
        'is_severely_corrupted': {
            'type': 'noul',
            'instructions': 'Is the frame severely corrupted with heavy green/pink macroblocking artifacts making the broadcast unwatchable?',
        },
    },
}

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
    'band sports': 'band sports hd',
    'bandsports': 'band sports hd',
    'cnn brasil': 'cnn brasil',
    'globo news': 'globonews',
    'globonews': 'globonews',
    'rede tv': 'redetv!',
    'redetv': 'redetv!',
    'rede tv!': 'redetv!',
    'jovem pan news': 'jovem pan news',
    'com brasil': 'com brasil',
    'agrobrasil tv': 'agro brasil',
    'canal do boi': 'canal do boi',
    'agro mais': 'agro mais',
    'agromais': 'agro mais',
    'cancao nova': 'cancao nova',
    'caze tv': 'cazetv',
    'cazetv': 'cazetv',
    'mtv biggest pop br': 'mtv biggest pop',
    'pluto tv record news': 'record news',
    'bm&c news': 'bm&c news',
    'times brasil | cnbc': 'times brasil cnbc',
    'euronews portugues': 'euronews portugues',
    'bandeirantes': 'band',
    'cnn money': 'cnn brasil money',
    'radio bandnews fm': 'band news',
    'bandnews fm': 'band news',
    'times brasil': 'times brasil cnbc',
    'veja+': 'veja mais',
    'nsports fast': 'n sports',
    'nsports': 'n sports',
    'canal goat': 'canal goat (jogo 1)',
    'fifa plus': 'fifa+ portugues',
    'fifa+': 'fifa+ portugues',
    'malhacao fast': 'malhacao',
    'sony one - emocoes': 'sony one emocoes',
    'tv turma da monica': 'turma da monica',
    'd.p.a fast': 'dpa',
    'nick classico': 'nickelodeon classico',
    'nick junior club': 'nick jr. club',
    'nickelodeon bob esponja calca quadrada': 'bob esponja calca quadrada',
    'pluto tv masterchef': 'masterchef',
    'masterchef brasil': 'masterchef',
    'moviesphere': 'moviesphere brazil',
    'runtime tv e filmes': 'runtime',
    'flow tv': 'tv flow',
    'pod pah': 'podpah',
    'canal l!ke': 'canal like+',
    'canal like': 'canal like+',
    'sato +': 'sato+',
    'z nation brazil': 'z nation',
    'ubisoft tv brasil': 'ubisoft tv',
    'boruto next generation': 'boruto: naruto next generations',
    'pluto tv moraguinhos': 'moranguinho',
    'caras+': 'caras tv',
    'sabor and arte 2': 'sabor & arte',
    'sbt nacional': 'sbt',
    'tv fronteira': 'globo',
    'tv clube': 'globo',
    'rede tv! sd': 'redetv!',
    'band rio de janeiro': 'band rj',
    'disney plus 1': 'disney+ 01',
    'disney plus 2': 'disney+ 02',
    'paramount plus 1': 'paramount+ (jogo 1)',
    'paramount plus 2': 'paramount+ (jogo 2)',
    'tve bahia': 'tve bahia',
}

FOREIGN_SKIP_RE = re.compile(r'\((?:portugal|angola|mozambique|mocambique|cabo verde|cape verde)\)|\b(?:portugal|angola)\b|^pt[:\s|-]|\[pt\]', re.I)
SSL_CTX = ssl.create_default_context()


def normalize(value: str) -> str:
    text = unicodedata.normalize('NFD', str(value or ''))
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')
    return re.sub(r'\s+', ' ', text).strip().lower()


def clean_field(value: str) -> str:
    return re.sub(r'[\r\n\t]+', ' ', str(value or '')).strip()


def valid_stream_url(url: str) -> bool:
    u = clean_field(url)
    if not u or re.search(r'\s', u):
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


def clean_display_title(raw_name: str) -> str:
    s = re.sub(r'^\d{2,4}\s+', '', str(raw_name or '').strip())
    s = re.sub(r'\s*\([^)]*(?:br|brazil|brasil|substituto|h265|lg|pluto|tcl|movieark)[^)]*\)', '', s, flags=re.I)
    s = re.sub(r'\s+(?:via|substituto)\s+.*$', '', s, flags=re.I)
    s = re.sub(r'\s+(?:alt|h265)\s*$', '', s, flags=re.I)
    return re.sub(r'\s+', ' ', s).strip() or str(raw_name or '').strip()


def infer_pt_group(title: str, fallback: str) -> str:
    if fallback and fallback != 'Canais':
        return fallback
    n = normalize(title)
    if re.search(r'\b(news|noticia|jornal|cnn|cnbc|jovem pan|bm&c|euronews|metropoles|oeste tv|veja|new brasil|bandnews|bloomberg)\b', n):
        return 'Notícias'
    if re.search(r'\b(sport|esport|futebol|ufc|mma|pfl|sft|glory|kickboxing|tennis|fuel tv|red bull|fifa|caze|goat|desimpedidos|acelerados|racer|gptv|woohoo)\b', n):
        return 'Esportes'
    if re.search(r'\b(cine|filme|cinema|filmelier|adrenalina|runtime|xumo|cindie|moviesphere|dark matter|cinespanto)\b', n):
        return 'Filmes'
    if re.search(r'\b(anime|naruto|boruto|one piece|death note|hunter x hunter|pokemon|tokusato|sato\+|dragon ball)\b', n):
        return 'Animes'
    if re.search(r'\b(nick|bob esponja|monica|dpa|sonic|padrinhos|tartarugas|kids|junior|infantil|moranguinho)\b', n):
        return 'Infantil'
    if re.search(r'\b(serie|chosen|malhacao|z nation|heartland|rookie blue|filmrise|romcom|k-drama|clube do terror|walking dead|chris|shark tank|emocoes)\b', n):
        return 'Séries'
    return 'Entretenimento'


def resolve_selected_key(raw_name: str, selected: dict[str, str], compact_selected: dict[str, str]) -> str | None:
    if FOREIGN_SKIP_RE.search(raw_name or ''):
        return None
    cleaned = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', str(raw_name or ''))
    cleaned = re.sub(r'^\d{2,4}\s+', '', cleaned.strip())
    cleaned = re.sub(r'\s+(?:via|substituto)\s+.*$', '', cleaned, flags=re.I)
    norm = normalize(cleaned)
    if not norm:
        return None
    direct = 'channel:' + norm
    if direct in selected:
        return direct
    variants = [norm]
    stripped = norm
    for _ in range(4):
        next_s = re.sub(r'\s+(?:fhd|uhd|hd|sd|4k|br|brazil|brasil|latin america brazil|latin america|1080p|720p|576p|480p|24h|alt|h265|fast|em portugues|portuguese)$', '', stripped).strip()
        if not next_s or next_s == stripped:
            break
        stripped = next_s
        variants.append(stripped)
    for v in variants:
        if ('channel:' + v) in selected:
            return 'channel:' + v
        mapped = ALIASES.get(v)
        if mapped and ('channel:' + mapped) in selected:
            return 'channel:' + mapped
        comp = re.sub(r'[^a-z0-9]+', '', v)
        if comp in compact_selected:
            return compact_selected[comp]
    return None


def parse_m3u_format(text: str, origin: str, selected: dict[str, str], compact_selected: dict[str, str], candidates: dict[str, list[dict]], channel_meta: dict[str, dict]):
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
            line = line.replace(' ', '%20')
            if pending_title and valid_stream_url(line) and not re.search(r'\bh265\b', pending_title, re.I):
                ck = resolve_selected_key(pending_title, selected, compact_selected)
                if ck:
                    disp_title = clean_display_title(pending_title)
                    disp_group = infer_pt_group(disp_title, pending_group)
                    meta = channel_meta.setdefault(ck, {'title': disp_title, 'group': disp_group, 'logo': pending_logo})
                    if (not meta['group'] or meta['group'] == 'Canais') and disp_group:
                        meta['group'] = disp_group
                    if not meta['logo'] and pending_logo:
                        meta['logo'] = pending_logo
                    candidates[ck].append({
                        'channel_key': ck,
                        'title': meta['title'],
                        'group': meta['group'] or 'Canais',
                        'logo': meta['logo'],
                        'url': clean_field(line),
                        'qualidade': 'HD' if 'hd' in pending_title.lower() or '1080' in pending_title or '720' in pending_title else '',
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


def http_get_bytes_final(url: str, referer: str, ua: str, max_bytes: int, extra_headers: dict | None = None) -> tuple[int, str, str, bytes]:
    headers = {'User-Agent': ua or DEFAULT_UA, 'Accept': '*/*', 'Connection': 'close'}
    if referer:
        headers['Referer'] = referer
    if extra_headers:
        headers.update(extra_headers)
    req = Request(url, headers=headers)
    with urlopen(req, timeout=REQUEST_TIMEOUT, context=SSL_CTX) as resp:
        code = getattr(resp, 'status', 200)
        ctype = (resp.headers.get('Content-Type') or '').lower()
        final_url = resp.geturl() or url
        data = resp.read(max_bytes)
        return code, ctype, final_url, data


def http_get_bytes(url: str, referer: str, ua: str, max_bytes: int, extra_headers: dict | None = None) -> tuple[int, str, bytes]:
    code, ctype, _, data = http_get_bytes_final(url, referer, ua, max_bytes, extra_headers)
    return code, ctype, data


def is_html_payload(ctype: str, data: bytes) -> bool:
    if 'text/html' in ctype:
        return True
    head = data[:256].lstrip().lower()
    return head.startswith(b'<!doctype') or head.startswith(b'<html') or (head.startswith(b'<?xml') and b'<error' in head)


def is_valid_media_bytes(data: bytes) -> bool:
    if not data or len(data) < 188:
        return False
    if data[0] == 0x47 and (len(data) <= 188 or data[188] == 0x47):
        return True
    head64 = data[:64]
    if any(tag in head64 for tag in (b'ftyp', b'moov', b'moof', b'styp', b'sidx')):
        return True
    if data.startswith(b'ID3') or (data[0] == 0xFF and (data[1] & 0xF6) == 0xF0):
        return True
    if data.startswith(b'\x1a\x45\xdf\xa3'):
        return True
    return False


def load_gemini_api_key() -> str:
    env_key = os.environ.get('GEMINI_API_KEY', '').strip()
    if env_key:
        return env_key
    if sys.platform == 'win32':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as rk:
                val, _ = winreg.QueryValueEx(rk, 'GEMINI_API_KEY')
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except OSError:
            pass
    return ''


def extract_frame_jpeg(payload: bytes) -> bytes | None:
    if not FFMPEG_BIN or not payload:
        return None
    try:
        proc = subprocess.run(
            [
                FFMPEG_BIN, '-v', 'error', '-i', 'pipe:0',
                '-frames:v', '1',
                '-vf', "scale='min(640,iw)':-2",
                '-q:v', '6',
                '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1',
            ],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=6,
        )
        if proc.returncode == 0 and proc.stdout and len(proc.stdout) >= 500:
            return proc.stdout
    except Exception:
        pass
    return None


def _extract_noul_prob(ans) -> float:
    if not isinstance(ans, dict):
        return 0.0
    for key in ('noul', 'probability', 'value', 'score'):
        val = ans.get(key)
        if isinstance(val, (int, float)):
            return float(val)
    return 0.0


def check_frame_visual_decision(frame_jpg: bytes, api_key: str) -> tuple[bool, str, float]:
    """Avalia um frame JPEG via Gemini Decisions API (0 output tokens). Fail-open em erro transitorio."""
    if not frame_jpg or not api_key:
        return True, 'skipped', 0.0
    payload = {
        'model': DECISION_MODEL,
        'input': [
            {'type': 'text', 'text': VISUAL_RUBRIC['context']},
            {'type': 'image', 'mime_type': 'image/jpeg', 'data': base64.b64encode(frame_jpg).decode('ascii')},
        ],
        'questions': VISUAL_RUBRIC['questions'],
    }
    req = Request(
        DECISIONS_URL,
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'x-goog-api-key': api_key,
        },
        method='POST',
    )
    try:
        for attempt in range(2):
            try:
                with urlopen(req, timeout=20, context=SSL_CTX) as resp:
                    body = resp.read(256 * 1024)
                break
            except HTTPError as he:
                if he.code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(2.5)
                    continue
                return True, f'api_error_http_{he.code}', 0.0
        parsed = json.loads(body.decode('utf-8', errors='replace') or '{}')
        answers = parsed.get('answers') or {}
        worst_id = 'ok'
        worst_prob = 0.0
        for qid in VISUAL_RUBRIC['questions']:
            prob = _extract_noul_prob(answers.get(qid))
            if prob > worst_prob:
                worst_prob = prob
                worst_id = qid
            if prob >= VISUAL_REJECT_THRESHOLD:
                return False, f'{qid}:{prob:.2f}', prob
        return True, f'ok:{worst_prob:.2f}', worst_prob
    except Exception as exc:
        return True, f'api_error_{type(exc).__name__}', 0.0


def probe_streams_with_ffprobe(payload: bytes) -> tuple[bool, int]:
    """Retorna (valido, height). Quando ffprobe nao consegue inspecionar chunk, retorna (True, 0)."""
    if not FFPROBE_BIN or not payload:
        return True, 0
    try:
        proc = subprocess.run(
            [FFPROBE_BIN, '-v', 'quiet', '-print_format', 'json', '-show_streams', '-i', 'pipe:0'],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
        if proc.returncode != 0 or not proc.stdout:
            return False, 0
        info = json.loads(proc.stdout.decode('utf-8', errors='ignore') or '{}')
        streams = info.get('streams') or []
        if not streams:
            return False, 0
        has_video = any(s.get('codec_type') == 'video' for s in streams)
        has_audio = any(s.get('codec_type') == 'audio' for s in streams)
        if not (has_video and has_audio):
            return False, 0
        heights = [int(s.get('height') or 0) for s in streams if s.get('codec_type') == 'video']
        return True, max(heights) if heights else 0
    except Exception:
        return True, 0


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


def extract_hls_segments_with_durations(playlist_text: str, base_url: str) -> tuple[str | None, list[tuple[str, float]]]:
    init_url = None
    segments: list[tuple[str, float]] = []
    last_dur = 0.0
    for raw in playlist_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith('#EXT-X-MAP:'):
            m = re.search(r'URI="([^"]+)"', line)
            if m and not init_url:
                init_url = urljoin(base_url, m.group(1))
        elif line.startswith('#EXTINF:'):
            m = re.match(r'#EXTINF:([0-9]+(?:\.[0-9]+)?)', line)
            if m:
                last_dur = float(m.group(1))
        elif not line.startswith('#'):
            segments.append((urljoin(base_url, line), last_dur or 4.0))
            last_dur = 0.0
    return init_url, segments


def extract_hls_segments(playlist_text: str, base_url: str) -> tuple[str | None, list[str]]:
    init_url, items = extract_hls_segments_with_durations(playlist_text, base_url)
    return init_url, [u for u, _ in items]


def extract_hls_aes128_key(playlist_text: str, base_url: str) -> str | None:
    for raw in playlist_text.splitlines():
        line = raw.strip()
        if line.startswith('#EXT-X-KEY:') and 'METHOD=AES-128' in line.upper():
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                return urljoin(base_url, m.group(1))
    return None


def extract_frame_from_hls_url(url: str) -> bytes | None:
    if not FFMPEG_BIN or not url:
        return None
    try:
        proc = subprocess.run(
            [
                FFMPEG_BIN, '-v', 'error', '-allowed_extensions', 'ALL',
                '-i', url,
                '-frames:v', '1',
                '-vf', "scale='min(640,iw)':-2",
                '-q:v', '6',
                '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1',
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout and len(proc.stdout) >= 500:
            return proc.stdout
    except Exception:
        pass
    return None


def verify_source(src: dict, capture_frame: bool = False) -> dict:
    """Retorna resultado com status: 'ok', 'slow', 'geo' (bloqueio/timeout recuperavel) ou 'dead'."""
    url = src['url']
    referer = src['referer']
    ua = src['agente']
    t0 = time.monotonic()
    mbps = 0.0
    speed_ratio = 0.0
    try:
        code, ctype, final_url, data = http_get_bytes_final(url, referer, ua, 524288)
        if code in (403, 451):
            return {'status': 'geo', 'src': src}
        if code not in (200, 206) or not data or is_html_payload(ctype, data):
            return {'status': 'dead', 'src': src}
        measured_height = infer_height(src.get('nome', '') + ' ' + src.get('qualidade', ''))
        text = data.decode('utf-8', errors='ignore') if b'#EXTM3U' in data[:512] else ''
        if text:
            media_url = final_url
            media_text = text
            if '#EXT-X-STREAM-INF:' in text:
                var_url, var_h = parse_hls_variant(text, final_url)
                if not var_url:
                    return {'status': 'dead', 'src': src}
                measured_height = max(measured_height, var_h)
                code2, ctype2, final_url2, data2 = http_get_bytes_final(var_url, referer, ua, 524288)
                if code2 in (403, 451):
                    return {'status': 'geo', 'src': src}
                if code2 not in (200, 206) or not data2 or is_html_payload(ctype2, data2):
                    return {'status': 'dead', 'src': src}
                media_url = final_url2
                media_text = data2.decode('utf-8', errors='ignore')
                if '#EXTM3U' not in media_text[:512]:
                    return {'status': 'dead', 'src': src}

            init_url, seg_items = extract_hls_segments_with_durations(media_text, media_url)
            if not seg_items:
                return {'status': 'dead', 'src': src}
            if '#EXT-X-ENDLIST' in media_text and len(seg_items) <= 1:
                return {'status': 'dead', 'src': src}

            seg1, dur1 = seg_items[0]
            if not valid_http_url(seg1):
                return {'status': 'dead', 'src': src}
            t_seg1 = time.monotonic()
            sc, sctype, sdata = http_get_bytes(seg1, referer, ua, 262144, {'Range': 'bytes=0-262143'})
            dl_seg1 = max(time.monotonic() - t_seg1, 0.01)
            if sc in (403, 451):
                return {'status': 'geo', 'src': src}
            if sc not in (200, 206) or len(sdata) < 512 or is_html_payload(sctype, sdata):
                return {'status': 'dead', 'src': src}

            init_bytes = b''
            if init_url and valid_http_url(init_url):
                try:
                    ic, _, idata = http_get_bytes(init_url, referer, ua, 65536)
                    if ic in (200, 206) and idata:
                        init_bytes = idata
                except Exception:
                    pass

            probe_payload = init_bytes + sdata
            aes_key_url = extract_hls_aes128_key(media_text, media_url)
            if aes_key_url and valid_http_url(aes_key_url):
                kc, _, kdata = http_get_bytes(aes_key_url, referer, ua, 64)
                if kc in (403, 451):
                    return {'status': 'geo', 'src': src}
                if kc not in (200, 206) or len(kdata) != 16:
                    return {'status': 'dead', 'src': src}
                t_dl = time.monotonic()
                sc_full, _, sdata_full = http_get_bytes(seg1, referer, ua, 2_621_440)
                dl_sec = max(time.monotonic() - t_dl, 0.01)
                if sc_full not in (200, 206) or len(sdata_full) < 4096:
                    return {'status': 'dead', 'src': src}
                mbps = (len(sdata_full) * 8 / 1_000_000) / dl_sec
                speed_ratio = (dur1 / dl_sec) if dur1 > 0 else 0.0
                if capture_frame and not src.get('_frame_jpg'):
                    frame_jpg = extract_frame_from_hls_url(media_url)
                    if frame_jpg:
                        src['_frame_jpg'] = frame_jpg
                latency_ms = int((time.monotonic() - t0) * 1000)
                src['height'] = measured_height or 720
                src['latency_ms'] = latency_ms
                src['mbps'] = round(mbps, 2)
                src['speed_ratio'] = round(speed_ratio, 2)
                src['host'] = (urlparse(url).hostname or '').lower()
                return {'status': 'ok' if (speed_ratio >= 1.2 or mbps >= 1.5) else 'slow', 'src': src}
            if not is_valid_media_bytes(probe_payload):
                return {'status': 'dead', 'src': src}
            probe_ok, ff_height = probe_streams_with_ffprobe(probe_payload)
            if not probe_ok:
                return {'status': 'dead', 'src': src}
            if ff_height > 0:
                measured_height = max(measured_height, ff_height)

            bench_url, bench_dur = seg_items[-1]
            frame_bytes = probe_payload
            if len(seg_items) > 1 and bench_url != seg1 and valid_http_url(bench_url):
                t_dl = time.monotonic()
                sc_last, _, sdata_last = http_get_bytes(bench_url, referer, ua, 2_621_440)
                dl_sec = max(time.monotonic() - t_dl, 0.01)
                if sc_last not in (200, 206) or len(sdata_last) < 512 or not is_valid_media_bytes(init_bytes + sdata_last):
                    return {'status': 'dead', 'src': src}
                mbps = (len(sdata_last) * 8 / 1_000_000) / dl_sec
                speed_ratio = (bench_dur / dl_sec) if bench_dur > 0 else 0.0
                frame_bytes = init_bytes + sdata_last
            else:
                t_dl = time.monotonic()
                sc_full, _, sdata_full = http_get_bytes(seg1, referer, ua, 2_621_440)
                dl_sec = max(time.monotonic() - t_dl, 0.01)
                if sc_full in (200, 206) and len(sdata_full) >= 512:
                    mbps = (len(sdata_full) * 8 / 1_000_000) / dl_sec
                    speed_ratio = (dur1 / dl_sec) if dur1 > 0 else 0.0
                    frame_bytes = init_bytes + sdata_full
                else:
                    mbps = (len(sdata) * 8 / 1_000_000) / dl_seg1
                    speed_ratio = (dur1 / dl_seg1) if dur1 > 0 else 0.0

            latency_ms = int((time.monotonic() - t0) * 1000)
            host = (urlparse(url).hostname or '').lower()
            enriched = {
                **src,
                'latency_ms': latency_ms,
                'height': measured_height,
                'host': host,
                'mbps': round(mbps, 2),
                'speed_ratio': round(speed_ratio, 2),
            }
            if bench_dur > 0 and speed_ratio < 0.85:
                return {'status': 'slow', 'src': enriched}
            if capture_frame:
                frame_jpg = extract_frame_jpeg(frame_bytes)
                if frame_jpg:
                    enriched['_frame_jpg'] = frame_jpg
            return {'status': 'ok', 'src': enriched}
        elif len(data) < 2048 or not is_valid_media_bytes(data):
            return {'status': 'dead', 'src': src}
        else:
            probe_ok, ff_height = probe_streams_with_ffprobe(data)
            if not probe_ok:
                return {'status': 'dead', 'src': src}
            if ff_height > 0:
                measured_height = max(measured_height, ff_height)
            frame_bytes = data
            t_raw = time.monotonic()
            try:
                rc, _, rdata = http_get_bytes(url, referer, ua, 1_048_576)
                dl_raw = max(time.monotonic() - t_raw, 0.01)
                if rc in (200, 206) and len(rdata) >= 2048:
                    mbps = (len(rdata) * 8 / 1_000_000) / dl_raw
                    frame_bytes = rdata
            except Exception:
                dl_raw = max(time.monotonic() - t0, 0.01)
                mbps = (len(data) * 8 / 1_000_000) / dl_raw

        latency_ms = int((time.monotonic() - t0) * 1000)
        host = (urlparse(url).hostname or '').lower()
        enriched = {**src, 'latency_ms': latency_ms, 'height': measured_height, 'host': host, 'mbps': round(mbps, 2), 'speed_ratio': round(speed_ratio, 2)}
        if capture_frame:
            frame_jpg = extract_frame_jpeg(frame_bytes)
            if frame_jpg:
                enriched['_frame_jpg'] = frame_jpg
        return {'status': 'ok', 'src': enriched}
    except HTTPError as exc:
        if getattr(exc, 'code', 0) in (403, 451):
            return {'status': 'geo', 'src': src}
        return {'status': 'dead', 'src': src}
    except (TimeoutError, URLError, ssl.SSLError, OSError):
        return {'status': 'geo', 'src': src}
    except ValueError:
        return {'status': 'dead', 'src': src}


def uptime_score(rec: dict | None) -> float:
    if not rec:
        return 0.5
    ok = int(rec.get('ok', 0))
    fail = int(rec.get('fail', 0))
    return (ok + 1.0) / (ok + fail + 2.0)


def round_robin_by_host(items: list[dict], health: dict[str, dict], limit: int) -> list[dict]:
    by_host: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        it['uptime'] = uptime_score(health.get(source_hash(it)))
        by_host[it['host']].append(it)

    def sort_key(s: dict):
        speed_ok = (s.get('speed_ratio', 0) >= 1.8) or (s.get('speed_ratio', 0) == 0 and s.get('mbps', 0) >= 3.0)
        stable = s['uptime'] >= 0.65
        fast_pl = s['latency_ms'] < 2500
        return (
            not speed_ok,
            not stable,
            not fast_pl,
            -round(s['uptime'], 2),
            s['height'] < 1080,
            -s['height'],
            -round(s.get('speed_ratio', 0), 1),
            -round(s.get('mbps', 0), 1),
            s['latency_ms'],
            s['url'],
        )

    for host in by_host:
        by_host[host].sort(key=sort_key)
    hosts_sorted = sorted(by_host.keys(), key=lambda h: sort_key(by_host[h][0]))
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


def load_previous_active_blocks() -> dict[str, dict]:
    path = ROOT / 'canais-ativos.txt'
    if not path.is_file():
        return {}
    blocks: dict[str, dict] = {}
    cur = None
    cur_src = None
    for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, v = line.split(':', 1)
        k = k.strip().lower()
        v = v.strip()
        if k == 'canal':
            if cur and cur.get('sources'):
                blocks[cur['ck']] = cur
            ck = 'channel:' + normalize(v)
            cur = {'ck': ck, 'title': v, 'group': 'Canais', 'logo': '', 'sources': []}
            cur_src = None
        elif cur is not None:
            if k == 'categoria':
                cur['group'] = v
            elif k == 'logo':
                cur['logo'] = v
            elif k == 'fonte':
                cur_src = {'url': v, 'qualidade': '', 'nome': '', 'referer': '', 'agente': ''}
                cur['sources'].append(cur_src)
            elif cur_src is not None and k in ('qualidade', 'nome', 'referer', 'agente'):
                cur_src[k] = v
    if cur and cur.get('sources'):
        blocks[cur['ck']] = cur
    return blocks


def load_health() -> dict[str, dict]:
    path = ROOT / 'canais-saude.json'
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def main() -> None:
    parser = argparse.ArgumentParser(description='Valida fontes publicas de canais ao vivo do Cine.')
    parser.add_argument('--skip-visual', action='store_true', help='Desliga o filtro visual via Gemini Decisions API.')
    parser.add_argument('--visual-max', type=int, default=0, help='Limite maximo de frames novos enviados ao QA visual (0 = sem limite).')
    parser.add_argument('--no-write', action='store_true', help='Executa verificacao sem gravar arquivos de saida.')
    args = parser.parse_args()

    api_key = '' if args.skip_visual else load_gemini_api_key()
    capture_visual = bool(api_key and FFMPEG_BIN and not args.skip_visual)

    selected_lines = (ROOT / 'selected-public-channels.txt').read_text(encoding='utf-8').splitlines()
    selected: dict[str, str] = {}
    compact_selected: dict[str, str] = {}
    for ln in selected_lines:
        s = ln.strip()
        if s.startswith('channel:') and len(s) > 8:
            name = s[8:]
            selected[s] = name
            comp = re.sub(r'[^a-z0-9]+', '', name)
            if comp and comp not in compact_selected:
                compact_selected[comp] = s

    candidates: dict[str, list[dict]] = defaultdict(list)
    channel_meta: dict[str, dict] = {}
    health = load_health()

    extra_path = ROOT / 'extra-channel-sources.txt'
    if extra_path.is_file():
        parse_saimo_format(extra_path.read_text(encoding='utf-8'), 'extra', selected, candidates, channel_meta)

    previous_blocks = load_previous_active_blocks()
    saimo_failed = False
    for label, fetcher, parser_fn in [
        ('saimo', lambda: fetch_text(SAIMO_URL, 12.0), lambda body, org, sel, cand, meta: parse_saimo_format(body, org, sel, cand, meta)),
        ('iptv-org-br', lambda: fetch_text(IPTV_ORG_BR_URL, 12.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('iptv-org-por', lambda: fetch_text(IPTV_ORG_POR_URL, 12.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('free-tv', lambda: fetch_text(FREE_TV_BR_URL, 12.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('pluto-br', lambda: fetch_text(PLUTO_TV_BR_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('iptv-org-pluto-br', lambda: fetch_text(IPTV_ORG_PLUTO_BR_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('lg-br', lambda: fetch_text(LG_CHANNELS_BR_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('samsung-br', lambda: fetch_text(SAMSUNG_TV_PLUS_BR_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('brito-essenciais', lambda: fetch_text(BRITO_ESSENCIAIS_URL, 12.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('brito-brasil', lambda: fetch_text(BRITO_BRASIL_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('leandro-aberta', lambda: fetch_text(LEANDRO_ABERTA_URL, 12.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('leandro-brasil', lambda: fetch_text(LEANDRO_BRASIL_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
        ('peixoto-brasil', lambda: fetch_text(PEIXOTO_BRASIL_URL, 15.0), lambda body, org, sel, cand, meta: parse_m3u_format(body, org, sel, compact_selected, cand, meta)),
    ]:
        try:
            body = fetcher()
            parser_fn(body, label, selected, candidates, channel_meta)
        except Exception as exc:
            if label == 'saimo':
                saimo_failed = True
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
    visual_bad_candidates: dict[str, list[dict]] = defaultdict(list)
    slow_candidates: dict[str, list[dict]] = defaultdict(list)
    geo_candidates: dict[str, list[dict]] = defaultdict(list)
    today_obj = date.today()
    today_str = today_obj.isoformat()
    recent_cutoff = (today_obj - timedelta(days=3)).isoformat()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(verify_source, src, capture_visual) for src in unique_candidates]
        for fut in as_completed(futures):
            try:
                out = fut.result()
            except Exception:
                continue
            src = out['src']
            sh = source_hash(src)
            rec = health.setdefault(sh, {'ok': 0, 'fail': 0, 'last_ok': ''})
            if rec['ok'] + rec['fail'] >= 60:
                rec['ok'] = int(rec['ok'] * 0.8)
                rec['fail'] = int(rec['fail'] * 0.8)
            if out['status'] == 'ok':
                rec['ok'] += 1
                rec['last_ok'] = today_str
                verified_by_channel[src['channel_key']].append(src)
            elif out['status'] == 'slow':
                rec['fail'] += 1
                slow_candidates[src['channel_key']].append(src)
            elif out['status'] == 'geo':
                rec['fail'] += 1
                if rec.get('last_ok', '') >= recent_cutoff or src['origin'] in ('extra', 'saimo'):
                    geo_candidates[src['channel_key']].append(src)
            else:
                rec['fail'] += 1

    visual_checked = 0
    visual_cached = 0
    visual_rejected = 0
    if capture_visual:
        to_inspect: list[tuple[str, dict, str, bytes]] = []
        for ck, src_list in list(verified_by_channel.items()):
            for src in src_list:
                sh = source_hash(src)
                rec = health.setdefault(sh, {'ok': 0, 'fail': 0, 'last_ok': ''})
                if rec.get('visual_ok') is True and rec.get('visual_checked_at') == today_str and not str(rec.get('visual_reason', '')).startswith('api_error'):
                    visual_cached += 1
                    continue
                frame_jpg = src.get('_frame_jpg')
                if not frame_jpg:
                    continue
                if args.visual_max > 0 and len(to_inspect) >= args.visual_max:
                    continue
                to_inspect.append((ck, src, sh, frame_jpg))

        rejected_hashes_by_channel: dict[str, set[str]] = defaultdict(set)
        if to_inspect:
            with ThreadPoolExecutor(max_workers=VISUAL_MAX_WORKERS) as vpool:
                vfuts = {
                    vpool.submit(check_frame_visual_decision, frame_jpg, api_key): (ck, src, sh)
                    for ck, src, sh, frame_jpg in to_inspect
                }
                for fut in as_completed(vfuts):
                    ck, src, sh = vfuts[fut]
                    v_ok, v_reason, _ = fut.result()
                    visual_checked += 1
                    rec = health.setdefault(sh, {'ok': 0, 'fail': 0, 'last_ok': ''})
                    rec['visual_reason'] = v_reason
                    if v_reason.startswith('api_error'):
                        rec.pop('visual_checked_at', None)
                        rec.pop('visual_ok', None)
                        continue
                    rec['visual_ok'] = v_ok
                    rec['visual_checked_at'] = today_str
                    if not v_ok:
                        visual_rejected += 1
                        rejected_hashes_by_channel[ck].add(sh)
                        rec['fail'] += 1
                        rec['ok'] = max(0, int(rec.get('ok', 0)) - 1)
                        visual_bad_candidates[ck].append(src)
                        print(f"Visual QA REJECT [{ck}] {v_reason} -> {src['url']}")

        for ck, bad_hashes in rejected_hashes_by_channel.items():
            kept = [s for s in verified_by_channel[ck] if source_hash(s) not in bad_hashes]
            if kept:
                verified_by_channel[ck] = kept
            else:
                del verified_by_channel[ck]

    for mapping in (verified_by_channel, visual_bad_candidates, slow_candidates, geo_candidates):
        for lst in mapping.values():
            for item in lst:
                item.pop('_frame_jpg', None)

    approved_channels = len(verified_by_channel)
    if approved_channels < 20:
        raise SystemExit(f'Poucos canais aprovados ({approved_channels}); abortando para preservar arquivos atuais.')

    active_hashes = {source_hash(s) for s in unique_candidates}
    pruned_health = {k: v for k, v in health.items() if k in active_hashes or v.get('last_ok', '') >= recent_cutoff}

    visual_header = (
        f'# QA visual ({DECISION_MODEL}): verificadas={visual_checked} cache={visual_cached} rejeitadas={visual_rejected}'
        if capture_visual else '# QA visual: skipped'
    )
    active_lines = [
        f'# CINE TV AO VIVO — FONTES ATIVAS VERIFICADAS ({today_str})',
        f'# {approved_channels} canais verificados (video+audio) de {len(unique_candidates)} candidatas.',
        visual_header,
        '',
    ]
    tsv_lines = [
        f'# Cine: live stream verification updated by GitHub Actions ({today_str})',
        '# Format: channel:<norm>\\tSHA-256(URL + LF + Referer + LF + User-Agent)',
    ]

    preserved_count = 0
    if saimo_failed:
        for pck, pblock in previous_blocks.items():
            if pck in selected and pck not in channel_meta:
                channel_meta[pck] = {'title': pblock['title'], 'group': pblock['group'], 'logo': pblock['logo']}

    total_approved_sources = 0
    for ck in sorted(channel_meta):
        meta = channel_meta[ck]
        verified = round_robin_by_host(verified_by_channel.get(ck, []), pruned_health, MAX_SOURCES_PER_CHANNEL)
        if verified:
            total_approved_sources += len(verified)
            chosen = verified
            for src in verified:
                tsv_lines.append(f'{ck}\t{source_hash(src)}')
        elif extra_fallbacks.get(ck):
            chosen = extra_fallbacks[ck]
        elif slow_candidates.get(ck):
            chosen = sorted(slow_candidates[ck], key=lambda s: (-s.get('speed_ratio', 0), -s.get('mbps', 0)))[:2]
        elif geo_candidates.get(ck):
            geo_sorted = sorted(geo_candidates[ck], key=lambda s: -uptime_score(pruned_health.get(source_hash(s))))
            chosen = geo_sorted[:2]
        elif saimo_failed and ck in previous_blocks:
            chosen = previous_blocks[ck]['sources']
            preserved_count += 1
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
                pct = int(round(src.get('uptime', 0.5) * 100))
                if src.get('mbps'):
                    active_lines.append(f"nome: Verificada ({pct}% · {src['mbps']:.1f} Mbps)")
                else:
                    active_lines.append(f"nome: Verificada ({pct}% · {src['latency_ms']} ms)")
            if src.get('referer'):
                active_lines.append(f"referer: {src['referer']}")
            if src.get('agente'):
                active_lines.append(f"agente: {src['agente']}")
        active_lines.append('')

    if not args.no_write:
        (ROOT / 'canais-ativos.txt').write_text('\n'.join(active_lines).rstrip() + '\n', encoding='utf-8')
        (ROOT / 'canais-verificados.tsv').write_text('\n'.join(tsv_lines) + '\n', encoding='utf-8')
        (ROOT / 'canais-saude.json').write_text(json.dumps(pruned_health, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')

    visual_summary = (
        f'visual_checked={visual_checked} visual_cached={visual_cached} visual_rejected={visual_rejected}'
        if capture_visual else 'visual_qa=skipped'
    )
    print(f'canais_aprovados={approved_channels} preservados_saimo={preserved_count} fontes_aprovadas={total_approved_sources} geo_fallbacks={sum(1 for ck in channel_meta if not verified_by_channel.get(ck) and geo_candidates.get(ck))} total_testadas={len(unique_candidates)} {visual_summary}')


if __name__ == '__main__':
    main()
