"""
Banco de dados — PostgreSQL (Railway / Supabase).
Tabelas: clientes (emitentes), produtos, notas.
"""
import os
import re
import json
import contextlib
from datetime import datetime, date, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()


def _conn():
    """Retorna conexao psycopg2. Substituido por SQLite em run_dev.py."""
    import psycopg2
    url = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_PUBLIC_URL")
    if not url:
        raise RuntimeError("DATABASE_URL nao definida no .env")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    conn = psycopg2.connect(url)
    conn.autocommit = False
    return conn


@contextlib.contextmanager
def _get_conn():
    """Context manager de conexao — usa _conn() por padrao."""
    conn = _conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _dict_cursor(conn):
    """Cursor que retorna dicts — funciona com psycopg2 e SQLite."""
    try:
        import psycopg2.extras
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    except TypeError:
        # SQLite nao aceita cursor_factory
        return conn.cursor()


def _row(cur):
    r = cur.fetchone()
    return dict(r) if r else None


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


# Colunas com maiúscula/minúscula misturada (xLgr, xNome_dest, etc.) — o
# Postgres dobra identificadores não citados pra minúsculas ao devolver o
# resultado (vira "xlgr"), mas o SQLite do run_dev.py preserva o nome
# exatamente como foi declarado ("xLgr"). O resto do código (webapp.py,
# api.py, templates) sempre leu/lê pelo nome em camelCase original — o que
# funciona em dev (SQLite) mas voltava vazio em produção (Postgres). Em vez
# de reescrever todo SELECT com aliases citados, normaliza aqui: se a chave
# camelCase não veio (ou veio vazia) mas a versão em minúsculas tem valor,
# copia pra camelCase.
_CAMPOS_CASE_MISTO = [
    "xLgr", "xCpl", "xBairro", "cMun", "xMun", "xFant",
    "xNome_dest", "xLgr_dest", "xCpl_dest", "xBairro_dest",
    "cMun_dest", "xMun_dest",
]


def _normalizar_case_misto(row):
    if not row:
        return row
    for campo in _CAMPOS_CASE_MISTO:
        if not row.get(campo):
            v = row.get(campo.lower())
            if v:
                row[campo] = v
    return row




# ── Init ──────────────────────────────────────────────────────────

