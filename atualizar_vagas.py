#!/usr/bin/env python3
"""
Agente 24/7 de Busca, Validação e Scoring de Vagas — Kelly Cristina Santos e Santos
Fontes:
  1. Gupy Portal API oficial (palavras-chave + indústrias farmacêuticas atuantes no Brasil)
  2. LinkedIn Jobs Public Guest API (São Paulo, Osasco e Remoto)
  3. Glassdoor Brasil (feeds/busca pública com tratamento resiliente a bloqueios)
Recursos:
  - Fuso horário de Brasília (America/Sao_Paulo / UTC-3)
  - Validação HTTP de links (evita URLs quebradas ou vagas encerradas)
  - Scoring ATS de 0 a 100 (corte >= 65) + Top 3 habilidades estratégicas da Gupy
  - Cartas de apresentação humanizadas (sem travessões) alinhadas ao currículo atualizado
  - Alertas Push 24/7 via ntfy.sh (novas vagas >= 75 e vagas ativas vencendo em <= 48h)
"""

import json
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

# --- Configurações gerais ---
FUSO_BR = timezone(timedelta(hours=-3))
VAGAS_FILE = "vagas.json"
CUTOFF_SCORE = 65
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}

PROTECTED_STATUSES = {
    "CANDIDATADA", "EM PROCESSO", "ENTREVISTA", "TESTE / CASE",
    "PROPOSTA", "APROVADA POR MIM", "CANDIDATURA EM PREPARAÇÃO",
    "PENDENTE", "DESCARTADA", "ENCERRADA"
}

PROGRESS_STATUSES = {
    "CANDIDATADA", "EM PROCESSO", "ENTREVISTA", "TESTE / CASE", "PROPOSTA"
}

# Indústrias farmacêuticas atuantes no Brasil + ecossistema de saúde prioritário
PHARMA_COMPANIES = [
    "bayer", "eurofarma", "hypera", "ache", "aché", "ems", "cimed", "sanofi",
    "novartis", "roche", "pfizer", "astrazeneca", "takeda", "abbott",
    "novo nordisk", "libbs", "biolab", "cristalia", "cristália", "uniao quimica",
    "união química", "apsen", "mantecorp", "rd saude", "rd saúde", "raiadrogasil",
    "farmarcas", "pague menos", "dpsp", "boehringer", "gsk", "merck", "msd",
    "johnson", "janssen", "eli lilly", "amgen", "servier", "alcon", "teva",
    "sandoz", "chiesi", "gilead", "baxter", "fresenius", "prati-donaduzzi"
]

PRIORITY_OTHER_SECTORS = [
    "itau", "itaú", "nubank", "pagbank", "suhai", "creditas", "bradesco",
    "santander", "btg", "xp ", "mercado livre", "shopee", "amazon", "magalu",
    "vivo", "totvs", "c&a", "porto seguro", "tokio marine", "cadastra", "picpay",
    "inter", "c6 bank", "stone", "ifood", "olx", "natura", "boticario", "boticário"
]

SEARCH_TERMS_GUPY = [
    "Analista de CRM Junior",
    "Analista de CRM Pleno",
    "Analista de CRM",
    "Analista de Marketing Junior",
    "Analista de Marketing Pleno",
    "Analista de Marketing Estrategico",
    "Analista de Marketing de Produto",
    "Excelencia Comercial",
    "Analista Omnichannel",
    "Assistente de Marketing",
    "Comunicacao Interna",
]

SEARCH_TERMS_LINKEDIN = [
    "Analista de CRM Junior",
    "Analista de CRM Pleno",
    "Analista de Marketing Junior",
    "Analista de Marketing Pleno",
    "Excelencia Comercial",
    "Analista CRM Farmaceutica",
]

PHARMA_GUPY_QUERIES = [
    "Eurofarma marketing", "Eurofarma CRM",
    "Hypera marketing", "Hypera CRM",
    "Aché marketing", "Aché CRM",
    "EMS marketing", "EMS comercial",
    "Cimed marketing", "Sanofi marketing", "Sanofi CRM",
    "RD Saúde CRM", "RD Saúde marketing",
    "Libbs marketing", "Biolab marketing", "Apsen marketing",
    "Novartis marketing", "Abbott marketing", "Takeda marketing",
]

SKILL_CLUSTER = {
    "CRM (Customer Relationship Management)": "crm",
    "Jornada do Cliente": "crm",
    "Automação de Marketing": "automacao",
    "Omnichannel": "canais",
    "Marketing Digital": "canais",
    "Marketing Estratégico": "estrategia",
    "Inteligência de Mercado": "estrategia",
    "Trade Marketing": "trade",
    "Gestão de Produto": "produto",
    "Análise de Performance": "dados",
    "Análise de Dados": "dados",
    "Testes A/B": "otimizacao",
    "Comunicação Corporativa": "comunicacao",
    "Gestão de Projetos": "projetos",
    "E-Commerce": "commerce",
    "Marketplace": "commerce",
    "Produtos Financeiros": "financeiro",
    "Inteligência Artificial": "ia",
}


def now_br() -> datetime:
    return datetime.now(FUSO_BR)


def format_br_date(dt: Optional[datetime]) -> str:
    return dt.strftime("%d/%m/%Y") if dt else "Não informado"


def parse_iso_to_br(iso_str: Optional[str]) -> str:
    if not iso_str:
        return "Não informado"
    s = str(iso_str).strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    m_br = re.match(r"^(\d{2})/(\d{2})/(\d{4})", s)
    if m_br:
        return f"{m_br.group(1)}/{m_br.group(2)}/{m_br.group(3)}"
    return "Não informado"


def parse_br_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", str(date_str).strip())
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), 23, 59, 59, tzinfo=FUSO_BR)
    except ValueError:
        return None


def validate_url(url: str) -> Tuple[bool, str]:
    """Valida se o link da vaga responde 200 e não está quebrado ou encerrado."""
    if not url or not re.match(r"^https?://", url):
        return False, url
    try:
        resp = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if resp.status_code in (404, 410):
            return False, url
        if resp.status_code >= 500:
            return False, url
        body_low = (resp.text or "")[:12000].lower()
        dead_markers = [
            "esta vaga foi encerrada",
            "vaga encerrada",
            "vaga não encontrada",
            "page not found",
            "job is no longer available",
        ]
        if any(m in body_low for m in dead_markers):
            return False, resp.url
        return True, resp.url
    except requests.RequestException:
        # Se houver timeout pontual em site com anti-bot (ex: LinkedIn), mantém apenas se URL for limpa
        if "linkedin.com/jobs/view/" in url or "gupy.io/job" in url or "glassdoor.com" in url:
            return True, url
        return False, url


