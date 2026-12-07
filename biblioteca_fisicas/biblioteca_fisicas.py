#!/usr/bin/env python3
"""
Biblioteca Online de Mulheres da Física
=======================================
Só autoras mulheres. A coleta varre seis tradições científicas:
Rússia/URSS, Alemanha, EUA, Japão, Índia e Brasil.

Fontes (todas abertas e gratuitas):
  - Wikidata  -> lista de físicas e astrofísicas (gênero feminino) por país
  - OpenAlex  -> artigos, livros e capítulos de cada autora
  - Open Library -> livros de cada autora

Instalação:   pip install flask requests
Coletar:      python biblioteca_fisicas.py coletar            (todos os países)
              python biblioteca_fisicas.py coletar Brasil     (um país)
Servir site:  python biblioteca_fisicas.py servir             (http://localhost:5000)
"""
import re
import sqlite3
import sys
import time
import unicodedata
import os
from pathlib import Path

import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import Flask, jsonify, render_template_string, request

BASE_DIR = Path(__file__).resolve().parent
DB = os.environ.get("DATABASE_PATH", str(BASE_DIR / "biblioteca_fisicas.db"))
EMAIL = os.environ.get("OPENALEX_EMAIL", "")  # configure como variável de ambiente
HEADERS = {"User-Agent": "BibliotecaFisicas/2.0" + (f" (mailto:{EMAIL})" if EMAIL else "")}

# País -> IDs do Wikidata (Rússia inclui a União Soviética)
PAISES = {
    "Rússia": ["Q159", "Q15180"],
    "Alemanha": ["Q183"],
    "Estados Unidos": ["Q30"],
    "Japão": ["Q17"],
    "Índia": ["Q668"],
    "Brasil": ["Q155"],
}

OBRAS_POR_AUTORA = 30  # mais citadas de cada autora