def init_db():
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS clientes (
                    id                  TEXT PRIMARY KEY,
                    razao_social        TEXT DEFAULT '',
                    cnpj                TEXT DEFAULT '',
                    ie                  TEXT DEFAULT '',
                    crt                 INTEGER DEFAULT 1,
                    uf                  TEXT DEFAULT '',
                    cuf                 INTEGER DEFAULT 0,
                    cep                 TEXT DEFAULT '',
                    xLgr                TEXT DEFAULT '',
                    nro                 TEXT DEFAULT '',
                    xCpl                TEXT DEFAULT '',
                    xBairro             TEXT DEFAULT '',
                    cMun                TEXT DEFAULT '',
                    xMun                TEXT DEFAULT '',
                    fone                TEXT DEFAULT '',
                    caminho_certificado TEXT DEFAULT '',
                    senha_certificado   TEXT DEFAULT '',
                    numero_nfe          INTEGER DEFAULT 1,
                    serie               INTEGER DEFAULT 1,
                    id_csc              TEXT DEFAULT '000001',
                    csc                 TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS produtos (
                    id      SERIAL PRIMARY KEY,
                    codigo  TEXT NOT NULL,
                    descricao TEXT NOT NULL,
                    ncm     TEXT DEFAULT '',
                    cfop    TEXT DEFAULT '5102',
                    unidade TEXT DEFAULT 'UN',
                    preco   NUMERIC(14,2) DEFAULT 0,
                    orig    TEXT DEFAULT '0',
                    csosn   TEXT DEFAULT '102',
                    cst_icms TEXT DEFAULT '00',
                    p_icms  NUMERIC(6,2) DEFAULT 12
                );

                CREATE TABLE IF NOT EXISTS notas (
                    id              SERIAL PRIMARY KEY,
                    cliente_id      TEXT REFERENCES clientes(id) ON DELETE SET NULL,
                    chave           TEXT DEFAULT '',
                    n_prot          TEXT DEFAULT '',
                    n_nfe           INTEGER DEFAULT 0,
                    serie           INTEGER DEFAULT 1,
                    nat_op          TEXT DEFAULT 'Venda',
                    tp_nf           TEXT DEFAULT '1',
                    id_dest         TEXT DEFAULT '1',
                    ind_final       TEXT DEFAULT '0',
                    ind_pres        TEXT DEFAULT '1',
                    mod_frete       TEXT DEFAULT '9',
                    tp_pag          TEXT DEFAULT '01',
                    cnpj_dest       TEXT DEFAULT '',
                    cpf_dest        TEXT DEFAULT '',
                    xNome_dest      TEXT DEFAULT '',
                    ie_dest         TEXT DEFAULT '',
                    xLgr_dest       TEXT DEFAULT '',
                    nro_dest        TEXT DEFAULT '',
                    xCpl_dest       TEXT DEFAULT '',
                    xBairro_dest    TEXT DEFAULT '',
                    cMun_dest       TEXT DEFAULT '',
                    xMun_dest       TEXT DEFAULT '',
                    uf_dest         TEXT DEFAULT '',
                    cep_dest        TEXT DEFAULT '',
                    email_dest      TEXT DEFAULT '',
                    itens           JSONB DEFAULT '[]',
                    inf_adic        TEXT DEFAULT '',
                    v_nf            NUMERIC(14,2) DEFAULT 0,
                    status          TEXT DEFAULT 'pendente',
                    observacao      TEXT DEFAULT '',
                    arquivo_xml     TEXT DEFAULT '',
                    modelo          INTEGER DEFAULT 55,
                    criado_em       TIMESTAMP DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS api_emissoes (
                    id              SERIAL PRIMARY KEY,
                    emitente_id     TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    modelo          INTEGER NOT NULL,
                    chave           TEXT DEFAULT '',
                    n_prot          TEXT DEFAULT '',
                    nota_id         INTEGER,
                    xml_path        TEXT DEFAULT '',
                    criado_em       TIMESTAMP DEFAULT NOW(),
                    UNIQUE (emitente_id, idempotency_key)
                );

                CREATE TABLE IF NOT EXISTS api_logs (
                    id             SERIAL PRIMARY KEY,
                    request_id     TEXT,
                    metodo         TEXT,
                    endpoint       TEXT,
                    emitente_id    TEXT,
                    status_code    INTEGER,
                    sucesso        BOOLEAN,
                    erro           TEXT,
                    duracao_ms     INTEGER,
                    criado_em      TIMESTAMP DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS dfe_nsu_cursor (
                    cliente_id TEXT PRIMARY KEY REFERENCES clientes(id) ON DELETE CASCADE,
                    ultimo_nsu BIGINT DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS dfe_documentos (
                    cliente_id      TEXT,
                    nsu             BIGINT,
                    chave           TEXT DEFAULT '',
                    tipo            TEXT DEFAULT '',
                    papel           TEXT DEFAULT '',
                    emitente_cnpj   TEXT DEFAULT '',
                    emitente_nome   TEXT DEFAULT '',
                    data_emissao    TEXT DEFAULT '',
                    valor           NUMERIC(14,2) DEFAULT 0,
                    situacao        TEXT DEFAULT '',
                    manifestado     BOOLEAN DEFAULT FALSE,
                    xml_conteudo    TEXT DEFAULT '',
                    criado_em       TIMESTAMP DEFAULT NOW(),
                    PRIMARY KEY (cliente_id, nsu)
                );

                CREATE TABLE IF NOT EXISTS cte_nsu_cursor (
                    cliente_id TEXT PRIMARY KEY REFERENCES clientes(id) ON DELETE CASCADE,
                    ultimo_nsu BIGINT DEFAULT 0,
                    status TEXT DEFAULT 'parado',
                    docs_processados INTEGER DEFAULT 0,
                    erro TEXT DEFAULT '',
                    atualizado_em TIMESTAMP DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS agendamentos_executados (
                    data TEXT,
                    hora_alvo TEXT,
                    executado_em TIMESTAMP DEFAULT NOW(),
                    PRIMARY KEY (data, hora_alvo)
                );

                CREATE TABLE IF NOT EXISTS cte_documentos (
                    cliente_id      TEXT,
                    nsu             BIGINT,
                    chave           TEXT DEFAULT '',
                    tipo            TEXT DEFAULT '',
                    papel           TEXT DEFAULT '',
                    emitente_cnpj   TEXT DEFAULT '',
                    emitente_nome   TEXT DEFAULT '',
                    data_emissao    TEXT DEFAULT '',
                    valor           NUMERIC(14,2) DEFAULT 0,
                    situacao        TEXT DEFAULT '',
                    xml_conteudo    TEXT DEFAULT '',
                    criado_em       TIMESTAMP DEFAULT NOW(),
                    PRIMARY KEY (cliente_id, nsu)
                );
            """)

    migracoes = [
        "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS xFant TEXT DEFAULT ''",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS v_desc NUMERIC(14,2) DEFAULT 0",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS v_frete NUMERIC(14,2) DEFAULT 0",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS modelo INTEGER DEFAULT 55",
        "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS numero_nfce INTEGER DEFAULT 1",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS fin_nfe TEXT DEFAULT '1'",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS ref_nfe TEXT DEFAULT ''",
        "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS certificado_pfx BYTEA",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS xml_conteudo TEXT",
        "ALTER TABLE dfe_nsu_cursor ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'parado'",
        "ALTER TABLE dfe_nsu_cursor ADD COLUMN IF NOT EXISTS docs_processados INTEGER DEFAULT 0",
        "ALTER TABLE dfe_nsu_cursor ADD COLUMN IF NOT EXISTS erro TEXT DEFAULT ''",
        "ALTER TABLE dfe_nsu_cursor ADD COLUMN IF NOT EXISTS atualizado_em TIMESTAMP DEFAULT NOW()",
        "ALTER TABLE cte_nsu_cursor ADD COLUMN IF NOT EXISTS atualizado_em TIMESTAMP DEFAULT NOW()",
        "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS somente_busca BOOLEAN DEFAULT FALSE",
        "ALTER TABLE notas ADD COLUMN IF NOT EXISTS data_emissao DATE",
        "ALTER TABLE dfe_documentos ADD COLUMN IF NOT EXISTS manifest_erro TEXT DEFAULT ''",
        "ALTER TABLE agendamentos_executados ADD COLUMN IF NOT EXISTS heartbeat TIMESTAMP",
        "ALTER TABLE agendamentos_executados ADD COLUMN IF NOT EXISTS finalizado BOOLEAN DEFAULT FALSE",
    ]
    with _get_conn() as conn:
        with conn.cursor() as cur:
            for sql in migracoes:
                try:
                    cur.execute(sql)
                except Exception:
                    pass


# ── Clientes ──────────────────────────────────────────────────────

def listar_clientes():
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute("SELECT * FROM clientes ORDER BY razao_social, id")
            rows = _rows(cur)
            for r in rows:
                r.pop("certificado_pfx", None)
                _normalizar_case_misto(r)
            return rows


def carregar_cliente(nome: str):
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute("SELECT * FROM clientes WHERE id = %s", (nome,))
            row = _row(cur)
            if row:
                row.pop("certificado_pfx", None)
            return _normalizar_case_misto(row)


def salvar_cliente(nome: str, dados: dict):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            # somente_busca: se quem chama não informa (ex: API, upload de
            # certificado), mantém o valor que já estava gravado.
            if "somente_busca" in dados:
                somente_busca = bool(dados["somente_busca"])
            else:
                cur.execute("SELECT somente_busca FROM clientes WHERE id = %s", (nome,))
                row = cur.fetchone()
                somente_busca = bool(row[0]) if row and row[0] else False
            cur.execute("""
                INSERT INTO clientes
                    (id, razao_social, cnpj, ie, crt, uf, cuf, cep,
                     xLgr, nro, xCpl, xBairro, cMun, xMun, fone, xFant,
                     caminho_certificado, senha_certificado, serie, id_csc, csc,
                     somente_busca)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (id) DO UPDATE SET
                    razao_social        = CASE WHEN COALESCE(EXCLUDED.razao_social,'')=''
                                              THEN clientes.razao_social
                                              ELSE EXCLUDED.razao_social END,
                    cnpj                = CASE WHEN COALESCE(EXCLUDED.cnpj,'')=''
                                              THEN clientes.cnpj
                                              ELSE EXCLUDED.cnpj END,
                    ie                  = CASE WHEN COALESCE(EXCLUDED.ie,'')=''
                                              THEN clientes.ie
                                              ELSE EXCLUDED.ie END,
                    crt                 = EXCLUDED.crt,
                    uf                  = CASE WHEN COALESCE(EXCLUDED.uf,'')=''
                                              THEN clientes.uf
                                              ELSE EXCLUDED.uf END,
                    cuf                 = EXCLUDED.cuf,
                    cep                 = CASE WHEN COALESCE(EXCLUDED.cep,'')=''
                                              THEN clientes.cep
                                              ELSE EXCLUDED.cep END,
                    xLgr                = CASE WHEN COALESCE(EXCLUDED.xLgr,'')=''
                                              THEN clientes.xLgr
                                              ELSE EXCLUDED.xLgr END,
                    nro                 = CASE WHEN COALESCE(EXCLUDED.nro,'')=''
                                              THEN clientes.nro
                                              ELSE EXCLUDED.nro END,
                    xCpl                = EXCLUDED.xCpl,
                    xBairro             = CASE WHEN COALESCE(EXCLUDED.xBairro,'')=''
                                              THEN clientes.xBairro
                                              ELSE EXCLUDED.xBairro END,
                    cMun                = CASE WHEN COALESCE(EXCLUDED.cMun,'')=''
                                              THEN clientes.cMun
                                              ELSE EXCLUDED.cMun END,
                    xMun                = CASE WHEN COALESCE(EXCLUDED.xMun,'')=''
                                              THEN clientes.xMun
                                              ELSE EXCLUDED.xMun END,
                    fone                = EXCLUDED.fone,
                    xFant               = EXCLUDED.xFant,
                    caminho_certificado = CASE WHEN COALESCE(EXCLUDED.caminho_certificado,'')=''
                                              THEN clientes.caminho_certificado
                                              ELSE EXCLUDED.caminho_certificado END,
                    senha_certificado   = CASE WHEN COALESCE(EXCLUDED.senha_certificado,'')=''
                                              THEN clientes.senha_certificado
                                              ELSE EXCLUDED.senha_certificado END,
                    serie               = EXCLUDED.serie,
                    id_csc              = CASE WHEN COALESCE(EXCLUDED.id_csc,'')=''
                                              THEN clientes.id_csc
                                              ELSE EXCLUDED.id_csc END,
                    csc                 = CASE WHEN COALESCE(EXCLUDED.csc,'')=''
                                              THEN clientes.csc
                                              ELSE EXCLUDED.csc END,
                    somente_busca       = EXCLUDED.somente_busca
            """, (
                nome,
                dados.get("razao_social", ""),
                dados.get("cnpj", ""),
                dados.get("ie", ""),
                int(dados.get("crt", 1)),
                dados.get("uf", ""),
                int(dados.get("cuf", 0)),
                dados.get("cep", ""),
                dados.get("xLgr", ""),
                dados.get("nro", ""),
                dados.get("xCpl", ""),
                dados.get("xBairro", ""),
                dados.get("cMun", ""),
                dados.get("xMun", ""),
                dados.get("fone", ""),
                dados.get("xFant", ""),
                dados.get("caminho_certificado", ""),
                dados.get("senha_certificado", ""),
                int(dados.get("serie", 1)),
                dados.get("id_csc", "000001"),
                dados.get("csc", ""),
                somente_busca,
            ))


def deletar_cliente(nome: str):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM clientes WHERE id = %s", (nome,))


def salvar_certificado_bytes(cliente_id: str, dados: bytes):
    """Guarda o .pfx no Postgres (persistente) — o disco do container
    (certs/) é efêmero e some a cada deploy no Railway."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE clientes SET certificado_pfx = %s WHERE id = %s",
                (dados, cliente_id),
            )


def get_certificado_bytes(cliente_id: str):
    """Recupera os bytes do .pfx do Postgres, para re-materializar o
    arquivo em disco quando o container perdeu o que tinha (redeploy)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT certificado_pfx FROM clientes WHERE id = %s", (cliente_id,))
            row = cur.fetchone()
            if not row or row[0] is None:
                return None
            return bytes(row[0])


def proximo_numero_nfe(cliente_id: str, modelo: int = 55) -> int:
    """Incrementa e retorna o proximo nNF (atomico).

    NF-e (55) e NFC-e (65) sao series numericas INDEPENDENTES na SEFAZ —
    por isso cada modelo tem sua propria coluna de contador.
    """
    coluna = "numero_nfe" if modelo == 55 else "numero_nfce"
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"""
                UPDATE clientes SET {coluna} = {coluna} + 1
                WHERE id = %s RETURNING {coluna} - 1
            """, (cliente_id,))
            row = cur.fetchone()
    return row[0] if row else 1


def get_ultimo_nsu_dfe(cliente_id: str) -> int:
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT ultimo_nsu FROM dfe_nsu_cursor WHERE cliente_id = %s",
                        (cliente_id,))
            row = cur.fetchone()
            return int(row[0]) if row else 0


def salvar_ultimo_nsu_dfe(cliente_id: str, nsu: int):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO dfe_nsu_cursor (cliente_id, ultimo_nsu)
                   VALUES (%s, %s)
                   ON CONFLICT (cliente_id) DO UPDATE SET ultimo_nsu = EXCLUDED.ultimo_nsu""",
                (cliente_id, int(nsu)),
            )


def apagar_dfe_documentos(cliente_id: str):
    """Apaga todos os documentos persistidos da Distribuição DFe pra esse
    cliente — usado no 'Ressincronizar do zero' pra garantir que a próxima
    sincronização começa realmente do zero, sem manter nada do histórico
    anterior."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM dfe_documentos WHERE cliente_id = %s", (cliente_id,))


def definir_status_sync_dfe(cliente_id: str, status: str, docs_processados: int = 0, erro: str = ""):
    """Progresso da sincronização em background da Distribuição DFe."""
    agora = datetime.now()
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO dfe_nsu_cursor (cliente_id, status, docs_processados, erro, atualizado_em)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (cliente_id) DO UPDATE SET
                       status = EXCLUDED.status,
                       docs_processados = EXCLUDED.docs_processados,
                       erro = EXCLUDED.erro,
                       atualizado_em = EXCLUDED.atualizado_em""",
                (cliente_id, status, docs_processados, erro, agora),
            )


def get_status_sync_dfe(cliente_id: str) -> dict:
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                "SELECT status, docs_processados, erro, ultimo_nsu, atualizado_em FROM dfe_nsu_cursor WHERE cliente_id = %s",
                (cliente_id,),
            )
            row = _row(cur)
            return row or {"status": "parado", "docs_processados": 0, "erro": "",
                           "ultimo_nsu": 0, "atualizado_em": None}


def salvar_dfe_documento(cliente_id: str, doc: dict):
    """Upsert de um documento da Distribuição DFe — xml_conteudo só é
    sobrescrito quando o novo valor não vier vazio (não apaga um XML já
    conquistado por uma manifestação anterior)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO dfe_documentos
                     (cliente_id, nsu, chave, tipo, papel, emitente_cnpj,
                      emitente_nome, data_emissao, valor, situacao,
                      manifestado, xml_conteudo, manifest_erro)
                   VALUES (%(cliente_id)s, %(nsu)s, %(chave)s, %(tipo)s, %(papel)s,
                           %(emitente_cnpj)s, %(emitente_nome)s, %(data_emissao)s,
                           %(valor)s, %(situacao)s, %(manifestado)s, %(xml_conteudo)s,
                           %(manifest_erro)s)
                   ON CONFLICT (cliente_id, nsu) DO UPDATE SET
                     chave = EXCLUDED.chave, tipo = EXCLUDED.tipo, papel = EXCLUDED.papel,
                     emitente_cnpj = EXCLUDED.emitente_cnpj, emitente_nome = EXCLUDED.emitente_nome,
                     data_emissao = EXCLUDED.data_emissao, valor = EXCLUDED.valor,
                     situacao = EXCLUDED.situacao, manifestado = EXCLUDED.manifestado,
                     manifest_erro = EXCLUDED.manifest_erro,
                     xml_conteudo = CASE WHEN COALESCE(EXCLUDED.xml_conteudo,'')=''
                                          THEN dfe_documentos.xml_conteudo
                                          ELSE EXCLUDED.xml_conteudo END""",
                {
                    "cliente_id": cliente_id,
                    "nsu": int(doc.get("nsu") or 0),
                    "chave": doc.get("chave", ""),
                    "tipo": doc.get("tipo", ""),
                    "papel": doc.get("papel", ""),
                    "emitente_cnpj": doc.get("cnpj_emit", ""),
                    "emitente_nome": doc.get("xNome_emit", ""),
                    "data_emissao": doc.get("dhEmi", ""),
                    "valor": float(doc.get("vNF") or 0),
                    "situacao": doc.get("cSitNFe", ""),
                    "manifestado": bool(doc.get("manifestado", False)),
                    "xml_conteudo": doc.get("xml_conteudo", ""),
                    "manifest_erro": doc.get("manifest_erro", ""),
                },
            )