def compute_top3_gupy_skills(title: str, company: str, desc: str) -> List[str]:
    text = f"{title} {company} {desc}".lower()
    rules = [
        ("CRM (Customer Relationship Management)", 14, ["crm", "veeva", "salesforce", "relacionamento", "retenção", "base"]),
        ("Marketing Estratégico", 13, ["estratégic", "estrategic", "estratégia", "estrategia", "posicionamento", "branding", "marca"]),
        ("Análise de Performance", 13, ["kpi", "performance", "indicadores", "métricas", "desempenho", "roi"]),
        ("Omnichannel", 13, ["omnichannel", "multicanal", "whatsapp", "push", "jornada"]),
        ("Trade Marketing", 12, ["trade", "categoria", "sell-out", "pdv", "varejo"]),
        ("Gestão de Produto", 12, ["produto", "produtos", "portfólio", "portfolio", "lançamento"]),
        ("Análise de Dados", 12, ["dados", "sql", "relatórios", "consolidação", "iqvia", "power bi"]),
        ("Jornada do Cliente", 11, ["jornada", "experiência do cliente", "cx", "fidelidade"]),
        ("Automação de Marketing", 11, ["automação", "régua", "réguas", "hubspot", "rd station", "sfmc"]),
        ("Marketing Digital", 11, ["marketing digital", "campanhas digitais", "leads", "mídia"]),
        ("E-Commerce", 10, ["e-commerce", "ecommerce", "loja online", "varejo digital", "vtex"]),
        ("Marketplace", 10, ["marketplace", "seller", "3p", "retail media"]),
        ("Inteligência Artificial", 10, ["inteligência artificial", "ia generativa", "ia ", "prompt"]),
        ("Produtos Financeiros", 9, ["banco", "financeir", "fintech", "crediário", "seguradora"]),
        ("Testes A/B", 9, ["teste a/b", "testes a/b"]),
        ("Comunicação Corporativa", 9, ["comunicação", "comunicados", "endomarketing", "intranet"]),
        ("Gestão de Projetos", 9, ["projetos", "cronograma", "fornecedores", "eventos"]),
    ]
    scored = []
    for skill, base, kws in rules:
        pts = base + sum(6 for k in kws if k in text)
        scored.append((pts, skill))
    scored.sort(reverse=True)

    picked: List[str] = []
    used_clusters = set()
    for _, sk in scored:
        cl = SKILL_CLUSTER.get(sk, sk)
        if cl not in used_clusters:
            picked.append(sk)
            used_clusters.add(cl)
        if len(picked) == 3:
            break
    return picked[:3]


def detect_job_track(cargo: str, empresa: str, desc: str) -> str:
    txt = f"{cargo} {empresa} {desc}".lower()
    is_pharma = any(k in txt for k in [
        "bayer", "eurofarma", "hypera", "aché", "ache", "ems", "cimed", "sanofi",
        "novartis", "roche", "pfizer", "takeda", "abbott", "libbs", "biolab",
        "rd saúde", "rd saude", "raiadrogasil", "farmarcas", "farmac", "saúde",
        "saude", "santa joana", "medsênior", "medsenior", "consumer health", "dermocosm"
    ])
    is_fin = any(k in txt for k in [
        "itaú", "itau", "nubank", "pagbank", "suhai", "creditas", "tokio marine",
        "seguradora", "banco", "fintech", "crediário", "vivo pay", "financeir"
    ])
    if any(k in txt for k in ["excelência comercial", "excelencia comercial", "força de vendas"]):
        return "excelencia_comercial"
    if any(k in txt for k in ["trade", "categoria", "pdv", "sell-out", "assai", "assaí"]):
        return "trade_marketing"
    if any(k in txt for k in ["e-commerce", "ecommerce", "marketplace", "seller", "retail media", "vtex"]):
        return "ecommerce_marketplace"
    if any(k in txt for k in ["comunicação interna", "comunicacao interna", "endomarketing", "comunicação corporativa", "comunicacao corporativa", "conteúdo e ia", "social media", "comunicação e marca"]):
        return "comunicacao_ia"
    if any(k in txt for k in ["crm", "relacionamento", "retenção", "retencao", "cupons", "jornada", "experiência do cliente", "cx"]):
        if is_pharma:
            return "crm_pharma"
        if is_fin:
            return "crm_financeiro"
        return "crm_geral"
    if any(k in txt for k in ["produto", "produtos", "portfólio", "portfolio", "consumer health", "influência", "afiliados"]):
        return "marketing_produto"
    return "marketing_estrategico"


def extract_req_bridge(cargo: str, desc: str) -> str:
    txt = f"{cargo} {desc}".lower()
    bridges = []
    if any(k in txt for k in ["lgpd", "higiene", "higieniza", "compliance"]):
        bridges.append("governança de dados e compliance")
    if "teste a/b" in txt or "testes a/b" in txt:
        bridges.append("testes A/B e otimização de disparos")
    if any(k in txt for k in ["whatsapp", "e-mail", "omnichannel", "multicanal"]):
        bridges.append("réguas multicanal (e-mail e WhatsApp)")
    if any(k in txt for k in ["excel", "procv", "relatório", "kpi", "indicador", "roi"]):
        bridges.append("leitura de KPIs e consolidação em Excel")
    if any(k in txt for k in ["ia ", "inteligência artificial", "ia generativa"]):
        bridges.append("uso prático de IA generativa para produtividade")
    if any(k in txt for k in ["evento", "fornecedor", "cronograma", "budget", "verba"]):
        bridges.append("gestão de cronogramas, fornecedores e entregas")
    if any(k in txt for k in ["intranet", "newsletter", "treinamento"]):
        bridges.append("comunicação interna, intranet e capacitação")
    return ", ".join(bridges[:2]) if bridges else "organização de processos, leitura de indicadores e execução consistente"


