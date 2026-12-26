"""Gera destaques.tsv: lançamentos recentes mais bem avaliados no TMDB, lidos pelo app Cine.

Roda toda semana pelo GitHub Actions (.github/workflows/destaques.yml). O app cruza a lista com o
catálogo de cada aparelho, então funciona também em aparelhos sem chave TMDB.
A credencial (chave v3 ou token de leitura) vem do segredo TMDB_KEY e nunca é gravada.
"""
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json, os, re

output = Path(__file__).resolve().parent / 'destaques.tsv'
credential = os.environ.get('TMDB_KEY', '').strip()
if not credential: raise SystemExit('Defina o segredo TMDB_KEY com a chave do TMDB.')
api_key = re.fullmatch(r'[0-9a-fA-F]{32}', credential) is not None


def get(path, **params):
    params.setdefault('language', 'pt-BR')
    if api_key: params['api_key'] = credential
    request = Request('https://api.themoviedb.org/3' + path + '?' + urlencode(params), headers={'Accept': 'application/json'})
    if not api_key: request.add_header('Authorization', 'Bearer ' + credential)
    with urlopen(request, timeout=20) as response: return json.load(response)


def clean(text): return re.sub(r'[\t\r\n]+', ' ', text or '').strip()


today = date.today()
year_ago = (today - timedelta(days=365)).isoformat()
half_year = (today - timedelta(days=180)).isoformat()
fourteen_months = (today - timedelta(days=420)).isoformat()
SKIP_TV_GENRES = {10763, 10764, 10766, 10767}


def append_unique(target, seen, kind, item, min_votes=0, min_date=''):
    if not item or item.get('adult'):
        return
    tmdb_id = item.get('id')
    if not tmdb_id:
        return
    if kind == 's' and any(g in SKIP_TV_GENRES for g in (item.get('genre_ids') or [])):
        return
    if int(item.get('vote_count') or 0) < min_votes:
        return
    raw_date = (item.get('release_date') if kind == 'f' else item.get('first_air_date')) or ''
    if min_date and (not raw_date or raw_date[:10] < min_date):
        return
    key = (kind, tmdb_id)
    if key in seen:
        return
    seen.add(key)
    rating = max(float(item.get('vote_average') or 0), 0.1)
    if kind == 'f':
        year = raw_date[:4]
        title, original = item.get('title'), item.get('original_title')
    else:
        year = raw_date[:4]
        title, original = item.get('name'), item.get('original_name')
    target.append((kind, tmdb_id, rating, year, title, original))


# destaques.tsv: Em alta na semana (Trending real) + Populares recentes + Complemento bem avaliado.
rows = []
seen_rows = set()
for page in range(1, 6):
    movies = get('/trending/movie/week', page=page).get('results') or []
    shows = get('/trending/tv/week', page=page).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(rows, seen_rows, 'f', movies[i], min_votes=15)
        if i < len(shows):
            append_unique(rows, seen_rows, 's', shows[i], min_votes=15)

for page in range(1, 6):
    movies = get('/discover/movie', sort_by='popularity.desc', include_adult='false', page=page,
                 **{'vote_count.gte': 50, 'primary_release_date.gte': year_ago, 'primary_release_date.lte': today.isoformat()}).get('results') or []
    shows = get('/discover/tv', sort_by='popularity.desc', page=page, without_genres='10763,10764,10766,10767',
                **{'vote_count.gte': 40, 'air_date.gte': year_ago, 'air_date.lte': today.isoformat()}).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(rows, seen_rows, 'f', movies[i], min_votes=50)
        if i < len(shows):
            append_unique(rows, seen_rows, 's', shows[i], min_votes=40)

for page in range(1, 4):
    movies = get('/discover/movie', sort_by='vote_average.desc', include_adult='false', page=page,
                 **{'vote_count.gte': 150, 'primary_release_date.gte': year_ago, 'primary_release_date.lte': today.isoformat()}).get('results') or []
    shows = get('/discover/tv', sort_by='vote_average.desc', page=page, without_genres='10763,10764,10766,10767',
                **{'vote_count.gte': 150, 'air_date.gte': year_ago, 'air_date.lte': today.isoformat()}).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(rows, seen_rows, 'f', movies[i], min_votes=150)
        if i < len(shows):
            append_unique(rows, seen_rows, 's', shows[i], min_votes=150)

lines = ['# Em alta na semana e populares recentes no TMDB, gerado em ' + today.isoformat(),
         '# tipo\tid\tnota\tano\ttítulo\ttítulo original']
lines += [f'{kind}\t{tmdb}\t{rating:.1f}\t{year}\t{clean(title)}\t{clean(original)}' for kind, tmdb, rating, year, title, original in rows]
output.write_text('\n'.join(lines) + '\n', encoding='utf8')
print(f'{len(rows)} títulos em {output.name}.')