def marcar_dfe_manifestado(cliente_id: str, chave: str):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE dfe_documentos SET manifestado = TRUE, manifest_erro = '' "
                "WHERE cliente_id = %s AND chave = %s",
                (cliente_id, chave),
            )


def registrar_erro_manifestacao(cliente_id: str, chave: str, msg: str):
    """Guarda por que a manifestação dessa nota não foi registrada, pra
    aparecer na tela em vez de ficar só no log do servidor."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE dfe_documentos SET manifest_erro = %s "
                "WHERE cliente_id = %s AND chave = %s AND manifestado = FALSE",
                ((msg or "")[:300], cliente_id, chave),
            )


def listar_dfe_pendentes_manifestacao(cliente_id: str) -> list:
    """Chaves de notas recebidas (resumo/destinatario) que ainda não foram
    manifestadas — seja porque a manifestação automática na sincronização
    falhou, seja porque ficaram de fora da janela que foi processada.
    Fora as que a SEFAZ já recusou por prazo (cStat 596: a Ciência só vale
    até 10 dias da autorização) — o prazo só piora, então reinsistir em toda
    sincronização só gastava chamadas à toa."""
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                """SELECT DISTINCT chave FROM dfe_documentos
                   WHERE cliente_id = %s AND tipo = 'resumo'
                     AND papel = 'destinatario' AND manifestado = FALSE
                     AND chave <> ''
                     AND COALESCE(manifest_erro, '') NOT LIKE '[596]%%'""",
                (cliente_id,),
            )
            return [r["chave"] for r in _rows(cur)]


def existe_dfe_chave(cliente_id: str, chave: str) -> bool:
    """Se essa chave já está salva (em qualquer NSU, sintético ou real)
    pra esse cliente — usado pra não alarmar falso positivo de 'nota
    perdida' quando ela já foi persistida por outro caminho (ex: um dos
    eventos ligados a ela já trouxe a nota completa)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM dfe_documentos WHERE cliente_id = %s AND chave = %s LIMIT 1",
                (cliente_id, chave),
            )
            return cur.fetchone() is not None


