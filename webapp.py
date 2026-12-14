"""
Emissor NF-e — Painel Web (Flask).
Gerencia clientes (emitentes), produtos e notas fiscais modelo 55.
"""
import os
import re
import json
import threading
from functools import wraps
from datetime import datetime, timedelta, timezone

from flask import (Flask, render_template, request, jsonify,
                   redirect, url_for, session, abort, send_file, Response)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import db

app = Flask(__name__, template_folder="templates")
app.secret_key = os.environ.get("SECRET_KEY", "nfe_webapp_2025")
app.permanent_session_lifetime = timedelta(days=30)

from api import api_bp
app.register_blueprint(api_bp)

ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin")

def _init_app():
    try:
        db.init_db()
    except Exception as e:
        print(f"[startup] AVISO: init_db falhou — {e}", flush=True)
    try:
        n = db.preencher_data_emissao()
        if n:
            print(f"[startup] data_emissao preenchida em {n} nota(s) antiga(s)", flush=True)
    except Exception as e:
        print(f"[startup] AVISO: preencher_data_emissao falhou — {e}", flush=True)

with app.app_context():
    _init_app()


def _so_numeros(s: str) -> str:
    return re.sub(r"\D", "", s or "")


ERRO_SOMENTE_BUSCA = ("Esse emitente está cadastrado só para buscar notas — "
                      "desmarque \"só buscar notas\" e complete o cadastro "
                      "(IE, regime, endereço) para poder emitir.")


def _int_ou(valor, padrao: int) -> int:
    try:
        return int(str(valor).strip())
    except (TypeError, ValueError):
        return padrao


def _certs_path() -> str:
    p = os.environ.get("CERTS_PATH") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "certs"
    )
    os.makedirs(p, exist_ok=True)
    return p


