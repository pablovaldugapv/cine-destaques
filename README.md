# Destaques do Cine

`destaques.tsv` lista os lançamentos mais bem avaliados no TMDB (filmes dos últimos 12 meses e séries com episódios no último ano, mínimo de 150 votos). O app Cine baixa este arquivo e mostra nos Destaques os títulos que existem no catálogo de cada aparelho.

A lista é gerada automaticamente toda segunda e quinta pelo GitHub Actions (`.github/workflows/destaques.yml`), usando o segredo `TMDB_KEY` do repositório. Para gerar na hora: aba Actions → Destaques do TMDB → Run workflow.

Este produto usa a API do TMDB, mas não é endossado nem certificado pelo TMDB.

## Catálogo VOD Saimo

`vod-saimo.m3u` (branch `vod`) reúne filmes, séries e episódios do catálogo público no formato Saimo mantido em `aandradem/Central`. Para cada título com id TMDB é gerada a URL `https://saimo-tv.com.br/api/stream?...`; fontes diretas ficam apenas nos títulos sem id TMDB. O arquivo é gerado sob demanda por `build_vod_saimo.cjs` (workflow `vod.yml`, disparo manual) antes de uma entrega; entre releases ele fica estável para não invalidar o índice compacto dos aparelhos. Para gerar na hora: `node build_vod_saimo.cjs vod-saimo.m3u`.