def listar_dfe_documentos(cliente_id: str, limit: int = 200, offset: int = 0):
    """Devolve (pagina, total) — já deduplicado por chave. `total` é depois
    da deduplicação, pra bater com o que a paginação da tela mostra."""
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                "SELECT * FROM dfe_documentos WHERE cliente_id = %s ORDER BY nsu DESC",
                (cliente_id,),
            )
            rows = _rows(cur)

    # A mesma NF-e pode aparecer duas vezes: uma como "resumo" (antes de
    # manifestar) e outra como "completa" (depois) — a manifestação faz a
    # SEFAZ gerar uma entrada NOVA na distribuição (NSU diferente) em vez de
    # atualizar a antiga, então viram duas linhas da mesma nota. Mantém só a
    # versão mais completa por chave; eventos (sem essa dualidade) passam
    # direto.
    ordem_tipo = {"completa": 2, "resumo": 1}
    melhor_por_chave = {}
    outros = []
    for r in rows:
        if r.get("tipo") not in ordem_tipo or not r.get("chave"):
            outros.append(r)
            continue
        chave = r["chave"]
        atual = melhor_por_chave.get(chave)
        if atual is None or ordem_tipo[r["tipo"]] > ordem_tipo[atual["tipo"]]:
            melhor_por_chave[chave] = r

    combinados = list(melhor_por_chave.values()) + outros
    combinados.sort(key=lambda r: r["nsu"], reverse=True)
    return combinados[offset:offset + limit], len(combinados)