def _requer_login(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logado"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


# ── Auth ──────────────────────────────────────────────────────────

@app.route("/")
def index():
    return redirect(url_for("admin_notas"))


@app.route("/login", methods=["GET", "POST"])
def login():
    erro = None
    if request.method == "POST":
        if (request.form.get("usuario") == ADMIN_USER and
                request.form.get("senha") == ADMIN_PASS):
            session.permanent = True
            session["logado"] = True
            return redirect(url_for("admin_notas"))
        erro = "Usuário ou senha incorretos."
    return render_template("admin/login.html", erro=erro)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Notas ─────────────────────────────────────────────────────────

@app.route("/admin/notas")
@_requer_login
def admin_notas():
    cliente_id = request.args.get("cliente_id", "")
    status     = request.args.get("status", "")
    data_ini   = request.args.get("data_ini", "")
    data_fim   = request.args.get("data_fim", "")
    notas      = db.listar_notas(
        cliente_id=cliente_id or None,
        status=status or None,
        data_ini=data_ini or None,
        data_fim=data_fim or None,
    )
    # Sem filtro de status escolhido, o totalizador soma só 'emitido'
    # (faturamento de verdade) — pendente/erro/cancelado inflariam o valor
    # com notas que nunca foram (ou deixaram de ser) autorizadas na SEFAZ.
    # Se o usuário escolhe um status específico (ex: "Erro"), respeita a
    # escolha dele pra poder auditar aquele grupo.
    totais = db.totalizar_notas(
        cliente_id=cliente_id or None,
        status=status or "emitido",
        data_ini=data_ini or None,
        data_fim=data_fim or None,
    )
    clientes = db.listar_clientes()
    return render_template("admin/notas.html",
                           notas=notas, clientes=clientes,
                           filtro_cliente=cliente_id, filtro_status=status,
                           filtro_data_ini=data_ini, filtro_data_fim=data_fim,
                           totais=totais)


@app.route("/admin/notas/baixar-lote")
@_requer_login
def admin_notas_baixar_lote():
    """ZIP com os XMLs das notas emitidas no período/filtro selecionado."""
    import io, zipfile
    cliente_id = request.args.get("cliente_id", "")
    data_ini   = request.args.get("data_ini", "")
    data_fim   = request.args.get("data_fim", "")
    linhas = db.xmls_notas(
        cliente_id=cliente_id or None,
        data_ini=data_ini or None,
        data_fim=data_fim or None,
    )
    if not linhas:
        return "Nenhuma nota emitida encontrada pra esse período/filtro.", 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for chave, xml_conteudo, n_nfe, modelo in linhas:
            prefixo = "NFCe" if modelo == 65 else "NFe"
            nome = f"{prefixo}{n_nfe}-{chave}.xml" if chave else f"{prefixo}{n_nfe}.xml"
            zf.writestr(nome, xml_conteudo or "")
    buf.seek(0)
    sufixo = ""
    if data_ini or data_fim:
        sufixo = f"_{data_ini or 'inicio'}_a_{data_fim or 'hoje'}"
    nome_arquivo = f"notas{('_' + cliente_id) if cliente_id else ''}{sufixo}.zip"
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'})


@app.route("/admin/notas/nova", methods=["GET", "POST"])
@_requer_login
def admin_nova_nota():
    clientes = [c for c in db.listar_clientes() if not c.get("somente_busca")]
    produtos  = db.listar_produtos()

    if request.method == "GET":
        return render_template("admin/nova_nota.html",
                               clientes=clientes, produtos=produtos)

    # POST — receber JSON do formulário
    dados = request.get_json(force=True) or {}

    cliente_id = dados.get("cliente_id", "")
    cliente    = db.carregar_cliente(cliente_id)
    if not cliente:
        return jsonify({"erro": "Emitente não encontrado"}), 404
    if cliente.get("somente_busca"):
        return jsonify({"erro": ERRO_SOMENTE_BUSCA}), 400

    n_nfe = db.proximo_numero_nfe(cliente_id, modelo=55)

    nota_dados = {
        "cliente_id":   cliente_id,
        "n_nfe":        n_nfe,
        "serie":        int(cliente.get("serie", 1)),
        "nat_op":       dados.get("nat_op", "Venda"),
        "tp_nf":        dados.get("tp_nf", "1"),
        "id_dest":      dados.get("id_dest", "1"),
        "ind_final":    dados.get("ind_final", "0"),
        "ind_pres":     dados.get("ind_pres", "1"),
        "mod_frete":    dados.get("mod_frete", "9"),
        "tp_pag":       dados.get("tp_pag", "01"),
        "cnpj_dest":    _so_numeros(dados.get("cnpj_dest", "")),
        "cpf_dest":     _so_numeros(dados.get("cpf_dest", "")),
        "xNome_dest":   dados.get("xNome_dest", ""),
        "ie_dest":      dados.get("ie_dest", ""),
        "xLgr_dest":    dados.get("xLgr_dest", ""),
        "nro_dest":     dados.get("nro_dest", ""),
        "xCpl_dest":    dados.get("xCpl_dest", ""),
        "xBairro_dest": dados.get("xBairro_dest", ""),
        "cMun_dest":    dados.get("cMun_dest", ""),
        "xMun_dest":    dados.get("xMun_dest", ""),
        "uf_dest":      dados.get("uf_dest", ""),
        "cep_dest":     _so_numeros(dados.get("cep_dest", "")),
        "email_dest":   dados.get("email_dest", ""),
        "itens":        dados.get("itens", []),
        "inf_adic":     dados.get("inf_adic", ""),
        "v_nf":         float(dados.get("v_nf", 0)),
        "v_desc":       float(dados.get("v_desc", 0)),
        "v_frete":      float(dados.get("v_frete", 0)),
        "modelo":       55,
        "fin_nfe":      dados.get("fin_nfe", "1"),
        "ref_nfe":      _so_numeros(dados.get("ref_nfe", "")),
    }

    nota_id = db.criar_nota(nota_dados)
    return jsonify({"ok": True, "nota_id": nota_id})


@app.route("/admin/notas/<int:nota_id>/emitir", methods=["POST"])
@_requer_login
def admin_emitir_nota(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        return jsonify({"erro": "Nota não encontrada"}), 404
    if nota["status"] == "emitindo":
        return jsonify({"erro": "Já está emitindo"}), 400
    if nota["status"] == "emitido":
        return jsonify({"erro": "Nota já emitida"}), 400

    db.update_nota_status(nota_id, "emitindo")

    def tarefa():
        try:
            import fluxo_nfe_api
            dados_emissao = _montar_dados_emissao(nota)
            modelo = int(nota.get("modelo", 55))
            if modelo == 65:
                resultado = fluxo_nfe_api.emitir_nfce(dados_emissao)
            else:
                resultado = fluxo_nfe_api.emitir_nfe(dados_emissao)
            db.update_nota_emitida(
                nota_id,
                resultado["chave"],
                resultado["n_prot"],
                resultado["xml_path"],
            )
            print(f"[emitir] OK nota={nota_id} chave={resultado['chave']}", flush=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            db.update_nota_status(nota_id, "erro", str(e))
            print(f"[emitir] ERRO nota={nota_id} ERRO: {e}", flush=True)

    threading.Thread(target=tarefa, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/admin/notas/<int:nota_id>/cancelar", methods=["POST"])
@_requer_login
def admin_cancelar_nota(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        return jsonify({"erro": "Nota não encontrada"}), 404
    if nota["status"] != "emitido":
        return jsonify({"erro": "Só é possível cancelar notas emitidas"}), 400

    body = request.get_json(force=True) or {}
    justificativa = body.get("justificativa", "").strip()
    if len(justificativa) < 15:
        return jsonify({"erro": "Justificativa deve ter ao menos 15 caracteres"}), 400

    def tarefa():
        try:
            from fluxo_nfe_api import cancelar_nfe, _pfx_para_pem
            import shutil

            caminho_pfx = _resolver_cert(nota["caminho_certificado"])
            cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
                caminho_pfx, nota["senha_certificado"]
            )
            try:
                resultado = cancelar_nfe(
                    chave=nota["chave"],
                    n_prot=nota["n_prot"],
                    justificativa=justificativa,
                    uf=nota["uf"],
                    cnpj=nota["cnpj_emit"],
                    cert_path=cert_path,
                    key_path=key_path,
                    chave_privada=chave_privada,
                    certificado=certificado,
                )
                if resultado["cStat"] in ("101", "135"):
                    db.update_nota_cancelada(nota_id)
                    print(f"[cancelar] OK nota={nota_id} cancelada", flush=True)
                else:
                    db.update_nota_status(nota_id, "erro",
                        f"Cancelamento recusado [{resultado['cStat']}]: {resultado['xMotivo']}")
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            db.update_nota_status(nota_id, "emitido", f"Erro no cancelamento: {e}")

    threading.Thread(target=tarefa, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/admin/notas/<int:nota_id>/reiniciar", methods=["POST"])
@_requer_login
def admin_reiniciar_nota(nota_id):
    db.update_nota_status(nota_id, "pendente", None)
    return jsonify({"ok": True})


@app.route("/admin/notas/<int:nota_id>/excluir", methods=["POST"])
@_requer_login
def admin_excluir_nota(nota_id):
    db.excluir_nota(nota_id)
    return jsonify({"ok": True})


@app.route("/admin/notas/<int:nota_id>/xml")
@_requer_login
def admin_download_xml(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        abort(404)
    # Serve direto do Postgres (fonte durável) — nunca depende do disco
    # do container, que é efêmero no Railway e some a cada redeploy.
    conteudo = nota.get("xml_conteudo")
    if not conteudo:
        abort(404)
    chave = nota.get("chave") or f"NF{nota_id}"
    return Response(
        conteudo.encode("utf-8"),
        mimetype="application/xml",
        headers={"Content-Disposition": f"attachment; filename=NFe{chave}-procNFe.xml"},
    )


@app.route("/admin/notas/<int:nota_id>/pdf")
@_requer_login
def admin_download_pdf(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        abort(404)
    from danfe import gerar_danfe
    pdf_bytes = gerar_danfe(nota)
    from flask import Response
    chave = nota.get("chave") or f"NF{nota_id}"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"inline; filename=DANFE_{chave}.pdf"},
    )


@app.route("/admin/notas/<int:nota_id>/status")
@_requer_login
def admin_nota_status(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        return jsonify({"erro": "Não encontrada"}), 404
    return jsonify({
        "status":     nota["status"],
        "observacao": nota.get("observacao", ""),
        "chave":      nota.get("chave", ""),
        "n_prot":     nota.get("n_prot", ""),
    })


# ── Clientes ──────────────────────────────────────────────────────

def _validade_certificado(cliente: dict) -> dict:
    """Validade do certificado A1 do emitente, lida do .pfx guardado no
    banco: {"estado": sem|ok|vence|vencido|erro, "data": "dd/mm/aaaa", "dias": n}.
    Certificado vencido/revogado faz a SEFAZ responder 403 nas consultas."""
    if not cliente.get("caminho_certificado"):
        return {"estado": "sem", "texto": "sem certificado"}
    dados = db.get_certificado_bytes(cliente["id"])
    if not dados:
        return {"estado": "erro", "texto": "arquivo não encontrado"}
    try:
        from cryptography.hazmat.primitives.serialization import pkcs12
        _, cert, _ = pkcs12.load_key_and_certificates(
            dados, (cliente.get("senha_certificado") or "").encode() or None)
        fim = getattr(cert, "not_valid_after_utc", None) or \
            cert.not_valid_after.replace(tzinfo=timezone.utc)
    except Exception:
        return {"estado": "erro", "texto": "não abre (senha?)"}
    dias = (fim - datetime.now(timezone.utc)).days
    estado = "vencido" if dias < 0 else ("vence" if dias <= 30 else "ok")
    texto = fim.astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y")
    if estado == "vencido":
        texto = f"vencido em {texto}"
    elif estado == "vence":
        texto = f"vence em {texto} ({dias} d)"
    return {"estado": estado, "texto": texto, "dias": dias}


@app.route("/admin/clientes")
@_requer_login
def admin_clientes():
    clientes = db.listar_clientes()
    validades = {c["id"]: _validade_certificado(c) for c in clientes}
    return render_template("admin/clientes.html", clientes=clientes, validades=validades)


@app.route("/admin/clientes/salvar", methods=["POST"])
@_requer_login
def admin_salvar_cliente():
    cnpj = _so_numeros(request.form.get("cnpj", ""))
    if len(cnpj) != 14:
        return jsonify({"erro": "CNPJ deve ter 14 dígitos."}), 400
    # O formulário não pede mais apelido: a chave interna do emitente (usada
    # por notas, certificado e API) é o próprio CNPJ. Emitentes antigos
    # continuam com a chave que já tinham (vem no campo oculto "id").
    nome = request.form.get("id", "").strip()
    if not nome:
        nome = cnpj
        if db.carregar_cliente(nome):
            return jsonify({"erro": "Já existe um emitente com esse CNPJ — abra o existente na lista para editar."}), 409
    existente = db.carregar_cliente(nome) or {}
    somente_busca = request.form.get("somente_busca") == "1"
    uf = request.form.get("uf", "").upper()
    if somente_busca:
        if not uf:
            return jsonify({"erro": "UF obrigatória (a SEFAZ usa a UF na consulta)."}), 400
        if not request.form.get("razao_social", "").strip():
            return jsonify({"erro": "Razão social obrigatória."}), 400
    # cuf vem de um campo readonly preenchido por JS — se chegar vazio, deriva
    # da UF em vez de estourar 500 (que a tela não mostrava).
    from fluxo_nfe_api import _UF_IBGE
    cuf = _int_ou(request.form.get("cuf"), _UF_IBGE.get(uf, 0))
    dados = {
        "razao_social": request.form.get("razao_social", ""),
        # Nome fantasia não é mais pedido no cadastro; o que já estava salvo
        # é mantido (sai no XML como antes), emitentes novos ficam sem.
        "xFant":        existente.get("xFant", ""),
        "cnpj":         cnpj,
        "ie":           _so_numeros(request.form.get("ie", "")),
        "crt":          _int_ou(request.form.get("crt"), 1),
        "uf":           uf,
        "cuf":          cuf,
        "cep":          _so_numeros(request.form.get("cep", "")),
        "xLgr":         request.form.get("xLgr", ""),
        "nro":          request.form.get("nro", ""),
        "xCpl":         request.form.get("xCpl", ""),
        "xBairro":      request.form.get("xBairro", ""),
        "cMun":         request.form.get("cMun", ""),
        "xMun":         request.form.get("xMun", ""),
        "fone":         _so_numeros(request.form.get("fone", "")),
        "serie":        _int_ou(request.form.get("serie"), 1),
        "caminho_certificado": existente.get("caminho_certificado", ""),
        "senha_certificado":   request.form.get("senha_certificado", "") or existente.get("senha_certificado", ""),
        "id_csc":       request.form.get("id_csc", "") or existente.get("id_csc", "000001"),
        "csc":          request.form.get("csc", "") or existente.get("csc", ""),
        "somente_busca": somente_busca,
    }
    db.salvar_cliente(nome, dados)
    return jsonify({"ok": True, "id": nome})


@app.route("/admin/clientes/<cliente_id>/cert", methods=["POST"])
@_requer_login
def admin_upload_cert(cliente_id):
    arq = request.files.get("cert")
    if not arq or not arq.filename.lower().endswith(".pfx"):
        return jsonify({"erro": "Envie um arquivo .pfx"}), 400
    nome_arquivo = f"{cliente_id}.pfx"
    dados_pfx = arq.read()
    if not dados_pfx:
        return jsonify({"erro": "O arquivo .pfx está vazio."}), 400
    cliente = db.carregar_cliente(cliente_id)
    if not cliente:
        return jsonify({"erro": f"Emitente '{cliente_id}' não encontrado — salve o cadastro antes de enviar o certificado."}), 404
    try:
        db.salvar_certificado_bytes(cliente_id, dados_pfx)
        # Disco é só cache (o Postgres é a fonte da verdade, e _resolver_cert
        # re-materializa) — falha aqui não pode impedir o cadastro.
        try:
            with open(os.path.join(_certs_path(), nome_arquivo), "wb") as f:
                f.write(dados_pfx)
        except OSError as e:
            print(f"[cert] aviso: não gravou {nome_arquivo} em disco: {e}", flush=True)
        cliente["caminho_certificado"] = nome_arquivo
        db.salvar_cliente(cliente_id, cliente)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"erro": f"Falha ao salvar o certificado: {e}"}), 500

    # Confere se o .pfx abre com a senha cadastrada — mesmo carregamento que a
    # emissão usa; se não abrir aqui, não vai abrir na hora de emitir.
    aviso = ""
    try:
        from cryptography.hazmat.primitives.serialization import pkcs12
        senha = (cliente.get("senha_certificado") or "").encode()
        pkcs12.load_key_and_certificates(dados_pfx, senha or None)
    except Exception as e:
        aviso = (f"Certificado salvo, mas NÃO abriu com a senha cadastrada ({e}). "
                 "Confira a senha do certificado e salve o emitente de novo.")
    return jsonify({"ok": True, "arquivo": nome_arquivo, "aviso": aviso})


@app.route("/admin/clientes/<cliente_id>/excluir", methods=["POST"])
@_requer_login
def admin_excluir_cliente(cliente_id):
    db.deletar_cliente(cliente_id)
    return jsonify({"ok": True})



# ── Produtos ──────────────────────────────────────────────────────

@app.route("/admin/produtos")
@_requer_login
def admin_produtos():
    produtos = db.listar_produtos()
    return render_template("admin/produtos.html", produtos=produtos)


@app.route("/admin/produtos/json")
@_requer_login
def admin_produtos_json():
    return jsonify(db.listar_produtos())


@app.route("/admin/produtos/salvar", methods=["POST"])
@_requer_login
def admin_salvar_produto():
    dados = {
        "codigo":    request.form.get("codigo", "").strip(),
        "descricao": request.form.get("descricao", "").strip(),
        "ncm":       _so_numeros(request.form.get("ncm", "")),
        "cfop":      request.form.get("cfop", "5102"),
        "unidade":   request.form.get("unidade", "UN").upper(),
        "preco":     request.form.get("preco", "0").replace(",", "."),
        "orig":      request.form.get("orig", "0"),
        "csosn":     request.form.get("csosn", "102"),
        "cst_icms":  request.form.get("cst_icms", "00"),
        "p_icms":    request.form.get("p_icms", "12").replace(",", "."),
    }
    if not dados["codigo"] or not dados["descricao"]:
        return jsonify({"erro": "Código e descrição obrigatórios"}), 400
    pid = request.form.get("produto_id", "")
    db.salvar_produto(dados, int(pid) if pid else None)
    return jsonify({"ok": True})


@app.route("/admin/produtos/<int:produto_id>/excluir", methods=["POST"])
@_requer_login
def admin_excluir_produto(produto_id):
    db.deletar_produto(produto_id)
    return jsonify({"ok": True})


# ── NFC-e (modelo 65) ────────────────────────────────────────────

@app.route("/admin/nfce/nova", methods=["GET", "POST"])
@_requer_login
def admin_nova_nfce():
    clientes = [c for c in db.listar_clientes() if not c.get("somente_busca")]
    produtos  = db.listar_produtos()

    if request.method == "GET":
        return render_template("admin/nova_nfce.html",
                               clientes=clientes, produtos=produtos)

    dados = request.get_json(force=True) or {}
    cliente_id = dados.get("cliente_id", "")
    cliente    = db.carregar_cliente(cliente_id)
    if not cliente:
        return jsonify({"erro": "Emitente não encontrado"}), 404
    if cliente.get("somente_busca"):
        return jsonify({"erro": ERRO_SOMENTE_BUSCA}), 400

    n_nfe = db.proximo_numero_nfe(cliente_id, modelo=65)

    nota_dados = {
        "cliente_id":   cliente_id,
        "n_nfe":        n_nfe,
        "serie":        int(dados.get("serie", 1)),
        "nat_op":       dados.get("nat_op", "Venda a Consumidor"),
        "tp_nf":        "1",
        "id_dest":      "1",
        "ind_final":    "1",
        "ind_pres":     dados.get("ind_pres", "1"),
        "mod_frete":    "9",
        "tp_pag":       dados.get("tp_pag", "01"),
        "cnpj_dest":    _so_numeros(dados.get("cnpj_dest", "")),
        "cpf_dest":     _so_numeros(dados.get("cpf_dest", "")),
        "xNome_dest":   dados.get("xNome_dest", "CONSUMIDOR NAO IDENTIFICADO"),
        "ie_dest":      "",
        "xLgr_dest":    "", "nro_dest": "", "xCpl_dest": "",
        "xBairro_dest": "", "cMun_dest": "", "xMun_dest": "",
        "uf_dest":      dados.get("uf_dest", ""),
        "cep_dest":     "", "email_dest": "",
        "itens":        dados.get("itens", []),
        "inf_adic":     dados.get("inf_adic", ""),
        "v_nf":         float(dados.get("v_nf", 0)),
        "v_desc":       float(dados.get("v_desc", 0)),
        "v_frete":      0,
        "modelo":       65,
    }

    nota_id = db.criar_nota(nota_dados)
    return jsonify({"ok": True, "nota_id": nota_id})


@app.route("/admin/notas/<int:nota_id>/cupom")
@_requer_login
def admin_download_cupom(nota_id):
    nota = db.get_nota(nota_id)
    if not nota:
        abort(404)
    from danfe_nfce import gerar_cupom
    pdf_bytes = gerar_cupom(nota)
    from flask import Response
    chave = nota.get("chave") or f"NFC{nota_id}"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"inline; filename=Cupom_{chave}.pdf"},
    )


# ── API REST ──────────────────────────────────────────────────────

@app.route("/api/notas", methods=["GET"])
def api_listar_notas():
    key = request.headers.get("X-API-Key") or request.args.get("api_key")
    if not key or key != os.environ.get("API_KEY", ""):
        return jsonify({"erro": "Não autorizado"}), 401
    notas = db.listar_notas(
        cliente_id=request.args.get("cliente_id"),
        status=request.args.get("status"),
    )
    return jsonify(notas)


# ── Helpers ───────────────────────────────────────────────────────

def _resolver_cert(caminho: str) -> str:
    if os.path.isabs(caminho) and os.path.isfile(caminho):
        return caminho
    base = _certs_path()
    candidato = os.path.join(base, os.path.basename(caminho))
    if not os.path.isfile(candidato):
        # Disco do container é efêmero (Railway) — se o .pfx sumiu num
        # redeploy, re-materializa a partir do Postgres (persistente).
        cliente_id = os.path.splitext(os.path.basename(caminho))[0]
        dados = db.get_certificado_bytes(cliente_id)
        if dados:
            os.makedirs(base, exist_ok=True)
            with open(candidato, "wb") as f:
                f.write(dados)
    return candidato if os.path.isfile(candidato) else caminho


def _montar_dados_emissao(nota: dict) -> dict:
    """Combina dados da nota + dados do emitente (cliente) para emitir_nfe."""
    return {
        # Certificado
        "caminho_certificado": _resolver_cert(nota.get("caminho_certificado", "")),
        "senha_certificado":   nota.get("senha_certificado", ""),

        # Emitente
        "uf":              nota.get("uf", ""),
        "cnpj_emitente":   nota.get("cnpj_emit", ""),
        "ie_emitente":     nota.get("ie", ""),
        "xNome_emitente":  nota.get("razao_social", ""),
        "xFant_emitente":  nota.get("xFant", ""),
        "crt":             int(nota.get("crt", 1)),
        "xLgr_emitente":   nota.get("xLgr", ""),
        "nro_emitente":    nota.get("nro", ""),
        "xCpl_emitente":   nota.get("xCpl", ""),
        "xBairro_emitente":nota.get("xBairro", ""),
        "cMun_emitente":   nota.get("cMun", ""),
        "xMun_emitente":   nota.get("xMun", ""),
        "cep_emitente":    nota.get("cep", ""),
        "fone_emitente":   nota.get("fone", ""),

        # Identificação
        "serie":    int(nota.get("serie", 1)),
        "nnf":      int(nota.get("n_nfe", 1)),
        "nat_op":   nota.get("nat_op", "Venda"),
        "tp_nf":    nota.get("tp_nf", "1"),
        "id_dest":  nota.get("id_dest", "1"),
        "ind_final":nota.get("ind_final", "0"),
        "ind_pres": nota.get("ind_pres", "1"),
        "mod_frete":nota.get("mod_frete", "9"),
        "tp_pag":   nota.get("tp_pag", "01"),
        "fin_nfe":  nota.get("fin_nfe", "1"),
        "ref_nfe":  nota.get("ref_nfe", ""),

        # Destinatário
        "cnpj_destinatario":    nota.get("cnpj_dest", ""),
        "cpf_destinatario":     nota.get("cpf_dest", ""),
        "xNome_destinatario":   nota.get("xNome_dest", ""),
        "ie_destinatario":      nota.get("ie_dest", ""),
        "xLgr_destinatario":    nota.get("xLgr_dest", ""),
        "nro_destinatario":     nota.get("nro_dest", ""),
        "xCpl_destinatario":    nota.get("xCpl_dest", ""),
        "xBairro_destinatario": nota.get("xBairro_dest", ""),
        "cMun_destinatario":    nota.get("cMun_dest", ""),
        "xMun_destinatario":    nota.get("xMun_dest", ""),
        "uf_destinatario":      nota.get("uf_dest", ""),
        "cep_destinatario":     nota.get("cep_dest", ""),
        "email_destinatario":   nota.get("email_dest", ""),

        # Itens
        "itens": nota.get("itens", []),

        # Totais
        "vNF":    float(nota.get("v_nf", 0)),
        "vDesc":  str(nota.get("v_desc", "0.00")),
        "vFrete": str(nota.get("v_frete", "0.00")),

        # Info adicional
        "inf_adic": nota.get("inf_adic", ""),

        # Modelo
        "modelo": int(nota.get("modelo", 55)),

        # NFC-e: CSC (Código de Segurança do Contribuinte) cadastrado na SEFAZ
        "id_csc": nota.get("id_csc", "000001"),
        "csc":    nota.get("csc", ""),
    }


@app.route("/health")
def health():
    return {"status": "ok"}, 200


# ── SPED Fiscal ───────────────────────────────────────────────────────────────

@app.route("/admin/sped", methods=["GET", "POST"])
@_requer_login
def sped_fiscal():
    clientes = db.listar_clientes()
    hoje = datetime.now()

    if request.method == "POST":
        cliente_id = request.form.get("cliente_id", "")
        ano  = int(request.form.get("ano",  hoje.year))
        mes  = int(request.form.get("mes",  hoje.month))

        cliente = next((c for c in clientes if str(c["id"]) == str(cliente_id)), None)
        if not cliente:
            return render_template("admin/sped.html", clientes=clientes,
                                   erro="Emitente não encontrado.", hoje=hoje)

        notas = db.listar_notas(cliente_id=cliente_id)
        # filtra pelo mês/ano e deserializa itens
        notas_mes = []
        for n in notas:
            # mês pelo dia de EMISSÃO em Brasília — criado_em é UTC e jogava
            # nota emitida depois das 21h do último dia pro mês seguinte.
            d_emi = db.data_emissao_nota(n)
            if d_emi and (d_emi.year, d_emi.month) == (ano, mes):
                n["data_emissao"] = d_emi
                if isinstance(n.get("itens"), str):
                    try:
                        n["itens"] = json.loads(n["itens"])
                    except Exception:
                        n["itens"] = []
                notas_mes.append(n)

        from sped_fiscal import gerar_efd
        txt = gerar_efd(cliente, notas_mes, ano=ano, mes=mes)

        nome_arq = f"EFD_{_so_numeros(cliente.get('cnpj',''))}_{ano}{mes:02d}.txt"
        from io import BytesIO
        return send_file(
            BytesIO(txt),
            mimetype="text/plain",
            as_attachment=True,
            download_name=nome_arq,
        )

    return render_template("admin/sped.html", clientes=clientes, hoje=hoje)


# ── Inutilização de Numeração ──────────────────────────────────────────────

@app.route("/admin/inutilizar", methods=["GET", "POST"])
@_requer_login
def inutilizar_numeracao():
    clientes = db.listar_clientes()
    hoje = datetime.now()

    if request.method == "GET":
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje)

    cliente_id = request.form.get("cliente_id", "")
    modelo     = int(request.form.get("modelo", 55))
    serie      = int(request.form.get("serie", 1))
    ano        = int(request.form.get("ano", hoje.year))
    nnf_ini    = int(request.form.get("nnf_ini", 0))
    nnf_fin    = int(request.form.get("nnf_fin", nnf_ini))
    justificativa = request.form.get("justificativa", "").strip()

    cliente = next((c for c in clientes if str(c["id"]) == str(cliente_id)), None)
    if not cliente:
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                               erro="Emitente não encontrado.")
    if len(justificativa) < 15:
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                               erro="Justificativa deve ter ao menos 15 caracteres.")
    if nnf_fin < nnf_ini:
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                               erro="Número final não pode ser menor que o inicial.")
    if not cliente.get("caminho_certificado"):
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                               erro="Emitente sem certificado digital cadastrado.")

    from fluxo_nfe_api import inutilizar_numeracao as _inutilizar, _pfx_para_pem
    import shutil

    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
        caminho_pfx, cliente.get("senha_certificado", "")
    )
    try:
        resultado = _inutilizar(
            uf=cliente["uf"], cnpj=cliente["cnpj"], ano=ano, modelo=modelo,
            serie=serie, nnf_ini=nnf_ini, nnf_fin=nnf_fin,
            justificativa=justificativa,
            cert_path=cert_path, key_path=key_path,
            chave_privada=chave_privada, certificado=certificado,
        )
    except Exception as e:
        return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                               erro=f"Erro ao inutilizar: {e}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    sucesso = resultado.get("cStat") == "102"
    # 563 = já existe inutilização dessa mesma faixa: a baixa está feita na
    # SEFAZ, então também atualiza as notas locais (caso de quem inutilizou
    # antes desta rotina atualizar a lista).
    notas_atualizadas = 0
    if resultado.get("cStat") in ("102", "563"):
        notas_atualizadas = db.marcar_notas_inutilizadas(
            cliente_id, modelo, serie, nnf_ini, nnf_fin, justificativa)
    return render_template("admin/inutilizar.html", clientes=clientes, hoje=hoje,
                           resultado=resultado, sucesso=sucesso,
                           notas_atualizadas=notas_atualizadas,
                           form=request.form)