# --------------------------------------------------------------------------
# Banco de dados
# --------------------------------------------------------------------------
def conectar():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def criar_banco():
    with conectar() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS autoras (
            qid TEXT PRIMARY KEY,
            nome TEXT NOT NULL,
            pais TEXT,
            nascimento INTEGER,
            orcid TEXT,
            openalex_id TEXT,
            coletada INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS obras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            autora_qid TEXT NOT NULL REFERENCES autoras(qid),
            titulo TEXT NOT NULL,
            ano INTEGER,
            tipo TEXT,          -- artigo | livro | capitulo
            fonte TEXT,         -- periódico ou editora
            doi TEXT,
            url TEXT,
            citacoes INTEGER DEFAULT 0,
            origem TEXT,        -- openalex | openlibrary
            UNIQUE(autora_qid, titulo, ano)
        );
        """)


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------

class APILimitada(Exception):
    pass


class FalhaAPI(Exception):
    pass


def normalizar(txt):
    txt = unicodedata.normalize("NFKD", txt or "")
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return re.sub(r"[^a-z ]", "", txt.lower()).strip()





def get_json(url, params=None, tentativas=3):
    for i in range(tentativas):
        try:
            r = requests.get(
                url,
                params=params,
                headers=HEADERS,
                timeout=30
            )

            
            # Limite de consultas da API
            if r.status_code == 429:
                retry = r.headers.get("Retry-After")

                try:
                    espera = float(retry)
                except (TypeError, ValueError):
                    espera = min(2 ** (i + 1), 20)

                # Não deixar o programa parado durante horas
                if espera > 300:
                    raise APILimitada(
                        f"A API {url} solicitou {espera:.0f} segundos de espera."
                    )

                if i < tentativas - 1:
                    print(
                        f"API ocupada. Nova tentativa em {espera:.1f}s."
                    )
                    time.sleep(espera)
                    continue

                raise APILimitada(
                    "Limite de consultas atingido após várias tentativas."
                )

            
            # Erros temporários do servidor
            if r.status_code in (500, 502, 503, 504):
                if i < tentativas - 1:
                    espera = min(2 ** (i + 1), 20)
                    print(
                        f"Servidor indisponível. Tentando novamente em {espera}s."
                    )
                    time.sleep(espera)
                    continue

                raise FalhaAPI("Servidor indisponível após várias tentativas.")

            r.raise_for_status()
            return r.json()

        except APILimitada:
            raise

        except requests.exceptions.RequestException as e:
            if i < tentativas - 1:
                espera = min(2 ** (i + 1), 20)
                print(f"Erro de conexão: {e}")
                print(f"Nova tentativa em {espera}s.")
                time.sleep(espera)
                continue

            raise FalhaAPI(f"Falha na comunicação com a API: {e}") from e

    raise FalhaAPI("Não foi possível concluir a consulta.")

# --------------------------------------------------------------------------
# 1) Varredura de autoras no Wikidata
# --------------------------------------------------------------------------
SPARQL = """
SELECT DISTINCT ?p ?pLabel ?nasc ?orcid ?oa WHERE {{
  VALUES ?pais {{ {paises} }}
  VALUES ?ocup {{ wd:Q169470 wd:Q752129 }}   # físico(a), astrofísico(a)
  ?p wdt:P31 wd:Q5 ;
     wdt:P21 wd:Q6581072 ;                    # gênero: feminino
     wdt:P106 ?ocup ;
     wdt:P27 ?pais .
  OPTIONAL {{ ?p wdt:P569 ?nasc }}
  OPTIONAL {{ ?p wdt:P496 ?orcid }}
  OPTIONAL {{ ?p wdt:P10283 ?oa }}            # ID OpenAlex
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "pt,en,[AUTO_LANGUAGE]". }}
}}
LIMIT 3000
"""


def coletar_autoras(pais):
    ids = " ".join(f"wd:{q}" for q in PAISES[pais])
    print(f"\n[{pais}] consultando Wikidata...")
    dados = get_json("https://query.wikidata.org/sparql",
                     {"query": SPARQL.format(paises=ids), "format": "json"})
    if not dados:
        return 0
    novas = 0
    with conectar() as con:
        for b in dados["results"]["bindings"]:
            qid = b["p"]["value"].rsplit("/", 1)[-1]
            nome = b["pLabel"]["value"]
            if re.fullmatch(r"Q\d+", nome):   # sem rótulo útil
                continue
            nasc = None
            if "nasc" in b:
                m = re.match(r"-?(\d{4})", b["nasc"]["value"])
                nasc = int(m.group(1)) if m else None
            cur = con.execute(
                """INSERT OR IGNORE INTO autoras
                   (qid, nome, pais, nascimento, orcid, openalex_id)
                   VALUES (?,?,?,?,?,?)""",
                (qid, nome, pais, nasc,
                 b.get("orcid", {}).get("value"),
                 b.get("oa", {}).get("value")))
            novas += cur.rowcount
    print(f"[{pais}] {novas} autoras novas")
    return novas


# --------------------------------------------------------------------------
# 2) Obras da autora: OpenAlex (artigos/livros) + Open Library (livros)
# --------------------------------------------------------------------------
def achar_openalex_id(a):
    """ID do Wikidata > ORCID > busca por nome exato."""
    if a["openalex_id"]:
        return a["openalex_id"]
    if a["orcid"]:
        d = get_json("https://api.openalex.org/authors",
                     {"filter": f"orcid:https://orcid.org/{a['orcid']}",
                      "mailto": EMAIL})
        if d and d.get("results"):
            return d["results"][0]["id"].rsplit("/", 1)[-1]
    d = get_json("https://api.openalex.org/authors",
                 {"search": a["nome"], "per-page": 5, "mailto": EMAIL})
    if d:
        alvo = normalizar(a["nome"])
        for r in d.get("results", []):
            if normalizar(r["display_name"]) == alvo and r.get("works_count", 0) > 0:
                return r["id"].rsplit("/", 1)[-1]
    return None


TIPOS = {"article": "artigo", "preprint": "artigo", "review": "artigo",
         "book": "livro", "monograph": "livro", "book-chapter": "capitulo"}


def obras_openalex(a, oa_id):
    d = get_json("https://api.openalex.org/works", {
        "filter": f"author.id:{oa_id}",
        "sort": "cited_by_count:desc",
        "per-page": OBRAS_POR_AUTORA,
        "mailto": EMAIL})
    saida = []
    for w in (d or {}).get("results", []):
        titulo = w.get("title")
        if not titulo:
            continue
        loc = w.get("primary_location") or {}
        fonte = (loc.get("source") or {}).get("display_name")
        saida.append((a["qid"], titulo, w.get("publication_year"),
                      TIPOS.get(w.get("type"), "artigo"), fonte,
                      w.get("doi"), w.get("doi") or w.get("id"),
                      w.get("cited_by_count", 0), "openalex"))
    return saida


def obras_openlibrary(a):
    d = get_json("https://openlibrary.org/search.json",
                 {"author": a["nome"], "limit": 15,
                  "fields": "title,first_publish_year,key,author_name,publisher"})
    alvo = normalizar(a["nome"])
    saida = []
    for L in (d or {}).get("docs", []):
        # só aceita se ela estiver entre os autores (evita homônimos)
        if alvo not in [normalizar(n) for n in L.get("author_name", [])]:
            continue
        pub = (L.get("publisher") or [None])[0]
        saida.append((a["qid"], L["title"], L.get("first_publish_year"),
                      "livro", pub, None,
                      f"https://openlibrary.org{L['key']}", 0, "openlibrary"))
    return saida

def processar_autora(a):
    """
    Consulta as publicações de uma pesquisadora.
    Não realiza gravações no SQLite.
    """

    oa = achar_openalex_id(a)

    obras = (
        obras_openalex(a, oa) if oa else []
    ) + obras_openlibrary(a)

    return a["qid"], oa, obras



 
def coletar_obras(pais=None):
    with conectar() as con:
        sql = "SELECT * FROM autoras WHERE coletada=0"
        args = ()

        if pais:
            sql += " AND pais=?"
            args = (pais,)

        autoras = con.execute(sql, args).fetchall()

    total = len(autoras)
    print(f"\nBuscando obras de {total} autoras...")

    if total == 0:
        print("Todas as autoras já foram processadas.")
        return

    autoras = [dict(a) for a in autoras]

    concluidas = 0
    falhas = 0

    # Coleta sequencial para reduzir a pressão sobre as APIs
    for indice, a in enumerate(autoras, 1):
        print(
            f"\n[{indice}/{total}] Processando "
            f"{a['nome']} ({a['pais']})..."
        )

        try:
            qid, oa, obras = processar_autora(a)

            # Salva somente depois que as consultas terminarem
            with conectar() as con:
                if oa and not a["openalex_id"]:
                    con.execute(
                        "UPDATE autoras SET openalex_id=? WHERE qid=?",
                        (oa, qid)
                    )

                con.executemany(
                    """INSERT OR IGNORE INTO obras
                       (autora_qid,titulo,ano,tipo,fonte,doi,url,citacoes,origem)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    obras
                )

                con.execute(
                    "UPDATE autoras SET coletada=1 WHERE qid=?",
                    (qid,)
                )

            concluidas += 1

            print(
                f"   Concluída: {len(obras)} obras."
            )

        except APILimitada as e:
            print(f"\nAPI solicitou uma pausa: {e}")
            print("Coleta interrompida com segurança.")
            print("As autoras pendentes poderão ser retomadas.")
            break

        except FalhaAPI as e:
            falhas += 1
            print(f"\nFalha de comunicação: {e}")
            print("Coleta pausada para evitar novas requisições.")
            break

        except Exception as e:
            falhas += 1
            print(f"   Falha em {a['nome']}: {e}")
            print("Autora permanece pendente.")

    print("\nResumo da coleta:")
    print(f"Concluídas nesta execução: {concluidas}")
    print(f"Falhas: {falhas}")
    print("As autoras não concluídas continuam disponíveis para retomada.")