def xmls_dfe_documentos(cliente_id: str, papel: str = None):
    """[(chave, xml_conteudo)] de todo documento já completo (com XML) desse
    emitente — pra download em lote (ZIP). Só tipo='completa' tem XML."""
    filtros = ["cliente_id = %s", "tipo = 'completa'", "xml_conteudo <> ''"]
    params = [cliente_id]
    if papel:
        filtros.append("papel = %s")
        params.append(papel)
    where = " AND ".join(filtros)
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT chave, xml_conteudo FROM dfe_documentos WHERE {where} ORDER BY nsu",
                params,
            )
            return cur.fetchall()


# ── Distribuição DFe — CT-e (tabelas paralelas às de NF-e, mesmo NSU é
# exclusivo por serviço/documento — não dá pra compartilhar cursor) ────────

def get_ultimo_nsu_cte(cliente_id: str) -> int:
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT ultimo_nsu FROM cte_nsu_cursor WHERE cliente_id = %s",
                        (cliente_id,))
            row = cur.fetchone()
            return int(row[0]) if row else 0


def salvar_ultimo_nsu_cte(cliente_id: str, nsu: int):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cte_nsu_cursor (cliente_id, ultimo_nsu)
                   VALUES (%s, %s)
                   ON CONFLICT (cliente_id) DO UPDATE SET ultimo_nsu = EXCLUDED.ultimo_nsu""",
                (cliente_id, int(nsu)),
            )


def apagar_cte_documentos(cliente_id: str):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cte_documentos WHERE cliente_id = %s", (cliente_id,))


def definir_status_sync_cte(cliente_id: str, status: str, docs_processados: int = 0, erro: str = ""):
    agora = datetime.now()
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cte_nsu_cursor (cliente_id, status, docs_processados, erro, atualizado_em)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (cliente_id) DO UPDATE SET
                       status = EXCLUDED.status,
                       docs_processados = EXCLUDED.docs_processados,
                       erro = EXCLUDED.erro,
                       atualizado_em = EXCLUDED.atualizado_em""",
                (cliente_id, status, docs_processados, erro, agora),
            )


def get_status_sync_cte(cliente_id: str) -> dict:
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                "SELECT status, docs_processados, erro, ultimo_nsu, atualizado_em FROM cte_nsu_cursor WHERE cliente_id = %s",
                (cliente_id,),
            )
            row = _row(cur)
            return row or {"status": "parado", "docs_processados": 0, "erro": "",
                           "ultimo_nsu": 0, "atualizado_em": None}


def salvar_cte_documento(cliente_id: str, doc: dict):
    """Upsert de um documento da Distribuição DFe de CT-e — mesmo padrão
    protetivo de xml_conteudo do equivalente em NF-e (salvar_dfe_documento)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cte_documentos
                     (cliente_id, nsu, chave, tipo, papel, emitente_cnpj,
                      emitente_nome, data_emissao, valor, situacao, xml_conteudo)
                   VALUES (%(cliente_id)s, %(nsu)s, %(chave)s, %(tipo)s, %(papel)s,
                           %(emitente_cnpj)s, %(emitente_nome)s, %(data_emissao)s,
                           %(valor)s, %(situacao)s, %(xml_conteudo)s)
                   ON CONFLICT (cliente_id, nsu) DO UPDATE SET
                     chave = EXCLUDED.chave, tipo = EXCLUDED.tipo, papel = EXCLUDED.papel,
                     emitente_cnpj = EXCLUDED.emitente_cnpj, emitente_nome = EXCLUDED.emitente_nome,
                     data_emissao = EXCLUDED.data_emissao, valor = EXCLUDED.valor,
                     situacao = EXCLUDED.situacao,
                     xml_conteudo = CASE WHEN COALESCE(EXCLUDED.xml_conteudo,'')=''
                                          THEN cte_documentos.xml_conteudo
                                          ELSE EXCLUDED.xml_conteudo END""",
                {
                    "cliente_id": cliente_id,
                    "nsu": int(doc.get("nsu") or 0),
                    "chave": doc.get("chave", ""),
                    "tipo": doc.get("tipo", ""),
                    "papel": doc.get("papel", ""),
                    "emitente_cnpj": doc.get("cnpj_emit", ""),
                    "emitente_nome": doc.get("xNome_emit", ""),
                    "data_emissao": doc.get("dhEmi", ""),
                    "valor": float(doc.get("vNF") or 0),
                    "situacao": doc.get("cSitNFe", ""),
                    "xml_conteudo": doc.get("xml_conteudo", ""),
                },
            )


def existe_cte_chave(cliente_id: str, chave: str) -> bool:
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM cte_documentos WHERE cliente_id = %s AND chave = %s LIMIT 1",
                (cliente_id, chave),
            )
            return cur.fetchone() is not None


def listar_cte_documentos(cliente_id: str, limit: int = 200, offset: int = 0):
    """Devolve (pagina, total) — mesma deduplicação por chave do equivalente
    em NF-e (resumo/completa da mesma chave; eventos sempre passam)."""
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                "SELECT * FROM cte_documentos WHERE cliente_id = %s ORDER BY nsu DESC",
                (cliente_id,),
            )
            rows = _rows(cur)

    ordem_tipo = {"completa": 2, "resumo": 1}
    melhor_por_chave = {}
    outros = []
    for r in rows:
        if r.get("tipo") not in ordem_tipo or not r.get("chave"):
            outros.append(r)
            continue
        chave = r["chave"]
        atual = melhor_por_chave.get(chave)
        if atual is None or ordem_tipo[r["tipo"]] > ordem_tipo[atual["tipo"]]:
            melhor_por_chave[chave] = r

    combinados = list(melhor_por_chave.values()) + outros
    combinados.sort(key=lambda r: r["nsu"], reverse=True)
    return combinados[offset:offset + limit], len(combinados)