# ── Distribuição DFe (buscar notas de um CNPJ direto na SEFAZ) ────────────
#
# "Sincronizar" roda em background (mesmo padrão de admin_emitir_nota) — pra
# um cliente com histórico grande, puxar tudo pode levar de minutos a horas
# (centenas de chamadas em sequência, respeitando o espaçamento pedido pela
# SEFAZ). Documentos vão sendo persistidos em dfe_documentos conforme chegam,
# então sobrevivem a reload de página e a interrupções (retomar é só clicar
# "Sincronizar" de novo — o cursor de NSU já continua de onde parou).

def _manifestar_chave(cnpj: str, chave: str, cert_path: str, key_path: str,
                      chave_privada, certificado, tp_evento: str = "210210") -> tuple:
    """Manda a Ciência da Operação de uma nota e devolve (ok, motivo).
    135 = evento registrado; 573 = duplicidade de evento, ou seja, a Ciência
    JÁ foi registrada antes (ex: antes de um "Ressincronizar do zero", que
    zera o marcador local, ou por outro sistema) — os dois liberam o XML.
    Qualquer outra coisa (rejeição da SEFAZ ou exceção) volta como motivo
    legível, que é gravado na nota pra aparecer na tela."""
    from fluxo_nfe_api import manifestar_destinatario
    try:
        res = manifestar_destinatario(
            chave=chave, cnpj=cnpj, cert_path=cert_path, key_path=key_path,
            chave_privada=chave_privada, certificado=certificado,
            tp_evento=tp_evento,
        )
    except Exception as e:
        motivo = f"erro ao enviar: {e}"
        print(f"[manifestacao] {chave} falhou: {motivo}", flush=True)
        return False, motivo
    if res.get("cStat") in ("135", "573"):
        return True, ""
    motivo = f"[{res.get('cStat')}] {res.get('xMotivo', '')}".strip()
    print(f"[manifestacao] {chave} NÃO registrada: {motivo}", flush=True)
    return False, motivo


