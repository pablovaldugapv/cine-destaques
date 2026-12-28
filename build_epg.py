"""Gera epg-br.json compacto a partir de limaale/BrazilTVEPG e vinnyoliveira/epg-br."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import re
import ssl
import time
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

import build_channels as bc

ROOT = Path(__file__).resolve().parent
DEFAULT_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36'
SSL_CTX = ssl.create_default_context()

EPG_SOURCES = [
    ('braziltvepg-all', 'https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/epg.xml', False),
    ('braziltvepg-pluto', 'https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/plutotv.xml', False),
    ('braziltvepg-maissbt', 'https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/maissbt.xml', False),
    ('braziltvepg-xsports', 'https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/xsports.xml', False),
    ('braziltvepg-globo', 'https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/globo.xml', False),
    ('epg-br-24h', 'https://raw.githubusercontent.com/vinnyoliveira/epg-br/main/epg-main-24h.xml.gz', True),
]

XMLTV_TS_RE = re.compile(r'^(\d{14})(?:\s*([+-])(\d{2})(\d{2}))?$')
MAX_PROGRAMMES_PER_CHANNEL = 32
MAX_DESC_LEN = 160


def parse_xmltv_ts(raw: str) -> int:
    s = (raw or '').strip()
    m = XMLTV_TS_RE.match(s)
    if not m:
        return 0
    dt = datetime.strptime(m.group(1), '%Y%m%d%H%M%S')
    if m.group(2):
        sign = 1 if m.group(2) == '+' else -1
        offset = timedelta(hours=int(m.group(3)), minutes=int(m.group(4))) * sign
        dt = dt.replace(tzinfo=timezone(offset))
    else:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def fetch_bytes(url: str, timeout: float = 25.0) -> bytes:
    req = Request(url, headers={'User-Agent': DEFAULT_UA, 'Accept': '*/*'})
    with urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return resp.read(32 * 1024 * 1024)


def clean_str(val: str | None, limit: int = 0) -> str:
    if not val:
        return ''
    s = re.sub(r'\s+', ' ', val).strip()
    if limit > 0 and len(s) > limit:
        s = s[:limit - 1].rstrip() + '…'
    return s


def load_selected():
    selected: dict[str, str] = {}
    compact: dict[str, str] = {}
    for ln in (ROOT / 'selected-public-channels.txt').read_text(encoding='utf-8').splitlines():
        s = ln.strip()
        if s.startswith('channel:') and len(s) > 8:
            selected[s] = s[8:]
            comp = re.sub(r'[^a-z0-9]+', '', s[8:])
            if comp and comp not in compact:
                compact[comp] = s
    return selected, compact


def match_xml_channel(cid: str, names: list[str], selected: dict[str, str], compact: dict[str, str]) -> str | None:
    candidates = list(names) + [re.sub(r'\.[a-z]{2,4}$', '', cid, flags=re.I)]
    for cand in candidates:
        ck = bc.resolve_selected_key(cand, selected, compact)
        if ck:
            return ck
        # Try normalized stripped ID dots/dashes
        alt = re.sub(r'[._-]+', ' ', cand or '').strip()
        if alt and alt != cand:
            ck2 = bc.resolve_selected_key(alt, selected, compact)
            if ck2:
                return ck2
    return None


def main() -> None:
    selected, compact = load_selected()
    now_ms = int(time.time() * 1000)
    min_ms = now_ms - 2 * 3600 * 1000
    max_ms = now_ms + 24 * 3600 * 1000

    # channel_key -> { start_ms: [start_ms, end_ms, title, desc] }
    channels: dict[str, dict[int, list]] = defaultdict(dict)

    for label, url, is_gz in EPG_SOURCES:
        try:
            raw = fetch_bytes(url)
            if is_gz:
                raw = gzip.decompress(raw)
            root = ET.fromstring(raw)
        except Exception as exc:
            print(f'Aviso EPG {label}: {exc}')
            continue

        id_to_ck: dict[str, str] = {}
        for ch_el in root.findall('channel'):
            cid = ch_el.attrib.get('id', '').strip()
            if not cid:
                continue
            names = [dn.text.strip() for dn in ch_el.findall('display-name') if dn.text and dn.text.strip()]
            ck = match_xml_channel(cid, names, selected, compact)
            if ck:
                id_to_ck[cid] = ck

        added = 0
        for p_el in root.findall('programme'):
            cid = p_el.attrib.get('channel', '').strip()
            ck = id_to_ck.get(cid)
            if not ck:
                continue
            start_ms = parse_xmltv_ts(p_el.attrib.get('start', ''))
            end_ms = parse_xmltv_ts(p_el.attrib.get('stop', ''))
            if start_ms <= 0 or end_ms <= start_ms or end_ms < min_ms or start_ms > max_ms:
                continue
            t_el = p_el.find('title')
            title = clean_str(t_el.text if t_el is not None else '', 120)
            if not title:
                continue
            d_el = p_el.find('desc')
            desc = clean_str(d_el.text if d_el is not None else '', MAX_DESC_LEN)
            if start_ms not in channels[ck]:
                channels[ck][start_ms] = [start_ms, end_ms, title, desc]
                added += 1
        print(f'EPG {label}: canais_casados={len(id_to_ck)} programas_novos={added}')

    out_channels: dict[str, list] = {}
    total_progs = 0
    for ck in sorted(channels):
        rows = sorted(channels[ck].values(), key=lambda r: r[0])[:MAX_PROGRAMMES_PER_CHANNEL]
        if rows:
            out_channels[ck] = rows
            total_progs += len(rows)

    if len(out_channels) < 10:
        raise SystemExit(f'Poucos canais EPG ({len(out_channels)}); abortando para preservar epg-br.json.')

    payload = {'v': 1, 'generatedAt': now_ms, 'channels': out_channels}
    out_path = ROOT / 'epg-br.json'
    blob = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    out_path.write_bytes(blob)
    print(f'epg_canais={len(out_channels)} epg_programas={total_progs} tamanho_kb={round(len(blob)/1024, 1)}')


if __name__ == '__main__':
    main()