def xmls_cte_documentos(cliente_id: str, papel: str = None):
    filtros = ["cliente_id = %s", "tipo = 'completa'", "xml_conteudo <> ''"]
    params = [cliente_id]
    if papel:
        filtros.append("papel = %s")
        params.append(papel)
    where = " AND ".join(filtros)
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT chave, xml_conteudo FROM cte_documentos WHERE {where} ORDER BY nsu",
                params,
            )
            return cur.fetchall()


def reivindicar_agendamento(data: str, hora_alvo: str) -> bool:
    """Tenta 'reivindicar' a execução de um agendamento (data + horário-alvo,
    ex: '2026-10-01' + '08'). Usado pra evitar rodar a mesma rotina duas
    vezes quando o servidor tem mais de um worker (cada processo tem sua
    própria thread de agendamento) — só o primeiro a inserir com sucesso
    (sem conflito) de fato executa a tarefa; os outros veem o conflito e
    pulam essa rodada."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            try:
                agora = datetime.now()
                cur.execute(
                    "INSERT INTO agendamentos_executados (data, hora_alvo, executado_em, heartbeat) "
                    "VALUES (%s, %s, %s, %s)",
                    (data, hora_alvo, agora, agora),
                )
                return True
            except Exception:
                return False


def heartbeat_agendamento(data: str, hora_alvo: str):
    """Sinal de vida da rodada (a cada cliente atendido)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE agendamentos_executados SET heartbeat = %s "
                        "WHERE data = %s AND hora_alvo = %s",
                        (datetime.now(), data, hora_alvo))


def finalizar_agendamento(data: str, hora_alvo: str):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE agendamentos_executados SET finalizado = TRUE, heartbeat = %s "
                        "WHERE data = %s AND hora_alvo = %s",
                        (datetime.now(), data, hora_alvo))


def retomar_agendamento_abandonado(data: str, hora_alvo: str, minutos: int = 30):
    """Se a rodada desse horário foi iniciada mas não terminou e está sem sinal
    de vida há `minutos` (o servidor reiniciou/deployou no meio — a rodada roda
    numa thread, que morre junto), 'toma' a rodada pra retomá-la. O UPDATE
    condicional é atômico: com 2 workers, só um leva (o outro encontra o sinal
    de vida já renovado). Devolve quando a rodada começou (pra pular quem já
    foi atendido nela) ou None."""
    limite = datetime.now() - timedelta(minutes=minutos)
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE agendamentos_executados SET heartbeat = %s
                   WHERE data = %s AND hora_alvo = %s AND COALESCE(finalizado, FALSE) = FALSE
                     AND COALESCE(heartbeat, executado_em) < %s""",
                (datetime.now(), data, hora_alvo, limite),
            )
            if cur.rowcount != 1:
                return None
            cur.execute("SELECT executado_em FROM agendamentos_executados "
                        "WHERE data = %s AND hora_alvo = %s", (data, hora_alvo))
            row = cur.fetchone()
            return row[0] if row else None


# ── Produtos ──────────────────────────────────────────────────────

def listar_produtos():
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute("SELECT * FROM produtos ORDER BY codigo")
            return _rows(cur)


def salvar_produto(dados: dict, produto_id: int = None):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            if produto_id:
                cur.execute("""
                    UPDATE produtos SET
                        codigo=%s, descricao=%s, ncm=%s, cfop=%s,
                        unidade=%s, preco=%s, orig=%s, csosn=%s,
                        cst_icms=%s, p_icms=%s
                    WHERE id=%s
                """, (
                    dados["codigo"], dados["descricao"], dados.get("ncm", ""),
                    dados.get("cfop", "5102"), dados.get("unidade", "UN"),
                    float(dados.get("preco", 0)), dados.get("orig", "0"),
                    dados.get("csosn", "102"), dados.get("cst_icms", "00"),
                    float(dados.get("p_icms", 12)), produto_id,
                ))
            else:
                cur.execute("""
                    INSERT INTO produtos (codigo, descricao, ncm, cfop, unidade,
                        preco, orig, csosn, cst_icms, p_icms)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (
                    dados["codigo"], dados["descricao"], dados.get("ncm", ""),
                    dados.get("cfop", "5102"), dados.get("unidade", "UN"),
                    float(dados.get("preco", 0)), dados.get("orig", "0"),
                    dados.get("csosn", "102"), dados.get("cst_icms", "00"),
                    float(dados.get("p_icms", 12)),
                ))


def deletar_produto(produto_id: int):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM produtos WHERE id = %s", (produto_id,))


# ── Notas ─────────────────────────────────────────────────────────