# --------------------------------------------------------------------------
# 3) Site (Flask) — versão 2.0
# --------------------------------------------------------------------------
app = Flask(__name__)

POR_PAGINA = 18

ESTILO = """
:root{--navy:#102b46;--blue:#2463a6;--cyan:#39a6b2;--ink:#172536;--muted:#687789;--paper:#f4f7fb;--white:#fff;--line:#e2e8f0;--gold:#d7a84b;--shadow:0 12px 34px rgba(16,43,70,.08)}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--paper);color:var(--ink);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.6}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}.shell{max-width:1180px;margin:auto;padding:0 24px}
.topbar{background:var(--navy);color:#fff}.topinner{min-height:76px;display:flex;align-items:center;justify-content:space-between;gap:20px}.brand{display:flex;align-items:center;gap:13px;color:#fff;font-weight:750;letter-spacing:-.03em;font-size:1.12rem}.brand:hover{text-decoration:none}.brandmark{display:grid;place-items:center;width:42px;height:42px;border-radius:13px;background:linear-gradient(135deg,#2c91b5,#536fe0);font-size:22px}.nav{display:flex;gap:7px;flex-wrap:wrap}.nav a{color:#dce8f4;padding:9px 12px;border-radius:9px;font-size:.92rem}.nav a.active,.nav a:hover{background:#ffffff1b;color:#fff;text-decoration:none}
.hero{background:radial-gradient(circle at 85% 25%,#2b7891 0,transparent 30%),linear-gradient(120deg,#102b46,#174d70);color:white;padding:62px 0 54px}.eyebrow{text-transform:uppercase;letter-spacing:.15em;font-size:.75rem;font-weight:750;color:#9dd8e6}.hero h1{font-size:clamp(2rem,4vw,3.35rem);line-height:1.1;letter-spacing:-.045em;max-width:780px;margin:12px 0}.hero p{color:#d9e8f1;max-width:690px;font-size:1.08rem;margin:15px 0 25px}.hero-actions{display:flex;gap:12px;flex-wrap:wrap}.btn{display:inline-flex;align-items:center;justify-content:center;border:0;border-radius:10px;padding:11px 17px;font-weight:700;background:var(--blue);color:white;cursor:pointer}.btn:hover{background:#174d87;text-decoration:none}.btn.light{background:white;color:var(--navy)}.btn.outline{background:transparent;border:1px solid #ffffff80;color:white}
main{padding:34px 0 64px}.section-head{display:flex;justify-content:space-between;align-items:end;gap:18px;margin:0 0 18px}.section-head h2{margin:0;color:var(--navy);font-size:1.55rem;letter-spacing:-.03em}.section-head p{margin:4px 0 0;color:var(--muted)}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin:-28px 0 34px;position:relative}.stat{background:white;border:1px solid var(--line);border-radius:15px;padding:19px 21px;box-shadow:var(--shadow)}.stat strong{display:block;font-size:1.8rem;color:var(--navy);letter-spacing:-.04em}.stat span{color:var(--muted);font-size:.9rem}.panel,.card{background:white;border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow)}.panel{padding:22px}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:17px}.card{padding:20px;transition:transform .18s,box-shadow .18s}.card:hover{transform:translateY(-2px);box-shadow:0 16px 38px rgba(16,43,70,.12)}.card h3{margin:5px 0 7px;color:var(--navy);font-size:1.08rem}.card p{margin:0;color:var(--muted);font-size:.94rem}.cardicon{width:42px;height:42px;border-radius:12px;background:#e9f3fa;display:grid;place-items:center;font-size:21px}.searchbox{display:grid;grid-template-columns:minmax(220px,1fr) 190px 170px auto;gap:10px;margin-bottom:18px}.field{width:100%;padding:12px 13px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;color:var(--ink);font:inherit;min-width:0}.field:focus{outline:3px solid #2463a622;border-color:var(--blue)}.work{padding:18px 20px;border-bottom:1px solid var(--line)}.work:last-child{border-bottom:0}.work h3{font-size:1.02rem;line-height:1.4;margin:0 0 8px}.work h3 a{color:#1d5793}.meta{font-size:.88rem;color:var(--muted)}.tag{display:inline-block;background:#edf4fa;color:#315a7d;border-radius:999px;padding:3px 9px;font-size:.76rem;margin:0 5px 0 0}.empty{padding:34px;text-align:center;color:var(--muted)}.pagination{display:flex;justify-content:space-between;padding:18px 20px;border-top:1px solid var(--line)}.person{display:flex;gap:14px;align-items:flex-start}.avatar{flex:0 0 46px;height:46px;border-radius:14px;background:linear-gradient(135deg,#d8edf4,#e9eaff);display:grid;place-items:center;color:var(--navy);font-weight:800}.person h3{margin:0;color:var(--navy)}.person p{margin:3px 0;color:var(--muted);font-size:.9rem}.prose{max-width:850px}.prose h2{color:var(--navy);margin-top:28px}.prose p,.prose li{color:#435366}.callout{border-left:4px solid var(--cyan);background:#eaf5f7;padding:16px 19px;border-radius:0 12px 12px 0;margin:20px 0}.footer{background:#0d2238;color:#c5d2df;padding:27px 0;font-size:.88rem}.footer a{color:#a9d9e5}.smallnote{font-size:.84rem;color:var(--muted)}
@media(max-width:850px){.topinner{align-items:flex-start;flex-direction:column;padding-top:15px;padding-bottom:13px}.nav{gap:2px}.nav a{padding:7px 9px}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.searchbox{grid-template-columns:1fr 1fr}.searchbox input{grid-column:1/-1}}
@media(max-width:560px){.shell{padding:0 16px}.hero{padding:42px 0}.stats{grid-template-columns:1fr;margin-top:-18px}.grid{grid-template-columns:1fr}.searchbox{grid-template-columns:1fr}.searchbox input{grid-column:auto}.section-head{align-items:flex-start;flex-direction:column}.brand{font-size:1rem}.nav{width:100%}}
"""

