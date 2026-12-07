# Global Shapers – Official Guides (mirror)

Cópia indexável e pesquisável dos [Official Guides for Global Shapers](https://new.express.adobe.com/webpage/vnOKwPijAc0by),
originalmente publicados como dezenas de páginas Adobe Express (`noindex`, sem busca).
Mantida por voluntários do Hub de Joinville.

- 🇬🇧 https://globalshapersjoinville.github.io/guides/
- 🇧🇷 https://globalshapersjoinville.github.io/pt/guides/

Gerado com [Zensical](https://zensical.org) e publicado pelo GitHub Actions a cada push na `main`.

## Como funciona

| Caminho | O que é |
|---|---|
| `scraper/scrape.py` | Rastreia as páginas Adobe a partir da home, converte cada bloco para Markdown e baixa as imagens |
| `scraper/pages.yml` | Manifesto ID Adobe → slug. Gerado na 1ª vez; pode ser editado (renomear/mover páginas) |
| `scraper/check.py` | Compara cada página original com o site gerado (textos, títulos, listas, imagens, vídeos, links) |
| `docs/en/` | Páginas em inglês **geradas** — não editar à mão |
| `docs/pt/` | Páginas em português (traduções) |
| `reports/dead-links.md` | Links para páginas Adobe que não existem mais |
| `zensical.toml` / `zensical.pt.toml` | Um site por idioma (o Zensical só suporta um idioma por projeto) |
| `scripts/build.sh` | Gera os dois sites em `site/` com o mesmo layout do GitHub Pages |
| `overrides/main.html` | Aviso no topo de cada página: link original, data do scraping (`scraped_at` no front matter) e "Última atualização" |

## Uso local

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. Atualizar o conteúdo a partir da Adobe (usa cache em .scrape-cache/; --refresh baixa de novo)
.venv/bin/python scraper/scrape.py --refresh

# 2. Gerar o site e conferir a fidelidade
ZENSICAL=.venv/bin/zensical scripts/build.sh
.venv/bin/python scraper/check.py

# 3. Visualizar
.venv/bin/python -m http.server -d site 8000   # http://localhost:8000/guides/
# ou, com recarregamento automático (só EN):
.venv/bin/zensical serve
```

Revise o `git diff` e faça commit — o CI só publica, não faz scraping.

## Traduzindo

Cada página em `docs/pt/` começa como cópia do inglês com `translated: false` no front matter.
Enquanto estiver assim, o scraper a atualiza junto com o inglês.

1. Traduza o texto do arquivo em `docs/pt/...` (mantenha links, imagens e os `{ #ancora }` dos títulos — as âncoras ficam iguais nos dois idiomas).
2. Remova o aviso `!!! note "Tradução pendente"`.
3. Marque como traduzida: `.venv/bin/python scraper/scrape.py mark docs/pt/<pagina>.md`
   (põe `translated: true` e registra qual versão do inglês foi traduzida). A partir daí o scraper **nunca** mais mexe no arquivo.

Para ver o que falta ou o que ficou desatualizado (inglês mudou depois da tradução):

```bash
.venv/bin/python scraper/scrape.py status
```

Páginas `outdated` tiveram o inglês alterado depois da tradução: ajuste o texto (veja o `git log -p docs/en/<pagina>.md`) e rode `mark` de novo.

## Publicação

Em *Settings → Pages*, defina **Source = GitHub Actions**. O workflow `.github/workflows/pages.yml` faz o resto.
A raiz do domínio (`root/index.html`) só redireciona para `/guides/` (ou `/pt/guides/` para navegadores em português),
deixando espaço para um futuro site do Hub.