def criar_nota(dados: dict) -> int:
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO notas (
                    cliente_id, n_nfe, serie, nat_op, tp_nf, id_dest,
                    ind_final, ind_pres, mod_frete, tp_pag,
                    cnpj_dest, cpf_dest, xNome_dest, ie_dest,
                    xLgr_dest, nro_dest, xCpl_dest, xBairro_dest,
                    cMun_dest, xMun_dest, uf_dest, cep_dest, email_dest,
                    itens, inf_adic, v_nf, v_desc, v_frete, modelo,
                    fin_nfe, ref_nfe, status
                ) VALUES (
                    %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    %s,%s,%s,%s,%s,%s,%s,%s,'pendente'
                ) RETURNING id
            """, (
                dados.get("cliente_id"),
                int(dados.get("n_nfe", 0)),
                int(dados.get("serie", 1)),
                dados.get("nat_op", "Venda"),
                dados.get("tp_nf", "1"),
                dados.get("id_dest", "1"),
                dados.get("ind_final", "0"),
                dados.get("ind_pres", "1"),
                dados.get("mod_frete", "9"),
                dados.get("tp_pag", "01"),
                dados.get("cnpj_dest", ""),
                dados.get("cpf_dest", ""),
                dados.get("xNome_dest", ""),
                dados.get("ie_dest", ""),
                dados.get("xLgr_dest", ""),
                dados.get("nro_dest", ""),
                dados.get("xCpl_dest", ""),
                dados.get("xBairro_dest", ""),
                dados.get("cMun_dest", ""),
                dados.get("xMun_dest", ""),
                dados.get("uf_dest", ""),
                dados.get("cep_dest", ""),
                dados.get("email_dest", ""),
                json.dumps(dados.get("itens", [])),
                dados.get("inf_adic", ""),
                float(dados.get("v_nf", 0)),
                float(dados.get("v_desc", 0)),
                float(dados.get("v_frete", 0)),
                int(dados.get("modelo", 55)),
                dados.get("fin_nfe", "1"),
                dados.get("ref_nfe", ""),
            ))
            return cur.fetchone()[0]


def _filtros_periodo_notas(cliente_id=None, status=None, data_ini=None, data_fim=None,
                           alias="n"):
    filters, params = [], []
    if cliente_id:
        filters.append(f"{alias}.cliente_id = %s")
        params.append(cliente_id)
    if status:
        filters.append(f"{alias}.status = %s")
        params.append(status)
    if data_ini or data_fim:
        # O período é o dia de EMISSÃO em Brasília (data_emissao, tirada do
        # dhEmi do XML). criado_em é gravado em UTC pelo banco: usá-lo direto
        # jogava pro mês seguinte tudo que foi emitido depois das 21h de
        # Brasília no último dia do mês. Só quando a nota não tem data de
        # emissão (pendente/erro, ou antiga sem XML) cai pro criado_em,
        # convertendo os limites do dia de Brasília pra UTC (+3h, sem horário
        # de verão desde 2019).
        emi, cri = [], []
        p_emi, p_cri = [], []
        if data_ini:
            emi.append(f"{alias}.data_emissao >= %s"); p_emi.append(data_ini)
            cri.append(f"{alias}.criado_em >= %s")
            p_cri.append((datetime.fromisoformat(data_ini) + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
        if data_fim:
            emi.append(f"{alias}.data_emissao <= %s"); p_emi.append(data_fim)
            cri.append(f"{alias}.criado_em < %s")
            p_cri.append((datetime.fromisoformat(data_fim) + timedelta(days=1, hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
        filters.append(
            f"(({' AND '.join(emi)}) OR ({alias}.data_emissao IS NULL AND {' AND '.join(cri)}))")
        params.extend(p_emi + p_cri)
    return filters, params


_RE_DHEMI = re.compile(r"<dhEmi>\s*(\d{4}-\d{2}-\d{2})")
_BRT = timezone(timedelta(hours=-3))


def _data_emissao_do_xml(xml) -> str:
    """'YYYY-MM-DD' (dia de emissão em Brasília) tirado do dhEmi do XML."""
    m = _RE_DHEMI.search(xml or "")
    return m.group(1) if m else ""


def data_emissao_nota(nota: dict):
    """Dia de emissão da nota em Brasília (date) ou None. Usa data_emissao;
    se não tiver, converte criado_em (UTC) pra Brasília."""
    d = nota.get("data_emissao")
    if d:
        try:
            return date.fromisoformat(str(d)[:10])
        except ValueError:
            pass
    c = nota.get("criado_em")
    if c:
        try:
            dt = c if isinstance(c, datetime) else datetime.fromisoformat(str(c)[:19])
            return (dt - timedelta(hours=3)).date()
        except ValueError:
            pass
    return None


def preencher_data_emissao() -> int:
    """Preenche data_emissao das notas que já tinham XML guardado (as
    emitidas antes desta coluna existir), lendo o dhEmi. Roda no startup;
    só mexe em linhas com data_emissao vazia."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT id, xml_conteudo FROM notas
                           WHERE data_emissao IS NULL
                             AND xml_conteudo IS NOT NULL AND xml_conteudo <> ''""")
            achadas = [(i, _data_emissao_do_xml(x)) for i, x in cur.fetchall()]
            n = 0
            for nota_id, d in achadas:
                if d:
                    cur.execute("UPDATE notas SET data_emissao = %s WHERE id = %s", (d, nota_id))
                    n += 1
            return n


def listar_notas(cliente_id: str = None, status: str = None,
                 data_ini: str = None, data_fim: str = None):
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            filters, params = _filtros_periodo_notas(cliente_id, status, data_ini, data_fim)
            where = ("WHERE " + " AND ".join(filters)) if filters else ""
            cur.execute(f"""
                SELECT n.*, c.razao_social
                FROM notas n
                LEFT JOIN clientes c ON c.id = n.cliente_id
                {where}
                ORDER BY n.id DESC
            """, params)
            rows = _rows(cur)
            for r in rows:
                if isinstance(r.get("itens"), str):
                    r["itens"] = json.loads(r["itens"])
                _normalizar_case_misto(r)
            return rows


def totalizar_notas(cliente_id: str = None, status: str = None,
                    data_ini: str = None, data_fim: str = None) -> dict:
    """Quantidade e soma de valor das notas no período/filtro — pra exibir
    um totalizador na tela sem ter que somar na mão."""
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            filters, params = _filtros_periodo_notas(cliente_id, status, data_ini, data_fim)
            where = ("WHERE " + " AND ".join(filters)) if filters else ""
            cur.execute(f"""
                SELECT COUNT(*) AS quantidade, COALESCE(SUM(n.v_nf), 0) AS total_valor
                FROM notas n
                {where}
            """, params)
            row = _row(cur) or {"quantidade": 0, "total_valor": 0}
            return {"quantidade": int(row["quantidade"] or 0),
                    "total_valor": float(row["total_valor"] or 0)}


def xmls_notas(cliente_id: str = None, status: str = "emitido",
              data_ini: str = None, data_fim: str = None):
    """[(chave, xml_conteudo, n_nfe, modelo)] das notas emitidas no
    período/filtro — pra download em lote (ZIP)."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            filters, params = _filtros_periodo_notas(cliente_id, status, data_ini, data_fim)
            filters.append("n.xml_conteudo IS NOT NULL AND n.xml_conteudo <> ''")
            where = "WHERE " + " AND ".join(filters)
            cur.execute(f"""
                SELECT n.chave, n.xml_conteudo, n.n_nfe, n.modelo
                FROM notas n
                {where}
                ORDER BY n.n_nfe
            """, params)
            return cur.fetchall()