def build_human_letter(empresa: str, cargo: str, foco: str = "") -> str:
    """Redige carta estratégica e humanizada em 1a pessoa (<= 1500 chars, sem travessões), adaptada à trilha e aos requisitos da vaga."""
    track = detect_job_track(cargo, empresa, foco)
    bridge = extract_req_bridge(cargo, foco)
    txt_all = f"{cargo} {foco}".lower()
    tech_growth = (
        " Em paralelo, estou me aprofundando em Salesforce Marketing Cloud, Power BI e Python para ganhar ainda mais autonomia técnica na leitura de bases."
        if any(k in txt_all for k in ["salesforce marketing cloud", "sfmc", "sql", "power bi"])
        else ""
    )

    if track == "crm_pharma":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e acompanho de perto o trabalho de vocês no setor de saúde. "
            f"Quando li a vaga de {cargo}, me identifiquei na hora com o foco em {bridge}.\n\n"
            f"Hoje atuo na Bayer (Divisão Farmacêutica, Commercial Excellence LatAm / CRM Strategy), onde comecei como estagiária em 2024 e fui efetivada como terceira em 2026. "
            f"No meu dia a dia, opero rotinas no Veeva Vault CRM, apoio campanhas omnichannel por e-mail e WhatsApp com segmentação de bases, atualizo painéis de indicadores comerciais e acompanho o ciclo de amostras grátis sob regras rígidas de compliance. "
            f"Também estruturei materiais de treinamento com IA generativa e o Diário de Bordo CRM para dar mais rastreabilidade às demandas da área. "
            f"Antes da Bayer, trabalhei com Salesforce na Viasat e geri meu próprio negócio de varejo e e-commerce por mais de três anos.{tech_growth}\n\n"
            f"Recém-formada em Publicidade e Propaganda (UNINTER, dez/2026), com técnico em Administração (ETEC), certificação em Design Thinking e cursos de dados pela PUCRS, quero levar essa vivência real de indústria farmacêutica e CRM para somar nos resultados da {empresa}. Vamos conversar?"
        )
    elif track == "excelencia_comercial":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e a vaga de {cargo} chamou minha atenção porque conversa diretamente com a rotina que vivo hoje em Excelência Comercial, especialmente em {bridge}.\n\n"
            f"Na Bayer (Divisão Farmacêutica, Commercial Excellence LatAm), onde atuo desde 2024, sou o elo operacional entre CRM, compliance e força de vendas. "
            f"Faço o acompanhamento diário do fluxo de amostras grátis e inventários periódicos no Veeva Vault CRM, atualizo painéis de performance comercial em Excel, crio treinamentos e comunicados com apoio de IA generativa e estruturei o Diário de Bordo CRM para organizar o controle das demandas. "
            f"Também participei da internalização do Communication Day na América Latina, reduzindo custos com fornecedores. "
            f"Minha base técnica em Administração (ETEC) e mais de três anos empreendendo no varejo me deram muita clareza sobre metas e rotina de campo.{tech_growth}\n\n"
            f"Concluí Publicidade e Propaganda em dezembro de 2026 (UNINTER) e sigo me especializando em dados e marketing inteligente pela PUCRS. "
            f"Fico à disposição para mostrar como posso contribuir com organização, visão analítica e execução segura na {empresa}."
        )
    elif track == "crm_financeiro":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e me identifiquei bastante com a vaga de {cargo}. "
            f"Trabalhar com {bridge} em um ambiente orientado à confiança e à experiência do cliente tem tudo a ver com a minha trajetória.\n\n"
            f"Atualmente atuo em CRM Strategy e Excelência Comercial na Bayer (LatAm), apoiando campanhas omnichannel por e-mail e WhatsApp, segmentação de bases, atualização de painéis de KPIs e documentação de processos em intranet. "
            f"O que torna minha aderência ainda mais forte para o setor financeiro é a soma dessa rotina com minha vivência anterior: atuei quase dois anos na CredSystem (análise de cobrança e relacionamento financeiro), trabalhei com Salesforce e suporte ao cliente na Viasat e conduzi por mais de três anos minha própria operação comercial e de e-commerce.{tech_growth}\n\n"
            f"Sou graduada em Publicidade e Propaganda (UNINTER, dez/2026), técnica em Administração (ETEC), certificada em Design Thinking e com formação recente em dados pela PUCRS. "
            f"Quero somar organização, cuidado com governança e foco em retenção ao time da {empresa}. Será um prazer conversar!"
        )
    elif track == "crm_geral":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e vi na vaga de {cargo} exatamente o tipo de desafio em que entrego mais valor: {bridge}.\n\n"
            f"Na Bayer, onde integro o time de CRM Strategy e Excelência Comercial para a América Latina desde 2024, apoio a execução de campanhas digitais por e-mail e WhatsApp, segmentação de bases, atualização de relatórios de performance e melhoria contínua de processos no Veeva Vault CRM. "
            f"Também uso IA generativa no dia a dia para acelerar materiais e análises e criei o Diário de Bordo CRM para centralizar o acompanhamento de demandas. "
            f"Antes disso, trabalhei diretamente com Salesforce na Viasat e toquei por mais de três anos minha própria loja física e e-commerce, vivenciando na prática como cada ponto de contato impacta retenção e conversão.{tech_growth}\n\n"
            f"Concluí Publicidade e Propaganda pela UNINTER em dezembro de 2026, tenho técnico em Administração (ETEC), certificação em Design Thinking e cursos de dados pela PUCRS. "
            f"Fico à disposição para conversarmos sobre como posso fortalecer a operação de CRM da {empresa}."
        )
    elif track == "trade_marketing":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e a oportunidade de {cargo} me chamou muita atenção pelo equilíbrio entre leitura analítica e execução comercial, principalmente em {bridge}.\n\n"
            f"Hoje atuo na Bayer (Commercial Excellence LatAm / CRM Strategy), trabalhando em interface direta com times comerciais e força de vendas: atualizo painéis de indicadores em Excel, acompanho campanhas multicanal, coordeno cronogramas e ajudo a transformar dados operacionais em planos de ação mais claros. "
            f"Antes da Bayer, passei mais de três anos à frente do meu próprio negócio de varejo e e-commerce, cuidando de giro de portfólio, calendário promocional, negociação com fornecedores e experiência do cliente na ponta.{tech_growth}\n\n"
            f"Sou recém-formada em Publicidade e Propaganda (UNINTER, dez/2026), técnica em Administração pela ETEC, certificada em Design Thinking e com cursos recentes de Marketing Inteligente pela PUCRS. "
            f"Quero levar essa combinação de visão de varejo, organização e leitura de dados para impulsionar os resultados da {empresa}."
        )
    elif track == "ecommerce_marketplace":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e me identifiquei muito com a vaga de {cargo}, especialmente pela rotina ligada a {bridge}.\n\n"
            f"Minha trajetória junta dois mundos que se complementam bem para o varejo digital. Por mais de três anos, geri minha própria operação de loja física e e-commerce, cuidando de cadastro de produtos, campanhas promocionais, estoque, atendimento e conversão. "
            f"Nos últimos dois anos, levei essa visão comercial para o ambiente de multinacional na Bayer (Commercial Excellence LatAm / CRM Strategy), onde apoio campanhas omnichannel por e-mail e WhatsApp, atualizo painéis de indicadores em Excel e mantenho fluxos organizados entre áreas comerciais, produto e fornecedores.{tech_growth}\n\n"
            f"Concluí Publicidade e Propaganda em dezembro de 2026 (UNINTER), tenho técnico em Administração (ETEC), certificação em Design Thinking e cursos de dados e marketing pela PUCRS. "
            f"Fico à disposição para conversarmos sobre como posso somar agilidade e atenção aos detalhes na operação digital da {empresa}."
        )
    elif track == "comunicacao_ia":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e a vaga de {cargo} tem tudo a ver com o que mais gosto de construir: comunicação clara, próxima das pessoas e conectada a {bridge}.\n\n"
            f"Na Bayer (Commercial Excellence LatAm), além da minha rotina em CRM, produzo comunicados, materiais de capacitação e vídeos de treinamento usando ferramentas de IA generativa (como Synthesia, Canva e assistentes de IA) para dar escala e consistência às entregas. "
            f"Também criei o Diário de Bordo CRM, apoio a estruturação da nossa intranet em SharePoint e co-organizei o Communication Day para a América Latina, ajudando a internalizar o evento com ganho de eficiência. "
            f"Somado a isso, tenho experiência prática em relacionamento com clientes e gestão comercial.{tech_growth}\n\n"
            f"Sou recém-formada em Publicidade e Propaganda (UNINTER, dez/2026), técnica em Administração (ETEC) e certificada em Design Thinking. "
            f"Vai ser um prazer conversar sobre como posso levar criatividade, organização e uso inteligente de IA para a comunicação da {empresa}."
        )
    elif track == "marketing_produto":
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e me identifiquei muito com a oportunidade de {cargo}, especialmente pela combinação entre visão de portfólio e {bridge}.\n\n"
            f"Atualmente na Bayer (Divisão Farmacêutica, Commercial Excellence LatAm / CRM Strategy), atuo em interface constante com áreas comerciais, produto e fornecedores, atualizando painéis de indicadores em Excel, apoiando campanhas omnichannel e garantindo rigor no cumprimento de prazos e compliance. "
            f"Essa vivência corporativa se soma aos mais de três anos em que geri meu próprio negócio de varejo e e-commerce, acompanhando lançamentos, portfólio, estoque e comportamento do consumidor de perto.{tech_growth}\n\n"
            f"Concluí o bacharelado em Publicidade e Propaganda pela UNINTER em dezembro de 2026, tenho formação técnica em Administração (ETEC), certificação em Design Thinking e cursos de Marketing Inteligente e dados pela PUCRS. "
            f"Quero somar organização, leitura analítica e olhar voltado ao consumidor ao time da {empresa}. Vamos conversar?"
        )
    else:
        texto = (
            f"Olá, time da {empresa}! Sou Kelly Cristina e vi na vaga de {cargo} uma ótima oportunidade para aplicar minha experiência em {bridge}.\n\n"
            f"Na Bayer (Commercial Excellence LatAm / CRM Strategy), onde comecei como estagiária em 2024 e sigo hoje como Assistente Administrativo Júnior, apoio campanhas omnichannel por e-mail e WhatsApp, atualizo painéis de indicadores comerciais em Excel, organizo processos em CRM (Veeva Vault) e crio materiais de treinamento com apoio de IA generativa. "
            f"Antes disso, trabalhei com Salesforce na Viasat, atuei na CredSystem e conduzi por mais de três anos minha própria operação de varejo e e-commerce, o que me trouxe visão prática de negócio e foco em resultado.{tech_growth}\n\n"
            f"Recém-formada em Publicidade e Propaganda (UNINTER, dez/2026), técnica em Administração (ETEC), certificada em Design Thinking e com cursos recentes de dados e marketing pela PUCRS, fico à disposição para conversar sobre como posso contribuir com o time da {empresa}."
        )

    texto = texto.replace("—", ",")
    if len(texto) > 1480:
        texto = texto[:1477].rstrip() + "..."
    return texto