def _sincronizar_dfe_tarefa(cliente_id: str, cnpj: str, uf: str,
                            cert_path: str, key_path: str,
                            chave_privada, certificado, tmp_dir: str):
    from fluxo_nfe_api import distribuir_dfe, manifestar_destinatario, _parse_resumo_nfe, _parse_resumo_evento
    import shutil, time

    def _retentar_manifestacoes_pendentes():
        """Tenta de novo a manifestação de qualquer nota que ficou como
        resumo/destinatário sem manifestar — seja porque a tentativa
        automática falhou numa rodada anterior, seja desta mesma rodada.
        Roda em toda sincronização, sem precisar zerar o NSU."""
        pendentes = db.listar_dfe_pendentes_manifestacao(cliente_id)
        for chave in pendentes:
            ok, motivo = _manifestar_chave(cnpj, chave, cert_path, key_path,
                                           chave_privada, certificado)
            if ok:
                db.marcar_dfe_manifestado(cliente_id, chave)
            else:
                db.registrar_erro_manifestacao(cliente_id, chave, motivo)
            time.sleep(0.5)
        if pendentes:
            print(f"[distribuicao] {cliente_id} manifestação retentada em {len(pendentes)} nota(s)", flush=True)

    total = 0
    try:
        while True:
            ult_nsu = db.get_ultimo_nsu_dfe(cliente_id)
            resultado = distribuir_dfe(cnpj, uf, ult_nsu, cert_path, key_path)

            if resultado["cStat"] not in ("137", "138"):
                _retentar_manifestacoes_pendentes()
                db.definir_status_sync_dfe(cliente_id, "limite_sefaz", total,
                                           f"[{resultado['cStat']}] {resultado['xMotivo']}")
                print(f"[distribuicao] {cliente_id} pausado: {resultado['cStat']} {resultado['xMotivo']}", flush=True)
                return

            for doc in resultado["documentos"]:
                item = {"nsu": doc["nsu"], "tipo": doc["tipo"]}
                if doc["tipo"] in ("resumo", "completa"):
                    item.update(_parse_resumo_nfe(doc["xml"], cnpj))
                elif doc["tipo"] in ("evento_resumo", "evento_completo"):
                    item.update(_parse_resumo_evento(doc["xml"]))
                if doc["tipo"] == "completa":
                    item["xml_conteudo"] = doc["xml"].decode("utf-8", errors="replace")

                if item["tipo"] == "resumo" and item.get("papel") == "destinatario" and item.get("chave"):
                    item["manifestado"], item["manifest_erro"] = _manifestar_chave(
                        cnpj, item["chave"], cert_path, key_path,
                        chave_privada, certificado)
                    time.sleep(0.5)

                db.salvar_dfe_documento(cliente_id, item)
                total += 1

            db.salvar_ultimo_nsu_dfe(cliente_id, resultado["ultNSU"])
            db.definir_status_sync_dfe(cliente_id, "rodando", total)
            print(f"[distribuicao] {cliente_id} processados={total} "
                  f"NSU={resultado['ultNSU']}/{resultado['maxNSU']}", flush=True)

            if not resultado["tem_mais"]:
                _retentar_manifestacoes_pendentes()
                db.definir_status_sync_dfe(cliente_id, "concluido", total)
                return
            time.sleep(2)  # espaçamento recomendado pela SEFAZ entre chamadas
    except Exception as e:
        import traceback
        traceback.print_exc()
        db.definir_status_sync_dfe(cliente_id, "erro", total, str(e))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.route("/admin/distribuicao")