PAGINA = r"""<!doctype html>
<html lang="pt-br"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ titulo_pagina }} | Biblioteca de Mulheres na Física</title><style>{{ estilo|safe }}</style></head><body>
<header class="topbar"><div class="shell topinner">
<a class="brand" href="/"><span class="brandmark">⚛</span><span>Biblioteca de Mulheres<br>na Física</span></a>
<nav class="nav" aria-label="Navegação principal">
<a class="{{ 'active' if secao=='inicio' else '' }}" href="/">Início</a>
<a class="{{ 'active' if secao=='catalogo' else '' }}" href="/catalogo">Catálogo</a>
<a class="{{ 'active' if secao=='pesquisadoras' else '' }}" href="/pesquisadoras">Pesquisadoras</a>
<a class="{{ 'active' if secao=='historia' else '' }}" href="/historia">História</a>
<a class="{{ 'active' if secao=='sobre' else '' }}" href="/sobre">Sobre</a>
</nav></div></header>
{% if secao=='inicio' %}
<section class="hero"><div class="shell"><div class="eyebrow">Acervo digital · História da ciência</div><h1>Conhecimento científico também se constrói com memória.</h1><p>Um espaço de consulta e valorização da produção de mulheres na Física, reunindo registros bibliográficos de diferentes contextos científicos.</p><div class="hero-actions"><a class="btn light" href="/catalogo">Explorar o catálogo</a><a class="btn outline" href="/pesquisadoras">Conhecer pesquisadoras</a></div></div></section>
<main class="shell"><div class="stats"><div class="stat"><strong>{{ total }}</strong><span>registros bibliográficos</span></div><div class="stat"><strong>{{ n_autoras }}</strong><span>pesquisadoras com obras no acervo</span></div><div class="stat"><strong>{{ n_paises }}</strong><span>países no recorte atual</span></div></div>
<div class="section-head"><div><h2>Explore a biblioteca</h2><p>Consulte publicações, trajetórias e informações sobre o projeto.</p></div></div>
<div class="grid">
<a class="card" href="/catalogo"><div class="cardicon">⌕</div><h3>Catálogo científico</h3><p>Pesquise por título, autora, país e tipo de publicação.</p></a>
<a class="card" href="/pesquisadoras"><div class="cardicon">♙</div><h3>Pesquisadoras</h3><p>Consulte a relação de cientistas presentes no banco de dados.</p></a>
<a class="card" href="/historia"><div class="cardicon">◷</div><h3>História da Física</h3><p>Contextualização histórica da participação das mulheres na ciência.</p></a>
<a class="card" href="/sobre"><div class="cardicon">ⓘ</div><h3>Sobre o projeto</h3><p>Conheça as fontes, os critérios e os limites desta versão experimental.</p></a>
</div></main>
{% elif secao=='catalogo' %}
<main class="shell"><div class="section-head"><div><div class="eyebrow">Acervo bibliográfico</div><h2>Catálogo científico</h2><p>Pesquise os registros disponíveis na base de dados.</p></div><span class="tag">{{ total }} registros</span></div>
<div class="panel"><form class="searchbox" action="/catalogo" method="get"><input class="field" name="q" placeholder="Buscar por título ou pesquisadora..." value="{{ q }}"><select class="field" name="pais"><option value="">Todos os países</option>{% for p in paises %}<option value="{{p}}" {{'selected' if p==pais else ''}}>{{p}}</option>{% endfor %}</select><select class="field" name="tipo"><option value="">Todos os tipos</option>{% for t in ['artigo','livro','capitulo'] %}<option value="{{t}}" {{'selected' if t==tipo else ''}}>{{t|capitalize}}</option>{% endfor %}</select><button class="btn" type="submit">Pesquisar</button></form>
{% for o in obras %}<article class="work"><h3><a href="{{ o.url or '#' }}" target="_blank" rel="noopener noreferrer">{{ o.titulo }}</a></h3><div><span class="tag">{{ o.tipo or 'publicação' }}</span><span class="tag">{{ o.pais or 'País não informado' }}</span><a href="/pesquisadora/{{o.autora_qid}}">{{ o.nome }}</a> · {{ o.ano or 'Ano não informado' }}</div><div class="meta">{{ o.fonte or 'Fonte editorial não informada' }}{% if o.citacoes %} · {{ o.citacoes }} citações registradas{% endif %}</div></article>{% else %}<div class="empty">Nenhum registro corresponde aos filtros selecionados.</div>{% endfor %}
<div class="pagination"><span class="meta">Página {{ pagina }}</span><span>{% if pagina>1 %}<a href="{{url_pagina(pagina-1)}}">← Anterior</a>{% endif %}{% if tem_mais %}　<a href="{{url_pagina(pagina+1)}}">Próxima →</a>{% endif %}</span></div></div></main>
{% elif secao=='pesquisadoras' %}
<main class="shell"><div class="section-head"><div><div class="eyebrow">Índice de autoras</div><h2>Pesquisadoras</h2><p>Relação de pesquisadoras identificadas no banco e associadas a publicações.</p></div><span class="tag">{{ pessoas|length }} nomes nesta página</span></div><div class="panel"><form class="searchbox" action="/pesquisadoras" method="get"><input class="field" name="q" placeholder="Buscar pesquisadora..." value="{{q}}"><select class="field" name="pais"><option value="">Todos os países</option>{% for p in paises %}<option value="{{p}}" {{'selected' if p==pais else ''}}>{{p}}</option>{% endfor %}</select><button class="btn" type="submit">Pesquisar</button></form>
<div class="grid">{% for p in pessoas %}<a class="card" href="/pesquisadora/{{p.qid}}"><div class="person"><div class="avatar">{{p.nome[:1]|upper}}</div><div><h3>{{p.nome}}</h3><p>{{p.pais or 'País não informado'}} · {{p.n_obras}} publicações</p></div></div></a>{% else %}<div class="empty">Nenhuma pesquisadora encontrada.</div>{% endfor %}</div></div></main>
{% elif secao=='perfil' %}
<main class="shell"><p class="meta"><a href="/pesquisadoras">Pesquisadoras</a> / Perfil</p><section class="panel prose"><div class="person"><div class="avatar">{{ pessoa.nome[:1]|upper }}</div><div><div class="eyebrow">Perfil de pesquisadora</div><h2 style="margin:0">{{pessoa.nome}}</h2><p>{{pessoa.pais or 'País não informado'}}{% if pessoa.nascimento %} · Nascimento: {{pessoa.nascimento}}{% endif %}</p></div></div><div class="callout">Este perfil reúne os metadados encontrados nas fontes consultadas. Informações biográficas adicionais devem ser verificadas em fontes documentais antes de serem publicadas.</div><h2>Publicações associadas</h2>{% for o in obras %}<article class="work"><h3><a href="{{o.url or '#'}}" target="_blank" rel="noopener noreferrer">{{o.titulo}}</a></h3><div class="meta">{{o.tipo or 'Publicação'}} · {{o.ano or 'Ano não informado'}} · {{o.fonte or 'Fonte não informada'}}</div></article>{% else %}<p>Não há publicações cadastradas para este perfil.</p>{% endfor %}</section></main>
{% elif secao=='historia' %}
<main class="shell"><div class="section-head"><div><div class="eyebrow">Memória e contexto</div><h2>Mulheres na história da Física</h2><p>Uma seção de contextualização, distinta do catálogo bibliográfico.</p></div></div><article class="panel prose"><h2>Uma história construída por muitas trajetórias</h2><p>A participação das mulheres na Física atravessa diferentes períodos, instituições e tradições científicas. Suas contribuições aparecem em áreas como astronomia, física teórica, física experimental, física nuclear, óptica e ciência dos materiais.</p><p>O reconhecimento dessas trajetórias exige mais do que reunir nomes: é necessário contextualizar as condições de formação, acesso às instituições, colaboração científica, autoria e circulação do conhecimento.</p><h2>O que esta biblioteca pretende documentar</h2><ul><li>Registros bibliográficos associados a pesquisadoras;</li><li>Vínculos entre autoria, publicação e fontes de informação;</li><li>Um recorte inicial de seis países, sem pretensão de representar toda a produção mundial;</li><li>Uma base que possa ser ampliada e corrigida com critérios transparentes.</li></ul><div class="callout"><strong>Nota editorial:</strong> esta seção é introdutória. Datas, episódios biográficos e afirmações históricas específicas deverão ser acompanhados de referências bibliográficas verificáveis em futuras versões.</div></article></main>
{% elif secao=='sobre' %}
<main class="shell"><div class="section-head"><div><div class="eyebrow">Transparência metodológica</div><h2>Sobre o projeto</h2><p>Objetivos, fontes e limites da versão experimental.</p></div></div><article class="panel prose"><h2>Objetivo</h2><p>A Biblioteca de Mulheres na Física é uma plataforma experimental para identificar pesquisadoras e organizar referências de suas publicações, contribuindo para a consulta e a visibilidade da produção científica feminina na Física.</p><h2>Fontes de dados</h2><ul><li><strong>Wikidata:</strong> identificação inicial de pessoas e alguns identificadores associados;</li><li><strong>OpenAlex:</strong> recuperação de metadados de trabalhos acadêmicos;</li><li><strong>Open Library:</strong> busca complementar de registros de livros.</li></ul><h2>Recorte atual</h2><p>A coleta foi configurada inicialmente para Rússia/URSS, Alemanha, Estados Unidos, Japão, Índia e Brasil. A presença de uma pesquisadora ou publicação depende da cobertura e dos metadados disponíveis nas fontes consultadas.</p><h2>Limitações</h2><ul><li>Os registros podem conter duplicações, lacunas ou associações incorretas;</li><li>O número de citações é um metadado variável, não uma medida direta de qualidade;</li><li>A classificação por país depende dos critérios e campos disponíveis na fonte;</li><li>A ausência de um nome não significa ausência de contribuição científica.</li></ul><div class="callout">Esta plataforma é uma prova de conceito e não constitui um catálogo exaustivo ou uma base bibliográfica definitivamente validada.</div></article></main>
{% endif %}
<footer class="footer"><div class="shell">Biblioteca de Mulheres na Física · Projeto experimental de organização e divulgação bibliográfica.<br><span class="smallnote" style="color:#aebdcb">Metadados provenientes de fontes externas; consulte os registros originais para confirmação.</span></div></footer>
</body></html>"""