def get_nota(nota_id: int):
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute("""
                SELECT n.*, c.razao_social, c.cnpj as cnpj_emit,
                       c.uf, c.ie, c.crt, c.xLgr, c.nro, c.xCpl,
                       c.xBairro, c.cMun, c.xMun, c.cep, c.fone,
                       c.caminho_certificado, c.senha_certificado,
                       c.serie as serie_emit, c.xFant, c.id_csc, c.csc
                FROM notas n
                LEFT JOIN clientes c ON c.id = n.cliente_id
                WHERE n.id = %s
            """, (nota_id,))
            r = _row(cur)
            if r and isinstance(r.get("itens"), str):
                r["itens"] = json.loads(r["itens"])
            return _normalizar_case_misto(r)


def update_nota_status(nota_id: int, status: str, obs: str = None):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE notas SET status=%s, observacao=%s WHERE id=%s",
                (status, obs, nota_id),
            )


def update_nota_emitida(nota_id: int, chave: str, n_prot: str, xml_path: str):
    # Guarda o conteúdo do XML também no Postgres — o disco do container
    # (downloads/) é efêmero no Railway e some a cada redeploy, quebrando
    # download do XML e geração de PDF (que lê tpAmb/dhRecbto etc. do
    # arquivo). Lido aqui, na hora, enquanto o arquivo ainda existe.
    xml_conteudo = None
    try:
        if xml_path and os.path.isfile(xml_path):
            with open(xml_path, "r", encoding="utf-8") as f:
                xml_conteudo = f.read()
    except Exception:
        pass
    data_emissao = (_data_emissao_do_xml(xml_conteudo)
                    or datetime.now(_BRT).date().isoformat())
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE notas SET chave=%s, n_prot=%s, arquivo_xml=%s, "
                "xml_conteudo=%s, data_emissao=%s, status='emitido' WHERE id=%s",
                (chave, n_prot, xml_path, xml_conteudo, data_emissao, nota_id),
            )


def excluir_nota(nota_id: int):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM notas WHERE id = %s", (nota_id,))


def marcar_notas_inutilizadas(cliente_id: str, modelo: int, serie: int,
                              nnf_ini: int, nnf_fin: int, justificativa: str = "") -> int:
    """Marca como 'inutilizado' as notas locais dentro da faixa inutilizada
    na SEFAZ — o número é reservado na criação da nota, então uma emissão que
    falhou deixa a nota presa em 'erro'/'pendente' mesmo depois da baixa.
    Nunca mexe em 'emitido'/'cancelado' (já passaram pela SEFAZ). Devolve
    quantas notas foram atualizadas."""
    obs = "Numeração inutilizada na SEFAZ" + (f": {justificativa}" if justificativa else "")
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE notas SET status = 'inutilizado', observacao = %s
                   WHERE cliente_id = %s AND COALESCE(modelo, 55) = %s
                     AND COALESCE(serie, 1) = %s
                     AND n_nfe BETWEEN %s AND %s
                     AND status IN ('pendente', 'erro')""",
                (obs, cliente_id, int(modelo), int(serie), int(nnf_ini), int(nnf_fin)),
            )
            return cur.rowcount


def update_nota_cancelada(nota_id: int):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE notas SET status='cancelado' WHERE id=%s", (nota_id,)
            )


def get_nota_por_chave(chave: str):
    """Localiza a nota (emitida pela API ou pelo admin) por chave de acesso —
    usado pela API pra cancelar/gerar DANFE sem o chamador reenviar dados."""
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute("""
                SELECT n.*, c.razao_social, c.cnpj as cnpj_emit,
                       c.uf, c.ie, c.crt, c.xLgr, c.nro, c.xCpl,
                       c.xBairro, c.cMun, c.xMun, c.cep, c.fone,
                       c.caminho_certificado, c.senha_certificado,
                       c.serie as serie_emit, c.xFant, c.id_csc, c.csc
                FROM notas n
                LEFT JOIN clientes c ON c.id = n.cliente_id
                WHERE n.chave = %s
                ORDER BY n.id DESC LIMIT 1
            """, (chave,))
            r = _row(cur)
            if r and isinstance(r.get("itens"), str):
                r["itens"] = json.loads(r["itens"])
            return _normalizar_case_misto(r)


# ── Idempotência da API (evita duplicar número em retentativas) ────

def buscar_emissao_idempotente(emitente_id: str, idempotency_key: str):
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            cur.execute(
                "SELECT * FROM api_emissoes WHERE emitente_id=%s AND idempotency_key=%s",
                (emitente_id, idempotency_key),
            )
            return _row(cur)


def registrar_emissao_idempotente(emitente_id: str, idempotency_key: str, modelo: int,
                                   chave: str, n_prot: str, nota_id: int, xml_path: str):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO api_emissoes
                    (emitente_id, idempotency_key, modelo, chave, n_prot, nota_id, xml_path)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (emitente_id, idempotency_key) DO NOTHING
            """, (emitente_id, idempotency_key, modelo, chave, n_prot, nota_id, xml_path))


# ── Log de chamadas da API (auditoria/diagnóstico) ──────────────────

def registrar_api_log(rec: dict):
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO api_logs
                    (request_id, metodo, endpoint, emitente_id, status_code,
                     sucesso, erro, duracao_ms)
                VALUES (%(request_id)s, %(metodo)s, %(endpoint)s, %(emitente_id)s,
                        %(status_code)s, %(sucesso)s, %(erro)s, %(duracao_ms)s)
            """, rec)


def listar_api_logs(limit: int = 200, apenas_erros: bool = False):
    with _get_conn() as conn:
        with _dict_cursor(conn) as cur:
            where = "WHERE sucesso = FALSE" if apenas_erros else ""
            cur.execute(f"SELECT * FROM api_logs {where} ORDER BY id DESC LIMIT %s", (limit,))
            return _rows(cur)