@_requer_login
def admin_distribuicao():
    import base64
    clientes = db.listar_clientes()
    cliente_id = request.args.get("cliente_id", "")
    limit = 200
    offset = max(0, int(request.args.get("offset", 0) or 0))
    if cliente_id:
        documentos, total_documentos = db.listar_dfe_documentos(cliente_id, limit=limit, offset=offset)
    else:
        documentos, total_documentos = [], 0
    for d in documentos:
        if d.get("xml_conteudo"):
            d["xml_base64"] = base64.b64encode(d["xml_conteudo"].encode("utf-8")).decode("ascii")
    status_sync = db.get_status_sync_dfe(cliente_id) if cliente_id else None
    return render_template("admin/distribuicao.html", clientes=clientes,
                           cliente_id=cliente_id, documentos=documentos,
                           status_sync=status_sync, offset=offset, limit=limit,
                           total_documentos=total_documentos)


@app.route("/admin/distribuicao/status")
@_requer_login
def admin_distribuicao_status():
    cliente_id = request.args.get("cliente_id", "")
    return jsonify(db.get_status_sync_dfe(cliente_id))


@app.route("/admin/distribuicao/sincronizar", methods=["POST"])
@_requer_login
def admin_distribuicao_sincronizar():
    cliente_id = request.form.get("cliente_id", "")
    cliente = db.carregar_cliente(cliente_id)
    if not cliente:
        return jsonify({"erro": "Emitente não encontrado."}), 404
    if not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente sem certificado digital cadastrado."}), 400

    status_atual = db.get_status_sync_dfe(cliente_id)
    if _sync_em_andamento(status_atual):
        return jsonify({"erro": "Já tem uma sincronização em andamento."}), 400

    from fluxo_nfe_api import _pfx_para_pem
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    db.definir_status_sync_dfe(cliente_id, "rodando", 0)
    threading.Thread(
        target=_sincronizar_dfe_tarefa,
        args=(cliente_id, cliente["cnpj"], cliente["uf"], cert_path, key_path,
              chave_privada, certificado, tmp_dir),
        daemon=True,
    ).start()
    return jsonify({"ok": True})


@app.route("/admin/distribuicao/resetar", methods=["POST"])
@_requer_login
def admin_distribuicao_resetar():
    cliente_id = request.form.get("cliente_id", "")
    db.salvar_ultimo_nsu_dfe(cliente_id, 0)
    db.apagar_dfe_documentos(cliente_id)
    db.definir_status_sync_dfe(cliente_id, "parado", 0)
    return jsonify({"ok": True})


@app.route("/admin/distribuicao/manifestar", methods=["POST"])
@_requer_login
def admin_distribuicao_manifestar():
    cliente_id = request.form.get("cliente_id", "")
    chave = request.form.get("chave", "").strip()
    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400

    from fluxo_nfe_api import manifestar_destinatario, _pfx_para_pem
    import shutil
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        ok, motivo = _manifestar_chave(cliente["cnpj"], chave, cert_path, key_path,
                                       chave_privada, certificado)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not ok:
        db.registrar_erro_manifestacao(cliente_id, chave, motivo)
        return jsonify({"erro": motivo}), 502
    db.marcar_dfe_manifestado(cliente_id, chave)
    return jsonify({"ok": True})