def consultar(q="", pais="", tipo="", pagina=1):
    where, args = ["1=1"], []
    if q:
        where.append("(o.titulo LIKE ? OR a.nome LIKE ?)")
        args += [f"%{q}%"] * 2
    if pais:
        where.append("a.pais=?")
        args.append(pais)
    if tipo:
        where.append("o.tipo=?")
        args.append(tipo)
    sql = f"""SELECT o.*, a.nome, a.pais FROM obras o
              JOIN autoras a ON a.qid=o.autora_qid
              WHERE {' AND '.join(where)}
              ORDER BY o.citacoes DESC, o.ano DESC
              LIMIT ? OFFSET ?"""
    with conectar() as con:
        return con.execute(sql, args + [POR_PAGINA + 1, (pagina - 1) * POR_PAGINA]).fetchall()


def estatisticas():
    with conectar() as con:
        total = con.execute("SELECT COUNT(*) FROM obras").fetchone()[0]
        n_aut = con.execute("SELECT COUNT(DISTINCT autora_qid) FROM obras").fetchone()[0]
        n_paises = con.execute("SELECT COUNT(DISTINCT pais) FROM autoras WHERE pais IS NOT NULL").fetchone()[0]
    return total, n_aut, n_paises


def render_secao(secao, titulo_pagina, **dados):
    return render_template_string(PAGINA, estilo=ESTILO, secao=secao,
                                  titulo_pagina=titulo_pagina, **dados)