# novos.tsv: Em cartaz/no ar (sem reexibições antigas) + Lançamentos 0-6m por popularidade + 6-14m (alta presença em VOD).
sorted_recent = []
seen_recent = set()
for page in range(1, 4):
    movies = get('/movie/now_playing', region='BR', page=page).get('results') or []
    shows = get('/tv/on_the_air', page=page).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(sorted_recent, seen_recent, 'f', movies[i], min_votes=10, min_date=fourteen_months)
        if i < len(shows):
            append_unique(sorted_recent, seen_recent, 's', shows[i], min_votes=10)

for page in range(1, 7):
    movies = get('/discover/movie', sort_by='popularity.desc', include_adult='false', page=page,
                 **{'vote_count.gte': 25, 'primary_release_date.gte': half_year, 'primary_release_date.lte': today.isoformat()}).get('results') or []
    shows = get('/discover/tv', sort_by='popularity.desc', page=page, without_genres='10763,10764,10766,10767',
                **{'vote_count.gte': 15, 'first_air_date.gte': half_year, 'first_air_date.lte': today.isoformat()}).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(sorted_recent, seen_recent, 'f', movies[i], min_votes=25)
        if i < len(shows):
            append_unique(sorted_recent, seen_recent, 's', shows[i], min_votes=15)

for page in range(1, 6):
    movies = get('/discover/movie', sort_by='popularity.desc', include_adult='false', page=page,
                 **{'vote_count.gte': 50, 'primary_release_date.gte': fourteen_months, 'primary_release_date.lte': half_year}).get('results') or []
    shows = get('/discover/tv', sort_by='popularity.desc', page=page, without_genres='10763,10764,10766,10767',
                **{'vote_count.gte': 30, 'first_air_date.gte': fourteen_months, 'first_air_date.lte': half_year}).get('results') or []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            append_unique(sorted_recent, seen_recent, 'f', movies[i], min_votes=50)
        if i < len(shows):
            append_unique(sorted_recent, seen_recent, 's', shows[i], min_votes=30)

recent_lines = ['# Em cartaz, no ar e lançamentos populares no TMDB, gerado em ' + today.isoformat(),
                '# tipo\tid\tnota\tano\ttítulo\ttítulo original']
recent_lines += [f'{kind}\t{tmdb}\t{rating:.1f}\t{year}\t{clean(title)}\t{clean(original)}'
                 for kind, tmdb, rating, year, title, original in sorted_recent]
(output.parent / 'novos.tsv').write_text('\n'.join(recent_lines) + '\n', encoding='utf8')
print(f'{len(sorted_recent)} títulos em novos.tsv.')

# temas.tsv: fileiras temáticas ("=") e sagas em ordem de lançamento ("@"), as mesmas do Cine Android (Themes.java).
THEMES = [
    ('=Super-heróis em ação', '/discover/movie', {'with_keywords': 9715}),
    ('=Baseado em fatos reais', '/discover/movie', {'with_keywords': 9672}),
    ('=Perdidos no espaço', '/discover/movie', {'with_keywords': 9882}),
    ('=Viagem no tempo', '/discover/movie', {'with_keywords': 4379}),
    ('=O assalto perfeito', '/discover/movie', {'with_keywords': 10051}),
    ('=Na linha de frente', '/discover/movie', {'with_genres': 10752}),
    ('=Quando o desastre chega', '/discover/movie', {'with_keywords': 10617}),
    ('=Apocalipse zumbi', '/discover/movie', {'with_keywords': 12377}),
    ('=Esporte e superação', '/discover/movie', {'with_keywords': 6075}),
    ('=Sessão de terror', '/discover/movie', {'with_genres': 27}),
    ('=Noite em família', '/discover/movie', {'with_genres': 10751}),
    ('=Curtinhos (menos de 100 min)', '/discover/movie', {'with_runtime.lte': 100, 'with_runtime.gte': 70}),
    ('=Épicos de fôlego (2h30+)', '/discover/movie', {'with_runtime.gte': 150}),
    ('=Clássicos dos anos 90', '/discover/movie', {'primary_release_date.gte': '1990-01-01', 'primary_release_date.lte': '1999-12-31'}),
    ('=Clássicos dos anos 80', '/discover/movie', {'primary_release_date.gte': '1980-01-01', 'primary_release_date.lte': '1989-12-31'}),
    ('=Viradas de roteiro', '/discover/movie', {'with_keywords': 10183}),
    ('=Premiados e aclamados', '/discover/movie', {'vote_count.gte': 3000, 'sort_by': 'vote_average.desc'}),
    ('=Animes', '/discover/tv', {'with_keywords': 210024}),
    ('=Séries de crime', '/discover/tv', {'with_genres': 80}),
    ('=Doramas e séries coreanas', '/discover/tv', {'with_original_language': 'ko'}),
    ('=Ação e aventura em série', '/discover/tv', {'with_genres': 10759, 'without_genres': '10763,10764,10766,10767'}),
    ('=Ficção científica e fantasia', '/discover/tv', {'with_genres': 10765, 'without_genres': '10763,10764,10766,10767'}),
    ('=Mistério e suspense', '/discover/tv', {'with_genres': 9648, 'without_genres': '10763,10764,10766,10767'}),
    ('=Comédias para maratonar', '/discover/tv', {'with_genres': 35, 'without_genres': '16,10763,10764,10766,10767'}),
    ('=Dramas aclamados', '/discover/tv', {'with_genres': 18, 'without_genres': '10763,10764,10766,10767', 'vote_count.gte': 500, 'sort_by': 'vote_average.desc'}),
    ('=Séries de super-heróis', '/discover/tv', {'with_keywords': 9715, 'without_genres': '10763,10764,10766,10767'}),
    ('=Séries médicas e hospitalares', '/discover/tv', {'with_keywords': 11612, 'without_genres': '10763,10764,10766,10767'}),
    ('=Animações adultas e clássicas', '/discover/tv', {'with_genres': 16, 'without_keywords': 210024, 'without_genres': '10763,10764,10766,10767'}),
    ('=Séries documentais', '/discover/tv', {'with_genres': 99, 'without_genres': '10763,10764,10766,10767'}),
    ('=Séries em família', '/discover/tv', {'with_genres': 10751, 'without_genres': '10763,10764,10766,10767'}),
    ('=Séries de época e guerra', '/discover/tv', {'with_genres': 10768, 'without_genres': '10763,10764,10766,10767'}),
    ('=Minisséries e histórias fechadas', '/discover/tv', {'with_type': 2, 'without_genres': '10763,10764,10766,10767'}),
]
# Sazonal: abre a lista só na época e some sozinho depois; os aplicativos não precisam de atualização.
if (today.month, today.day) >= (11, 15) or (today.month, today.day) <= (1, 6):
    THEMES.insert(0, ('=Filmes de Natal', '/discover/movie', {'with_keywords': 207317}))