@app.route("/admin/distribuicao/confirmar-operacao", methods=["POST"])
@_requer_login
def admin_distribuicao_confirmar_operacao():
    """Confirmação da Operação (210200) de UMA nota — pra quando a Ciência
    expirou (cStat 596, prazo de 10 dias). Diferente da Ciência, afirma que a
    operação aconteceu: é um compromisso do cliente, por isso só roda por
    clique manual (nunca automático) e o front pede confirmação explícita.
    Se a SEFAZ recusar, NÃO sobrescreve o motivo gravado da Ciência (senão a
    nota voltaria pro fluxo automático de Ciência e perderia este botão)."""
    cliente_id = request.form.get("cliente_id", "")
    chave = request.form.get("chave", "").strip()
    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400
    if len(_so_numeros(chave)) != 44:
        return jsonify({"erro": "Chave de acesso inválida."}), 400

    from fluxo_nfe_api import _pfx_para_pem
    import shutil
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            _resolver_cert(cliente["caminho_certificado"]), cliente.get("senha_certificado", ""))
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        ok, motivo = _manifestar_chave(cliente["cnpj"], chave, cert_path, key_path,
                                       chave_privada, certificado, tp_evento="210200")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if not ok:
        return jsonify({"erro": motivo}), 502
    db.marcar_dfe_manifestado(cliente_id, chave)
    return jsonify({"ok": True})


@app.route("/admin/distribuicao/manifestar-pendentes", methods=["POST"])
@_requer_login
def admin_distribuicao_manifestar_pendentes():
    """Manifesta as notas pendentes na hora (sem consultar a fila de NSU da
    SEFAZ, então não gasta cota de distribuição). Faz um lote por clique pra
    caber no tempo de resposta e devolve o motivo das que falharem."""
    LOTE = 30
    cliente_id = request.form.get("cliente_id", "")
    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400
    if _sync_em_andamento(db.get_status_sync_dfe(cliente_id)):
        return jsonify({"erro": "Tem uma sincronização em andamento — espere terminar."}), 409

    from fluxo_nfe_api import _pfx_para_pem
    import shutil, time
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            _resolver_cert(cliente["caminho_certificado"]), cliente.get("senha_certificado", ""))
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400

    pendentes = db.listar_dfe_pendentes_manifestacao(cliente_id)
    manifestadas, falhas, primeiro_erro = 0, 0, ""
    try:
        for chave in pendentes[:LOTE]:
            ok, motivo = _manifestar_chave(cliente["cnpj"], chave, cert_path, key_path,
                                           chave_privada, certificado)
            if ok:
                db.marcar_dfe_manifestado(cliente_id, chave)
                manifestadas += 1
            else:
                db.registrar_erro_manifestacao(cliente_id, chave, motivo)
                falhas += 1
                primeiro_erro = primeiro_erro or motivo
            time.sleep(0.4)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return jsonify({"ok": True, "tentadas": min(len(pendentes), LOTE),
                    "manifestadas": manifestadas, "falhas": falhas,
                    "restantes": max(len(pendentes) - LOTE, 0),
                    "primeiro_erro": primeiro_erro})


@app.route("/admin/distribuicao/verificar-chave", methods=["POST"])
@_requer_login
def admin_distribuicao_verificar_chave():
    """Consulta direto na SEFAZ (sem depender do NSU/histórico já salvo) se
    uma chave específica está na caixa de distribuição desse CNPJ — útil pra
    diagnosticar nota autorizada que não aparece na sincronização normal."""
    cliente_id = request.form.get("cliente_id", "")
    chave = request.form.get("chave", "").strip()
    if not chave or len(_so_numeros(chave)) != 44:
        return jsonify({"erro": "Chave de acesso inválida (precisa ter 44 dígitos)."}), 400

    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400

    from fluxo_nfe_api import consultar_dfe_por_chave, _parse_resumo_nfe, _parse_resumo_evento, _pfx_para_pem
    import shutil
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        resultado = consultar_dfe_por_chave(chave, cliente["cnpj"], cliente["uf"], cert_path, key_path)
    except Exception as e:
        return jsonify({"erro": str(e)}), 502
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    docs = []
    for doc in resultado["documentos"]:
        item = {"tipo": doc["tipo"], "schema": doc["schema"], "nsu": doc["nsu"]}
        if doc["tipo"] in ("resumo", "completa"):
            item.update(_parse_resumo_nfe(doc["xml"], cliente["cnpj"]))
        elif doc["tipo"] in ("evento_resumo", "evento_completo"):
            item.update(_parse_resumo_evento(doc["xml"]))
        docs.append(item)

    return jsonify({
        "ok": True, "cStat": resultado["cStat"], "xMotivo": resultado["xMotivo"],
        "documentos": docs, "cursor_nsu": db.get_ultimo_nsu_dfe(cliente_id),
        "cnpj_consultado": cliente["cnpj"], "razao_social_consultada": cliente.get("razao_social", ""),
        "ja_salva": db.existe_dfe_chave(cliente_id, chave),
    })


@app.route("/admin/distribuicao/importar-chave", methods=["POST"])
@_requer_login
def admin_distribuicao_importar_chave():
    """Salva na lista uma nota achada via 'Verificar chave' mas que o feed
    de NSU normal não trouxe (inconsistência do lado da SEFAZ entre o
    consChNFe e o distNSU). Como não veio pelo feed, não tem um NSU real
    pra usar como identificador — usa um NSU sintético (negativo,
    derivado da própria chave) só pra ter uma chave primária estável e
    não colidir com NSUs reais da SEFAZ (sempre positivos)."""
    import hashlib
    cliente_id = request.form.get("cliente_id", "")
    chave = request.form.get("chave", "").strip()
    if not chave or len(_so_numeros(chave)) != 44:
        return jsonify({"erro": "Chave de acesso inválida (precisa ter 44 dígitos)."}), 400

    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400

    from fluxo_nfe_api import consultar_dfe_por_chave, manifestar_destinatario, _parse_resumo_nfe, _pfx_para_pem
    import shutil
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        resultado = consultar_dfe_por_chave(chave, cliente["cnpj"], cliente["uf"], cert_path, key_path)
        doc = next((d for d in resultado["documentos"] if d["tipo"] in ("resumo", "completa")), None)
        if not doc:
            return jsonify({"erro": f"SEFAZ não retornou essa nota agora [{resultado['cStat']}] {resultado['xMotivo']}."}), 404

        nsu_sintetico = -int(hashlib.sha1(chave.encode()).hexdigest()[:12], 16)
        item = {"nsu": nsu_sintetico, "tipo": doc["tipo"]}
        item.update(_parse_resumo_nfe(doc["xml"], cliente["cnpj"]))
        if doc["tipo"] == "completa":
            item["xml_conteudo"] = doc["xml"].decode("utf-8", errors="replace")

        if item["tipo"] == "resumo" and item.get("papel") == "destinatario" and item.get("chave"):
            item["manifestado"], item["manifest_erro"] = _manifestar_chave(
                cliente["cnpj"], item["chave"], cert_path, key_path,
                chave_privada, certificado)

        db.salvar_dfe_documento(cliente_id, item)
    except Exception as e:
        return jsonify({"erro": str(e)}), 502
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return jsonify({"ok": True})


@app.route("/admin/distribuicao/verificar-nsu", methods=["POST"])
@_requer_login
def admin_distribuicao_verificar_nsu():
    """Consulta um NSU específico direto na SEFAZ (modo consNSU) e salva o
    que vier — tanto pra investigar 'gaps' na fila (sem precisar já saber
    a chave) quanto pra reprocessar um NSU já salvo com um parser mais
    novo (ex: eventos que ficaram em branco antes do parse de resEvento)."""
    cliente_id = request.form.get("cliente_id", "")
    nsu_raw = request.form.get("nsu", "").strip()
    if not nsu_raw.isdigit():
        return jsonify({"erro": "NSU precisa ser um número."}), 400
    nsu = int(nsu_raw)

    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400

    from fluxo_nfe_api import (consultar_dfe_por_nsu, manifestar_destinatario,
                               _parse_resumo_nfe, _parse_resumo_evento, _pfx_para_pem)
    import shutil
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        resultado = consultar_dfe_por_nsu(nsu, cliente["cnpj"], cliente["uf"], cert_path, key_path)
        doc = next(iter(resultado["documentos"]), None)
        if not doc:
            return jsonify({
                "ok": True, "encontrado": False,
                "cStat": resultado["cStat"], "xMotivo": resultado["xMotivo"],
            })

        item = {"nsu": nsu, "tipo": doc["tipo"]}
        if doc["tipo"] in ("resumo", "completa"):
            item.update(_parse_resumo_nfe(doc["xml"], cliente["cnpj"]))
        elif doc["tipo"] in ("evento_resumo", "evento_completo"):
            item.update(_parse_resumo_evento(doc["xml"]))
        if doc["tipo"] == "completa":
            item["xml_conteudo"] = doc["xml"].decode("utf-8", errors="replace")

        if item["tipo"] == "resumo" and item.get("papel") == "destinatario" and item.get("chave"):
            item["manifestado"], item["manifest_erro"] = _manifestar_chave(
                cliente["cnpj"], item["chave"], cert_path, key_path,
                chave_privada, certificado)

        db.salvar_dfe_documento(cliente_id, item)
    except Exception as e:
        return jsonify({"erro": str(e)}), 502
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return jsonify({
        "ok": True, "encontrado": True, "tipo": item["tipo"],
        "chave": item.get("chave", ""), "descricao": item.get("xNome_emit", ""),
    })