@app.route("/")
def home():
    total, n_aut, n_paises = estatisticas()
    return render_secao("inicio", "Início", total=total, n_autoras=n_aut, n_paises=n_paises)


@app.route("/catalogo")
def catalogo():
    q = request.args.get("q", "").strip()
    pais = request.args.get("pais", "")
    tipo = request.args.get("tipo", "")
    pagina = max(1, request.args.get("pagina", 1, type=int))
    linhas = consultar(q, pais, tipo, pagina)
    total, _, _ = estatisticas()
    def url_pagina(n):
        from urllib.parse import urlencode
        return "/catalogo?" + urlencode({"q": q, "pais": pais, "tipo": tipo, "pagina": n})
    return render_secao("catalogo", "Catálogo", obras=linhas[:POR_PAGINA],
        tem_mais=len(linhas)>POR_PAGINA, q=q, pais=pais, tipo=tipo, pagina=pagina,
        paises=list(PAISES), total=total, url_pagina=url_pagina)


@app.route("/pesquisadoras")
def pesquisadoras():
    q = request.args.get("q", "").strip()
    pais = request.args.get("pais", "")
    where, args = ["1=1"], []
    if q:
        where.append("a.nome LIKE ?"); args.append(f"%{q}%")
    if pais:
        where.append("a.pais=?"); args.append(pais)
    sql = f"""SELECT a.qid,a.nome,a.pais,COUNT(o.id) AS n_obras
              FROM autoras a LEFT JOIN obras o ON o.autora_qid=a.qid
              WHERE {' AND '.join(where)} GROUP BY a.qid
              ORDER BY a.nome COLLATE NOCASE LIMIT 300"""
    with conectar() as con:
        pessoas = con.execute(sql, args).fetchall()
    return render_secao("pesquisadoras", "Pesquisadoras", pessoas=pessoas, q=q, pais=pais, paises=list(PAISES))