AGGREGATOR_DOMAINS_AS_COMPANY = {
    "glassdoor", "glassdoor.com.br", "glassdoor brasil", "indeed", "indeed.com.br",
    "linkedin", "linkedin.com", "vagas.com", "vagas.com.br", "infojobs", "catho",
    "gupy", "gupy.io", "verificar na página", "google"
}


def is_aggregator_or_list_entry(title: str, company: str, url: str) -> bool:
    """Identifica páginas de lista/busca (ex: '10 vagas de...', '73 vaga(s) de...') que não são vagas individuais."""
    t_low = (title or "").strip().lower()
    c_low = (company or "").strip().lower()
    u_low = (url or "").strip().lower()

    # Títulos de lista/agregador ("10 vagas de...", "73 vaga(s) de...", "vagas de analista...")
    if re.match(r"^\d+\s+vaga(?:s|\(s\))?\s+de\b", t_low):
        return True
    if re.match(r"^vagas\s+de\b", t_low) or "vaga(s) de " in t_low:
        return True

    # Empresa preenchida como nome do portal agregador
    if c_low in AGGREGATOR_DOMAINS_AS_COMPANY:
        return True

    # URLs de busca/lista do Glassdoor (em vez de vaga individual /job-listing/)
    if "glassdoor.com" in u_low and "/job-listing/" not in u_low and "joblistingid=" not in u_low:
        return True

    return False