# Universos: um nome pode juntar várias coleções do TMDB.
SAGAS = [('Velozes & Furiosos', 9485), ('Missão: Impossível', 87359), ('Harry Potter', 1241), ('Vingadores', 86311),
         ('Star Wars', 10), ('O Senhor dos Anéis', 119), ('John Wick', 404609), ('Jurassic Park', 328),
         ('Homem-Aranha', 556, 125574, 531241), ('James Bond 007', 645), ('X-Men, Wolverine e Deadpool', 748, 453993, 448150), ('Batman', 120794, 263),
         ('Invocação do Mal', 313086), ('Alien', 8091), ('Planeta dos Macacos', 173710), ('Meu Malvado Favorito', 86066),
         ('Piratas do Caribe', 295), ('Transformers', 8650), ('Toy Story', 10194), ('Shrek', 2150),
         ('Rocky', 1575), ('O Exterminador do Futuro', 528), ('A Era do Gelo', 8354), ('Pânico', 2602),
         ('Indiana Jones', 84), ('Matrix', 2344), ('Jogos Vorazes', 131635), ('Crepúsculo', 33514),
         ('Mad Max', 8945), ('Kung Fu Panda', 77816), ('Hotel Transilvânia', 185103), ('Sonic', 720879)]
# Os aplicativos mostram as 8 primeiras sagas que o catálogo tem: girar a lista por semana faz todas aparecerem.
turn = (today.toordinal() // 7 + 1) * 8 % len(SAGAS)
SAGAS = SAGAS[turn:] + SAGAS[:turn]


def entry(kind, item):
    date_field, title_field, original_field = ('first_air_date', 'name', 'original_name') if kind == 's' else ('release_date', 'title', 'original_title')
    return f"{kind}\t{item['id']}\t{item.get('vote_average', 0):.1f}\t{(item.get(date_field) or '')[:4]}\t{clean(item.get(title_field))}\t{clean(item.get(original_field))}"


themes = ['# Fileiras temáticas (=) e sagas (@) do TMDB, gerado em ' + today.isoformat()]
for name, path, query in THEMES:
    kind = 's' if path.endswith('/tv') else 'f'
    themes.append(name)
    for page in (1, 2):
        opts = {'sort_by': 'popularity.desc', 'include_adult': 'false', 'page': page, 'vote_count.gte': 100}
        opts.update(query)
        themes += [entry(kind, item) for item in get(path, **opts)['results']]
for name, *collections in SAGAS:
    themes.append('@' + name)
    parts = [part for collection in collections for part in get(f'/collection/{collection}').get('parts', [])]
    themes += [entry('f', item) for item in sorted(parts, key=lambda p: p.get('release_date') or '9999')]
(output.parent / 'temas.tsv').write_text('\n'.join(themes) + '\n', encoding='utf8')
print(f'{len(THEMES) + len(SAGAS)} listas em temas.tsv.')