@app.route("/pesquisadora/<qid>")
def perfil_pesquisadora(qid):
    with conectar() as con:
        pessoa = con.execute("SELECT * FROM autoras WHERE qid=?", (qid,)).fetchone()
        if pessoa is None:
            return "Pesquisadora não encontrada.", 404
        obras = con.execute("SELECT * FROM obras WHERE autora_qid=? ORDER BY citacoes DESC, ano DESC", (qid,)).fetchall()
    return render_secao("perfil", pessoa["nome"], pessoa=pessoa, obras=obras)


@app.route("/historia")
def historia():
    return render_secao("historia", "História da Física")


@app.route("/sobre")
def sobre():
    return render_secao("sobre", "Sobre o projeto")


@app.route("/api/obras")
def api_obras():
    linhas = consultar(request.args.get("q", ""), request.args.get("pais", ""),
                       request.args.get("tipo", ""), request.args.get("pagina", 1, type=int))
    return jsonify([dict(r) for r in linhas[:POR_PAGINA]])


# Garante que as tabelas existam tanto no uso local quanto na hospedagem WSGI.
criar_banco()

# --------------------------------------------------------------------------
# Execução
# --------------------------------------------------------------------------
if __name__ == "__main__":
    criar_banco()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "servir"

    if cmd == "coletar":
        alvo = sys.argv[2] if len(sys.argv) > 2 else None
        if alvo and alvo not in PAISES:
            sys.exit(f"País inválido. Opções: {', '.join(PAISES)}")
        for p in ([alvo] if alvo else PAISES):
            coletar_autoras(p)
        coletar_obras(alvo)
        print("\\nPronto! Agora rode:  py biblioteca_fisicas.py servir")
    elif cmd == "servir":
        app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
    else:
        print(__doc__)