@app.route("/admin/distribuicao/baixar-lote")
@_requer_login
def admin_distribuicao_baixar_lote():
    """ZIP com os XMLs completos já sincronizados desse emitente."""
    import io, zipfile
    cliente_id = request.args.get("cliente_id", "")
    papel = request.args.get("papel") or None
    linhas = db.xmls_dfe_documentos(cliente_id, papel=papel)
    if not linhas:
        return "Nenhum XML completo sincronizado ainda pra esse emitente/filtro.", 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for chave, xml_conteudo in linhas:
            zf.writestr(f"NFe{chave}.xml", xml_conteudo or "")
    buf.seek(0)
    nome_arquivo = f"notas_{cliente_id}{('_' + papel) if papel else ''}.zip"
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'})


def _sincronizar_cte_tarefa(cliente_id: str, cnpj: str, uf: str,
                            cert_path: str, key_path: str, tmp_dir: str):
    """Mesma lógica de `_sincronizar_dfe_tarefa` (NF-e), sem o passo de
    manifestação — CT-e não tem esse mecanismo."""
    from fluxo_nfe_api import distribuir_cte, _parse_resumo_cte, _parse_resumo_evento_cte
    import shutil, time

    total = 0
    try:
        while True:
            ult_nsu = db.get_ultimo_nsu_cte(cliente_id)
            resultado = distribuir_cte(cnpj, uf, ult_nsu, cert_path, key_path)

            if resultado["cStat"] not in ("137", "138"):
                db.definir_status_sync_cte(cliente_id, "limite_sefaz", total,
                                           f"[{resultado['cStat']}] {resultado['xMotivo']}")
                print(f"[cte] {cliente_id} pausado: {resultado['cStat']} {resultado['xMotivo']}", flush=True)
                return

            for doc in resultado["documentos"]:
                item = {"nsu": doc["nsu"], "tipo": doc["tipo"]}
                if doc["tipo"] in ("resumo", "completa"):
                    item.update(_parse_resumo_cte(doc["xml"], cnpj))
                elif doc["tipo"] in ("evento_resumo", "evento_completo"):
                    item.update(_parse_resumo_evento_cte(doc["xml"]))
                if doc["tipo"] == "completa":
                    item["xml_conteudo"] = doc["xml"].decode("utf-8", errors="replace")

                db.salvar_cte_documento(cliente_id, item)
                total += 1

            db.salvar_ultimo_nsu_cte(cliente_id, resultado["ultNSU"])
            db.definir_status_sync_cte(cliente_id, "rodando", total)
            print(f"[cte] {cliente_id} processados={total} "
                  f"NSU={resultado['ultNSU']}/{resultado['maxNSU']}", flush=True)

            if not resultado["tem_mais"]:
                db.definir_status_sync_cte(cliente_id, "concluido", total)
                return
            time.sleep(2)
    except Exception as e:
        import traceback
        traceback.print_exc()
        db.definir_status_sync_cte(cliente_id, "erro", total, str(e))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.route("/admin/distribuicao-cte")
@_requer_login
def admin_distribuicao_cte():
    import base64
    clientes = db.listar_clientes()
    cliente_id = request.args.get("cliente_id", "")
    limit = 200
    offset = max(0, int(request.args.get("offset", 0) or 0))
    if cliente_id:
        documentos, total_documentos = db.listar_cte_documentos(cliente_id, limit=limit, offset=offset)
    else:
        documentos, total_documentos = [], 0
    for d in documentos:
        if d.get("xml_conteudo"):
            d["xml_base64"] = base64.b64encode(d["xml_conteudo"].encode("utf-8")).decode("ascii")
    status_sync = db.get_status_sync_cte(cliente_id) if cliente_id else None
    return render_template("admin/distribuicao_cte.html", clientes=clientes,
                           cliente_id=cliente_id, documentos=documentos,
                           status_sync=status_sync, offset=offset, limit=limit,
                           total_documentos=total_documentos)


@app.route("/admin/distribuicao-cte/status")
@_requer_login
def admin_distribuicao_cte_status():
    cliente_id = request.args.get("cliente_id", "")
    return jsonify(db.get_status_sync_cte(cliente_id))


@app.route("/admin/distribuicao-cte/sincronizar", methods=["POST"])
@_requer_login
def admin_distribuicao_cte_sincronizar():
    cliente_id = request.form.get("cliente_id", "")
    cliente = db.carregar_cliente(cliente_id)
    if not cliente:
        return jsonify({"erro": "Emitente não encontrado."}), 404
    if not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente sem certificado digital cadastrado."}), 400

    status_atual = db.get_status_sync_cte(cliente_id)
    if _sync_em_andamento(status_atual):
        return jsonify({"erro": "Já tem uma sincronização em andamento."}), 400

    from fluxo_nfe_api import _pfx_para_pem
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    db.definir_status_sync_cte(cliente_id, "rodando", 0)
    threading.Thread(
        target=_sincronizar_cte_tarefa,
        args=(cliente_id, cliente["cnpj"], cliente["uf"], cert_path, key_path, tmp_dir),
        daemon=True,
    ).start()
    return jsonify({"ok": True})


@app.route("/admin/distribuicao-cte/resetar", methods=["POST"])
@_requer_login
def admin_distribuicao_cte_resetar():
    cliente_id = request.form.get("cliente_id", "")
    db.salvar_ultimo_nsu_cte(cliente_id, 0)
    db.apagar_cte_documentos(cliente_id)
    db.definir_status_sync_cte(cliente_id, "parado", 0)
    return jsonify({"ok": True})


@app.route("/admin/distribuicao-cte/verificar-nsu", methods=["POST"])
@_requer_login
def admin_distribuicao_cte_verificar_nsu():
    cliente_id = request.form.get("cliente_id", "")
    nsu_raw = request.form.get("nsu", "").strip()
    if not nsu_raw.isdigit():
        return jsonify({"erro": "NSU precisa ser um número."}), 400
    nsu = int(nsu_raw)

    cliente = db.carregar_cliente(cliente_id)
    if not cliente or not cliente.get("caminho_certificado"):
        return jsonify({"erro": "Emitente não encontrado ou sem certificado."}), 400

    from fluxo_nfe_api import consultar_cte_por_nsu, _parse_resumo_cte, _parse_resumo_evento_cte, _pfx_para_pem
    import shutil
    caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
    try:
        cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(
            caminho_pfx, cliente.get("senha_certificado", "")
        )
    except Exception as e:
        return jsonify({"erro": f"Não foi possível abrir o certificado: {e}"}), 400
    try:
        resultado = consultar_cte_por_nsu(nsu, cliente["cnpj"], cliente["uf"], cert_path, key_path)
        doc = next(iter(resultado["documentos"]), None)
        if not doc:
            return jsonify({
                "ok": True, "encontrado": False,
                "cStat": resultado["cStat"], "xMotivo": resultado["xMotivo"],
            })

        item = {"nsu": nsu, "tipo": doc["tipo"]}
        if doc["tipo"] in ("resumo", "completa"):
            item.update(_parse_resumo_cte(doc["xml"], cliente["cnpj"]))
        elif doc["tipo"] in ("evento_resumo", "evento_completo"):
            item.update(_parse_resumo_evento_cte(doc["xml"]))
        if doc["tipo"] == "completa":
            item["xml_conteudo"] = doc["xml"].decode("utf-8", errors="replace")

        db.salvar_cte_documento(cliente_id, item)
    except Exception as e:
        return jsonify({"erro": str(e)}), 502
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return jsonify({
        "ok": True, "encontrado": True, "tipo": item["tipo"],
        "chave": item.get("chave", ""), "descricao": item.get("xNome_emit", ""),
    })