def score_vacancy(title: str, company: str, desc: str, location: str, workplace: str) -> Tuple[int, str, str, str, str]:
    """
    Aplica os 7 critérios do perfil Kelly Cristina (0-100, corte >= 65).
    Retorna: (nota, classificacao, motivo_compatibilidade, principais_gaps, motivo_descarte)
    """
    t_low = title.lower()
    c_low = company.lower()
    d_low = desc.lower()
    l_low = f"{location} {workplace}".lower()
    full = f"{t_low} {c_low} {d_low}"

    # Filtros eliminatórios imediatos
    if any(x in t_low for x in ["pcd", "exclusiva pcd", "pessoa com deficiência", "pessoas com deficiência"]):
        return 55, "Descartar", "Vaga afirmativa exclusiva.", "Vaga exclusiva para PcD.", "Vaga exclusiva para Pessoa com Deficiência (PcD)."

    if any(x in t_low for x in ["gerente", "coordenador", "head ", "diretor", "sênior", "senior", " sr", "especialista", "estágio", "estagio", "estagiário", "aprendiz"]) or re.search(r"\biii\b", t_low):
        return 54, "Descartar", "Área correlata, mas senioridade incompatível.", "Senioridade fora do nível Assistente/Analista Júnior ou Pleno.", "Senioridade acima do perfil-base (Sênior/Liderança ou Estágio)."

    if any(x in t_low for x in ["sdr", "bdr", "vendedor", "representante comercial", "promotor", "repositor", "merchandising", "suporte de ti", "desenvolvedor", "engenheiro"]):
        return 56, "Descartar", "Escopo fora do núcleo de Marketing/CRM.", "Atuação fora do perfil-base (vendas de campo, prospecção ou TI).", "Escopo voltado a vendas de campo, prospecção outbound ou TI técnica, distante de Marketing, CRM e Estratégia Comercial."

    # Marketing esportivo só entra se tiver função de marketing estratégico, CRM ou produto
    if any(x in t_low for x in ["marketing esportivo", "esportivo"]):
        esportivo_core = [
            "crm", "marketing estratégico", "marketing estrategico", "estratégico", "estrategico",
            "estratégia", "estrategia", "produto", "produtos", "portfólio", "portfolio",
            "omnichannel", "relacionamento", "retenção", "retencao"
        ]
        if not any(k in full for k in esportivo_core):
            return 58, "Descartar", "Marketing esportivo sem foco em estratégia, CRM ou produto.", "Não menciona funções de Marketing Estratégico, CRM ou Produto.", "Vaga de marketing esportivo sem atuação em Marketing Estratégico, CRM ou Marketing de Produto."

    if "eventos" in t_low and not any(k in t_low for k in ["crm", "omnichannel", "excelência comercial", "excelencia comercial", "comunicação interna", "endomarketing"]):
        return 58, "Descartar", "Foco predominante em eventos.", "Escopo centrado em produção de eventos, distante do foco em CRM/Estratégia.", "Escopo centrado em eventos, distante do núcleo em CRM, Marketing Analítico e Estratégia Comercial."

    is_remote = any(w in l_low for w in ["remoto", "remote", "home office", "teletrabalho"])
    is_sp_region = any(w in l_low for w in ["são paulo", "sao paulo", "osasco", "barueri", "alphaville", "guarulhos", "sp", "cotia", "santo andré", "são bernardo", "são caetano"])
    if not is_remote and not is_sp_region and location and location != "Não informado":
        return 55, "Descartar", "Escopo potencialmente aderente, mas fora da região.", f"Localizada em {location}.", f"Vaga presencial/híbrida fora da região de Osasco/São Paulo ({location})."

    score = 48
    reasons = []
    gaps = []

    # 1. Alinhamento com área-alvo
    if any(k in t_low for k in ["crm", "omnichannel", "excelência comercial", "excelencia comercial"]):
        score += 22
        reasons.append("alinhamento direto com CRM, Omnichannel ou Excelência Comercial")
    elif any(k in t_low for k in ["marketing estratégico", "marketing estrategico", "marketing de produto", "produto", "produtos"]):
        score += 20
        reasons.append("alinhamento direto com Marketing Estratégico ou de Produto")
    elif any(k in t_low for k in ["marketing", "comunicação", "comunicacao", "branding", "trade marketing", "e-commerce", "ecommerce"]):
        score += 17
        reasons.append("aderência direta em Marketing, Comunicação ou E-commerce")
    else:
        return 52, "Descartar", "Cargo fora das áreas-alvo.", "Fora de Marketing/CRM/Comunicação.", "Cargo fora do núcleo de Marketing, CRM, Estratégia Comercial e Comunicação."

    # 2. Senioridade Júnior / Assistente / Pleno (aceita Pleno/II quando há conexão com o currículo)
    is_pleno = bool(re.search(r"\b(pleno|pl|ii)\b", t_low))
    if any(k in t_low for k in ["júnior", "junior", " jr", "jr.", " i ", " i)", "assistente"]) and not is_pleno:
        score += 10
        reasons.append("nível Júnior/Assistente compatível")
    elif is_pleno:
        resume_anchors = [
            "crm", "veeva", "salesforce", "omnichannel", "whatsapp", "e-mail", "email",
            "excelência comercial", "excelencia comercial", "kpi", "indicadores",
            "segmentação", "segmentacao", "régua", "regua", "intranet", "endomarketing",
            "comunicação interna", "comunicacao interna", "e-commerce", "ecommerce",
            "marketing estratégico", "marketing estrategico", "produto", "trade marketing",
            "inteligência artificial", "ia generativa", "power bi", "excel"
        ]
        anchor_hits = [k for k in resume_anchors if k in full]
        if len(anchor_hits) >= 1:
            score += 6
            reasons.append("nível Pleno com conexão direta à experiência do currículo")
            gaps.append("Posição de nível Pleno (validar profundidade técnica exigida)")
        else:
            return 58, "Descartar", "Vaga Pleno sem conexão direta com o currículo.", "Não apresenta aderência clara às competências do currículo.", "Posição Pleno sem conexão direta com as entregas e ferramentas do currículo."

    # 3. Setor prioritário
    if any(p in c_low or p in d_low for p in PHARMA_COMPANIES) or "farmac" in full:
        score += 11
        reasons.append("indústria farmacêutica/saúde (segmento prioritário)")
    elif any(p in c_low for p in PRIORITY_OTHER_SECTORS) or any(k in full for k in ["fintech", "seguradora", "marketplace", "e-commerce", "tecnologia"]):
        score += 7
        reasons.append("setor prioritário (financeiro, tecnologia ou e-commerce)")

    # 4. Habilidades e ferramentas do currículo
    skill_hits = [k for k in ["veeva", "salesforce", "whatsapp", "e-mail", "email", "kpi", "indicadores", "excel", "powerpoint", "intranet", "compliance", "teste a/b", "ia ", "inteligência artificial", "régua", "segmentação"] if k in full]
    score += min(10, len(skill_hits) * 2)
    if skill_hits:
        reasons.append("match com competências do currículo (" + ", ".join(skill_hits[:4]) + ")")

    # 5. Modelo e localização
    if is_remote or "híbrido" in l_low or "hibrido" in l_low:
        score += 3
        reasons.append("modelo remoto ou híbrido")
    elif "presencial" in l_low:
        gaps.append("Modelo 100% presencial")

    if "osasco" in l_low or "barueri" in l_low or "alphaville" in l_low:
        score += 3
        reasons.append("localização muito próxima a Osasco")

    # Gaps técnicos comuns
    if "inglês avançado" in d_low or "ingles avancado" in d_low or "inglês fluente" in d_low:
        score -= 8
        gaps.append("Exige inglês avançado/fluente")
    if "sql avançado" in d_low or "sql avancado" in d_low:
        score -= 6
        gaps.append("Pede SQL avançado")
    elif "sql" in d_low:
        gaps.append("Menciona noções de SQL como diferencial")

    score = max(40, min(95, score))
    if score >= 90:
        classif = "Compatibilidade excelente"
    elif score >= 80:
        classif = "Compatibilidade alta"
    elif score >= CUTOFF_SCORE:
        classif = "Boa compatibilidade"
    else:
        classif = "Descartar"

    motivo_comp = ("Aderência em " + "; ".join(reasons) + ".") if reasons else "Compatibilidade parcial com o perfil."
    principais_gaps = ("; ".join(gaps) + ".") if gaps else "Validar requisitos específicos na página oficial da vaga."
    motivo_desc = "" if score >= CUTOFF_SCORE else f"Nota {score}/100 (abaixo do corte de {CUTOFF_SCORE}). {principais_gaps}"
    return score, classif, motivo_comp, principais_gaps, motivo_desc


def fetch_gupy_jobs() -> List[Dict]:
    """Consulta a API pública oficial do Portal Gupy (termos gerais + farmacêuticas no Brasil)."""
    collected = []
    seen_urls = set()
    queries = SEARCH_TERMS_GUPY + PHARMA_GUPY_QUERIES
    api_base = "https://portal.api.gupy.io/api/v1/jobs"

    for q in queries:
        try:
            params = {"jobName": q, "limit": 15, "offset": 0}
            resp = requests.get(api_base, params=params, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            items = payload.get("data") or []
            for it in items:
                url = (it.get("jobUrl") or "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                city = (it.get("city") or "").strip()
                state = (it.get("state") or "").strip()
                loc = f"{city}/{state}" if city and state else (city or state or "São Paulo/SP")
                wp_raw = (it.get("workplaceType") or "").lower()
                if "remote" in wp_raw:
                    modelo = "Remoto"
                elif "hybrid" in wp_raw:
                    modelo = "Híbrido"
                elif "on-site" in wp_raw or "onsite" in wp_raw:
                    modelo = "Presencial"
                else:
                    modelo = "Não informado"
                collected.append({
                    "nome": (it.get("name") or "").strip(),
                    "empresa": (it.get("careerPageName") or "Empresa (Gupy)").strip(),
                    "link": url,
                    "fonte": "Gupy (API oficial)",
                    "local": loc,
                    "modelo": modelo,
                    "dataPublicacao": parse_iso_to_br(it.get("publishedDate")),
                    "dataFechamento": parse_iso_to_br(it.get("applicationDeadline")),
                    "descricao": (it.get("description") or "")[:3000],
                })
            time.sleep(0.35)
        except Exception as exc:
            print(f"[Gupy] Aviso na busca '{q}': {exc}")
    return collected


def fetch_linkedin_jobs() -> List[Dict]:
    """Consulta o endpoint público Guest do LinkedIn Jobs para São Paulo/Osasco/Remoto."""
    collected = []
    seen_urls = set()
    endpoint = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"

    for q in SEARCH_TERMS_LINKEDIN:
        try:
            params = {
                "keywords": q,
                "location": "São Paulo, Brasil",
                "f_TPR": "r604800",  # últimos 7 dias
                "start": 0,
            }
            resp = requests.get(endpoint, params=params, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                print(f"[LinkedIn] Status {resp.status_code} para '{q}'")
                continue
            html = resp.text
            cards = re.findall(r"<li[^>]*>(.*?)</li>", html, flags=re.S)
            for card in cards[:12]:
                link_m = re.search(r'href="(https://[^"]*linkedin\.com/jobs/view/[^"?]+)', card)
                title_m = re.search(r'class="base-search-card__title"[^>]*>(.*?)</h3>', card, flags=re.S)
                comp_m = re.search(r'class="base-search-card__subtitle"[^>]*>(.*?)</h4>', card, flags=re.S)
                loc_m = re.search(r'class="job-search-card__location"[^>]*>(.*?)</span>', card, flags=re.S)
                date_m = re.search(r'datetime="(\d{4}-\d{2}-\d{2})"', card)
                if not link_m or not title_m:
                    continue
                url = link_m.group(1).strip()
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                clean_title = re.sub(r"<[^>]+>", "", title_m.group(1)).strip()
                clean_comp = re.sub(r"<[^>]+>", "", comp_m.group(1)).strip() if comp_m else "Empresa (LinkedIn)"
                clean_loc = re.sub(r"<[^>]+>", "", loc_m.group(1)).strip() if loc_m else "São Paulo/SP"
                pub_date = parse_iso_to_br(date_m.group(1)) if date_m else format_br_date(now_br())
                collected.append({
                    "nome": clean_title,
                    "empresa": clean_comp,
                    "link": url,
                    "fonte": "LinkedIn Jobs",
                    "local": clean_loc,
                    "modelo": "Remoto" if "remoto" in clean_loc.lower() else "Não informado",
                    "dataPublicacao": pub_date,
                    "dataFechamento": "Não informado",
                    "descricao": f"{clean_title} {clean_comp} {clean_loc}",
                })
            time.sleep(1.0)
        except Exception as exc:
            print(f"[LinkedIn] Aviso na busca '{q}': {exc}")
    return collected


def fetch_glassdoor_and_pharma_rss() -> List[Dict]:
    """
    Busca APENAS vagas individuais (nunca páginas de busca/lista como '10 vagas de...')
    no Glassdoor Brasil (/job-listing/) e portais ATS individuais (Lever, Greenhouse, Gupy).
    """
    collected = []
    seen_urls = set()
    rss_queries = [
        'site:glassdoor.com.br/job-listing ("Analista de CRM" OR "Analista de Marketing") ("Júnior" OR "Pleno") "São Paulo"',
        'site:jobs.lever.co OR site:boards.greenhouse.io ("CRM" OR "Marketing") ("Júnior" OR "Junior" OR "Pleno") "São Paulo"',
        'site:gupy.io/jobs (Eurofarma OR Hypera OR Sanofi OR Aché OR Novartis OR Roche OR Takeda OR Pfizer OR EMS OR Cimed) ("CRM" OR "Marketing" OR "Excelência Comercial")',
    ]

    for rq in rss_queries:
        try:
            url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(rq) + "&hl=pt-BR&gl=BR&ceid=BR:pt-419"
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.text)
            for item in root.findall(".//item")[:8]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                if not title or not link or link in seen_urls:
                    continue
                nome = title.split(" - ")[0].strip()[:110]
                empresa = title.split(" - ")[-1].strip()[:60] if " - " in title else ""
                # Bloqueia qualquer página de lista/agregador ou sem empresa real
                if not empresa or is_aggregator_or_list_entry(nome, empresa, link):
                    continue
                if not any(w in nome.lower() for w in ["analista", "assistente", "crm", "marketing", "excelência comercial", "excelencia comercial"]):
                    continue
                seen_urls.add(link)
                fonte = "Glassdoor Brasil" if "glassdoor" in (title + link).lower() else "Portal de Carreiras (Pharma/Tech)"
                collected.append({
                    "nome": nome,
                    "empresa": empresa,
                    "link": link,
                    "fonte": fonte,
                    "local": "São Paulo/SP",
                    "modelo": "Não informado",
                    "dataPublicacao": format_br_date(now_br()),
                    "dataFechamento": "Não informado",
                    "descricao": title,
                })
            time.sleep(0.5)
        except Exception as exc:
            print(f"[Glassdoor/RSS] Aviso: {exc}")
    return collected


def send_ntfy_push(title: str, message: str, click_url: str = "https://kelly-santos-santos.github.io/painel-vagas/", priority: str = "default") -> None:
    """Envia notificação Push real 24/7 para celular (POCO F5) e PC via ntfy.sh."""
    if not NTFY_TOPIC:
        return
    try:
        requests.post(
            f"{NTFY_SERVER}/{NTFY_TOPIC}",
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": priority,
                "Click": click_url,
                "Tags": "briefcase,bell",
            },
            timeout=10,
        )
        print(f"[Push ntfy] Enviado: {title}")
    except Exception as exc:
        print(f"[Push ntfy] Erro ao enviar: {exc}")



def fetch_page_text_for_scoring(url: str) -> str:
    """Baixa o texto limpo da página da vaga para cálculo automático pelo robô."""
    if not url or not re.match(r"^https?://", url):
        return ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12, allow_redirects=True)
        if resp.status_code != 200:
            return ""
        raw = resp.text or ""
        raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
        clean = re.sub(r"<[^>]+>", " ", raw)
        clean = re.sub(r"\s+", " ", clean).strip()
        return clean[:4000]
    except requests.RequestException:
        return ""