@app.route("/admin/distribuicao-cte/baixar-lote")
@_requer_login
def admin_distribuicao_cte_baixar_lote():
    """ZIP com os CT-e completos já sincronizados desse emitente."""
    import io, zipfile
    cliente_id = request.args.get("cliente_id", "")
    papel = request.args.get("papel") or None
    linhas = db.xmls_cte_documentos(cliente_id, papel=papel)
    if not linhas:
        return "Nenhum XML completo sincronizado ainda pra esse emitente/filtro.", 404
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for chave, xml_conteudo in linhas:
            zf.writestr(f"CTe{chave}.xml", xml_conteudo or "")
    buf.seek(0)
    nome_arquivo = f"ctes_{cliente_id}{('_' + papel) if papel else ''}.zip"
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'})


# ─── Agendador: sincroniza Distribuição DFe (NF-e e CT-e) de todos os
# clientes automaticamente, 3x/dia (08h, 12h, 16h — horário de Brasília) ───

def _sync_em_andamento(status_info: dict) -> bool:
    """'rodando' de verdade, e não um resto de rodada interrompida: a
    sincronização vive numa thread do servidor, então um deploy/reinício
    deixa o status preso em 'rodando' e bloquearia todas as próximas. Uma
    rodada viva atualiza o status a cada lote, então 30 min sem mexer
    significa que morreu."""
    if status_info.get("status") != "rodando":
        return False
    atualizado_em = status_info.get("atualizado_em")
    if isinstance(atualizado_em, str):
        try:
            atualizado_em = datetime.fromisoformat(atualizado_em)
        except ValueError:
            atualizado_em = None
    if atualizado_em and (datetime.now() - atualizado_em) > timedelta(minutes=30):
        return False
    return True


def _pode_sincronizar_agora(status_info: dict) -> bool:
    """Evita disparar duas sincronizações simultâneas pro mesmo cliente, e
    evita reinsistir num cliente que a SEFAZ acabou de pausar por limite —
    insistir cedo demais reinicia o prazo de espera de 1h (já vivido nesse
    projeto), então o agendador espera pelo menos 65min antes de tentar de
    novo esse cliente."""
    status = status_info.get("status")
    if _sync_em_andamento(status_info):
        return False
    if status == "limite_sefaz":
        atualizado_em = status_info.get("atualizado_em")
        if isinstance(atualizado_em, str):
            try:
                atualizado_em = datetime.fromisoformat(atualizado_em)
            except ValueError:
                atualizado_em = None
        if atualizado_em and (datetime.now() - atualizado_em) < timedelta(minutes=65):
            return False
    return True


def _ja_atendido_na_rodada(status_info: dict, desde) -> bool:
    """Esse serviço desse cliente já foi resolvido (concluído, erro ou pausa da
    SEFAZ) depois que a rodada começou — ao retomar uma rodada interrompida,
    não refaz (refazer logo depois bate no limite de consumo da SEFAZ)."""
    if not desde or status_info.get("status") not in ("concluido", "erro", "limite_sefaz"):
        return False

    def _dt(v):
        return datetime.fromisoformat(v) if isinstance(v, str) else v

    try:
        at, ini = _dt(status_info.get("atualizado_em")), _dt(desde)
    except (TypeError, ValueError):
        return False
    return bool(at and ini and at >= ini)


def _sincronizar_todos_clientes_agendado(data=None, hora=None, desde=None):
    """Roda a Distribuição DFe (NF-e e CT-e) pra todo cliente com
    certificado cadastrado — chamado pelo agendador automático.
    data/hora identificam a rodada (pra registrar sinal de vida e o fim);
    `desde` é quando ela começou (ao retomar uma rodada interrompida, pula
    quem já foi atendido nela)."""
    from fluxo_nfe_api import _pfx_para_pem
    import time

    clientes = db.listar_clientes()
    print(f"[agendador] iniciando rodada — {len(clientes)} cliente(s)", flush=True)

    for cliente in clientes:
        cliente_id = cliente.get("id")
        if not cliente_id or not cliente.get("caminho_certificado"):
            continue
        caminho_pfx = _resolver_cert(cliente["caminho_certificado"])
        senha = cliente.get("senha_certificado", "")

        # Cada serviço/cliente dentro do seu próprio try: uma falha (ex: erro
        # de banco ou de certificado de UM cliente) não pode abortar a rodada
        # inteira e deixar os demais clientes sem sincronizar.
        try:
            st = db.get_status_sync_dfe(cliente_id)
            if _pode_sincronizar_agora(st) and not _ja_atendido_na_rodada(st, desde):
                cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(caminho_pfx, senha)
                db.definir_status_sync_dfe(cliente_id, "rodando", 0)
                _sincronizar_dfe_tarefa(cliente_id, cliente["cnpj"], cliente["uf"],
                                        cert_path, key_path, chave_privada, certificado, tmp_dir)
        except Exception as e:
            print(f"[agendador] {cliente_id} NF-e falhou: {e}", flush=True)
            try:
                db.definir_status_sync_dfe(cliente_id, "erro", 0, str(e))
            except Exception:
                pass

        try:
            st = db.get_status_sync_cte(cliente_id)
            if _pode_sincronizar_agora(st) and not _ja_atendido_na_rodada(st, desde):
                cert_path, key_path, tmp_dir, chave_privada, certificado = _pfx_para_pem(caminho_pfx, senha)
                db.definir_status_sync_cte(cliente_id, "rodando", 0)
                _sincronizar_cte_tarefa(cliente_id, cliente["cnpj"], cliente["uf"],
                                        cert_path, key_path, tmp_dir)
        except Exception as e:
            print(f"[agendador] {cliente_id} CT-e falhou: {e}", flush=True)
            try:
                db.definir_status_sync_cte(cliente_id, "erro", 0, str(e))
            except Exception:
                pass

        if data and hora:
            try:
                db.heartbeat_agendamento(data, hora)
            except Exception:
                pass
        time.sleep(3)  # respiro entre clientes

    if data and hora:
        try:
            db.finalizar_agendamento(data, hora)
        except Exception as e:
            print(f"[agendador] não consegui marcar a rodada como finalizada: {e}", flush=True)
    print("[agendador] rodada concluída", flush=True)


def _loop_agendador():
    """Acorda a cada minuto e confere se é hora de rodar — 08h/12h/16h,
    horário de Brasília, todo dia. Com gunicorn --workers 2, cada processo
    roda sua própria cópia dessa thread; `db.reivindicar_agendamento` (uma
    linha única por data+horário) garante que só um deles de fato executa
    a rodada pra cada horário-alvo."""
    import time
    while True:
        try:
            _ciclo_agendador(datetime.now(timezone(timedelta(hours=-3))))
        except Exception as e:
            print(f"[agendador] erro no loop: {e}", flush=True)
        time.sleep(60)


HORARIOS_ALVO = ("08", "12", "16")


def _ciclo_agendador(agora):
    """Um 'tique' do agendador. 1) Se é hora (08/12/16h, primeiros 5 min),
    reivindica e roda a rodada. 2) Recuperação: a rodada roda numa thread
    do servidor, então um deploy/reinício no meio a mata — e o horário já
    fica reivindicado. Se uma rodada de até 2h atrás não terminou e está sem
    sinal de vida, retoma (pulando quem já foi atendido)."""
    data_str = agora.strftime("%Y-%m-%d")
    hora_atual = f"{agora.hour:02d}"
    if hora_atual in HORARIOS_ALVO and agora.minute < 5:
        if db.reivindicar_agendamento(data_str, hora_atual):
            print(f"[agendador] reivindicado {data_str} {hora_atual}h — iniciando rodada", flush=True)
            _sincronizar_todos_clientes_agendado(data_str, hora_atual, datetime.now())
    for h in HORARIOS_ALVO:
        if 0 <= agora.hour - int(h) <= 2:
            desde = db.retomar_agendamento_abandonado(data_str, h)
            if desde:
                print(f"[agendador] rodada das {h}h ficou incompleta (servidor reiniciou?) — retomando", flush=True)
                _sincronizar_todos_clientes_agendado(data_str, h, desde)


if os.environ.get("AGENDADOR_SYNC_ATIVO", "1") == "1":
    threading.Thread(target=_loop_agendador, daemon=True).start()


if __name__ == "__main__":
    print("Acesse: http://localhost:5000/admin/notas")
    app.run(debug=False, port=5000)