def next_vaga_id(existing: List[Dict]) -> int:
    max_num = 101
    for v in existing:
        m = re.match(r"VAGA-(\d+)", str(v.get("id", "")))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return max_num + 1


def main() -> None:
    agora = now_br()
    hoje_str = format_br_date(agora)
    print(f"=== Iniciando busca 24/7 em {agora.strftime('%d/%m/%Y às %H:%M')} (Horário de Brasília) ===")

    # 1. Carrega base existente
    if os.path.exists(VAGAS_FILE):
        with open(VAGAS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {"atualizadoEm": "", "atualizadoEmIso": "", "vagas": []}

    vagas_raw: List[Dict] = data.get("vagas") or []
    # Remove páginas de lista/agregador que entraram antes (ex: "10 vagas de...", "glassdoor.com.br"), preservando candidaturas
    vagas: List[Dict] = [
        v for v in vagas_raw
        if v.get("status") in PROGRESS_STATUSES
        or not is_aggregator_or_list_entry(v.get("nome", ""), v.get("empresa", ""), v.get("link", ""))
    ]
    removed_agg = len(vagas_raw) - len(vagas)
    if removed_agg:
        print(f"Limpeza automática: {removed_agg} link(s) agregador(es) de lista removido(s) do JSON.")
    existing_links = {str(v.get("link", "")).split("?")[0].rstrip("/").lower() for v in vagas if v.get("link")}
    existing_keys = {
        f"{str(v.get('nome', '')).lower().strip()}|{str(v.get('empresa', '')).lower().strip()}"
        for v in vagas
    }

    # 2. Coleta nas 3 frentes
    candidates = []
    candidates.extend(fetch_gupy_jobs())
    candidates.extend(fetch_linkedin_jobs())
    candidates.extend(fetch_glassdoor_and_pharma_rss())
    print(f"Total bruto coletado nas fontes: {len(candidates)}")

    # 3. Dedup + Validação de link + Scoring + Carta humanizada
    seq = next_vaga_id(vagas)
    novas_relevantes = []
    novas_adicionadas = 0

    for c in candidates:
        if is_aggregator_or_list_entry(c.get("nome", ""), c.get("empresa", ""), c.get("link", "")):
            continue
        base_link = c["link"].split("?")[0].rstrip("/").lower()
        key = f"{c['nome'].lower().strip()}|{c['empresa'].lower().strip()}"
        if base_link in existing_links or key in existing_keys:
            continue

        score, classif, motivo_comp, gaps, motivo_desc = score_vacancy(
            c["nome"], c["empresa"], c["descricao"], c["local"], c["modelo"]
        )

        # Só valida HTTP e adiciona se nota >= 65 (evita poluir JSON com dezenas de descartes irrelevantes)
        if score < CUTOFF_SCORE:
            continue

        ok_url, final_url = validate_url(c["link"])
        if not ok_url:
            print(f"[Link quebrado/encerrado ignorado] {c['nome']} - {c['link']}")
            continue

        vaga_id = f"VAGA-{seq:03d}"
        seq += 1
        top3 = compute_top3_gupy_skills(c["nome"], c["empresa"], c["descricao"])
        carta = build_human_letter(c["empresa"], c["nome"], c.get("descricao", "") + " " + motivo_comp)

        nova = {
            "id": vaga_id,
            "dataBusca": hoje_str,
            "dataCandidatura": "Não informado",
            "dataPublicacao": c["dataPublicacao"],
            "dataFechamento": c["dataFechamento"],
            "nome": c["nome"],
            "empresa": c["empresa"],
            "link": final_url,
            "fonte": c["fonte"],
            "local": c["local"],
            "modelo": c["modelo"],
            "salario": "Salário não informado",
            "nota": score,
            "classificacao": classif,
            "status": "PARA AVALIAR",
            "habilidadesGupy": top3,
            "motivoCompatibilidade": motivo_comp,
            "principaisGaps": gaps,
            "motivoDescarte": motivo_desc,
            "carta": carta,
            "proximaAcao": f"Aguardando aprovação (OK {vaga_id})",
        }
        vagas.append(nova)
        existing_links.add(base_link)
        existing_keys.add(key)
        novas_adicionadas += 1
        if score >= 75:
            novas_relevantes.append(nova)

    # 3.5. Calcula automaticamente a aderência, habilidades estratégicas e carta de vagas manuais pendentes
    calculadas_manuais = 0
    for v in vagas:
        if v.get("pendenteCalculoRobo") or v.get("nota") is None or v.get("nota") == "":
            page_desc = fetch_page_text_for_scoring(v.get("link", ""))
            desc_para_nota = page_desc or v.get("motivoCompatibilidade", "") or v.get("nome", "")
            sc, cl, mc, gp, md = score_vacancy(
                v.get("nome", ""),
                v.get("empresa", ""),
                desc_para_nota,
                v.get("local", "São Paulo/SP"),
                v.get("modelo", "Não informado"),
            )
            v["nota"] = sc
            v["classificacao"] = cl
            v["motivoCompatibilidade"] = mc
            v["principaisGaps"] = gp
            v["motivoDescarte"] = md if v.get("status") not in PROGRESS_STATUSES else ""
            v["habilidadesGupy"] = compute_top3_gupy_skills(v.get("nome", ""), v.get("empresa", ""), desc_para_nota)
            if not v.get("carta"):
                v["carta"] = build_human_letter(v.get("empresa", "empresa"), v.get("nome", "a posição"), desc_para_nota + " " + mc)
            v["pendenteCalculoRobo"] = False
            v["calculadoPeloRoboEm"] = agora.strftime("%d/%m/%Y às %H:%M") + " (BRT)"
            calculadas_manuais += 1
    if calculadas_manuais:
        print(f"Cálculo automático concluído para {calculadas_manuais} vaga(s) adicionada(s) manualmente.")

    # 4. Atualiza vencimentos automáticos (respeitando candidaturas em progresso) e identifica alertas <= 48h
    expiring_soon = []
    for v in vagas:
        st = v.get("status", "PARA AVALIAR")
        fech_dt = parse_br_date(v.get("dataFechamento", ""))
        if not fech_dt:
            continue
        diff_days = (fech_dt.date() - agora.date()).days
        if diff_days < 0 and st not in PROTECTED_STATUSES:
            v["status"] = "VENCIDA"
            v["proximaAcao"] = f"Prazo encerrado em {v.get('dataFechamento')}"
        elif 0 <= diff_days <= 2 and st not in PROGRESS_STATUSES and st not in {"DESCARTADA", "ENCERRADA", "VENCIDA"} and int(v.get("nota", 0)) >= CUTOFF_SCORE:
            expiring_soon.append((diff_days, v))

    # 5. Grava vagas.json com carimbo de Brasília explícito
    data["atualizadoEm"] = agora.strftime("%d/%m/%Y às %H:%M") + " (BRT)"
    data["atualizadoEmIso"] = agora.isoformat()
    data["vagas"] = vagas

    with open(VAGAS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"Concluído: +{novas_adicionadas} vaga(s) nova(s) válida(s). Total no JSON: {len(vagas)}.")

    # 6. Dispara alertas push (ntfy.sh) se configurado via Secret NTFY_TOPIC
    if novas_relevantes:
        resumo_novas = "\n".join(f"- {v['id']} ({v['nota']}/100): {v['nome']} | {v['empresa']}" for v in novas_relevantes[:5])
        send_ntfy_push(
            f"🎯 {len(novas_relevantes)} nova(s) vaga(s) compatível(is)!",
            resumo_novas,
            priority="high",
        )

    # Envia lembrete de vencimento 1x por dia (na rodada das 09h BRT) para não gerar spam
    if expiring_soon and agora.hour in (9, 10, 11):
        expiring_soon.sort(key=lambda x: x[0])
        linhas = [
            f"- {v['id']} | {v['empresa']}: {'VENCE HOJE' if d == 0 else f'vence em {d} dia(s)'} ({v['dataFechamento']})"
            for d, v in expiring_soon[:6]
        ]
        send_ntfy_push(
            f"⚠️ {len(expiring_soon)} vaga(s) expirando em breve!",
            "\n".join(linhas),
            priority="urgent",
        )


if __name__ == "__main__":
    main()
