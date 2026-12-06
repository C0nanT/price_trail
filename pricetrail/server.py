"""Servidor local: rotas HTTP finas sobre catalog."""
import dataclasses
import json
import logging
import os
import re
import sqlite3
from pathlib import Path

from flask import Flask, abort, g, jsonify, make_response, request, send_file

from . import auth, catalog, importer, product_info, shopping
from .db import connect, open_connection

WEB_DIR = Path(__file__).resolve().parent / "web"
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
ACCESS_KEY_RE = re.compile(r"[0-9]{44}")
IMAGE_HASH_RE = re.compile(r"[0-9a-f]{64}")
MAX_UPLOAD_MB = 20
MAX_UPLOAD_FILES = 50
APP_HEADER = "X-Pricetrail"  # enviado pela página /import
CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SUMMARY_KEYS = {importer.NEW: "new", importer.EXISTING: "existing", importer.ERROR: "error"}


class Pairs(list):
    """Objeto JSON lido como lista de pares: guarda nomes repetidos, que um dict esconderia."""


def create_app(db_path: Path, data_dir: Path, legacy_dir: Path | None = None) -> Flask:
    """Sobe só com login configurado: sem as variáveis, levanta auth.AuthConfigError."""
    auth_config = auth.config_from_env()
    connect(db_path, data_dir, legacy_dir).close()  # migra agora: um erro aparece ao subir, não no primeiro request
    allowed_hosts = LOCAL_HOSTS | {
        host.strip().lower() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
    }
    app = Flask(__name__, static_folder=WEB_DIR, static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error=f"Envio acima de {MAX_UPLOAD_MB} MB: envie menos arquivos de cada vez."), 413

    @app.errorhandler(sqlite3.OperationalError)
    def database_busy(error: sqlite3.OperationalError):
        """Outra conexão segurou a escrita além do busy_timeout: 503 em vez de 500 com traceback."""
        if "database is locked" not in str(error):
            raise error
        logging.getLogger("pricetrail").warning("banco ocupado: database is locked", extra={"path": request.path})
        return jsonify(error="Banco ocupado, tente de novo."), 503

    def db() -> sqlite3.Connection:
        """Uma conexão por request: o servidor atende em várias threads."""
        if "db" not in g:
            g.db = connect(db_path, data_dir, legacy_dir)
        return g.db

    @app.teardown_appcontext
    def close_db(_error) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.before_request
    def refuse_foreign_host() -> None:
        """Contra DNS rebinding: um site externo não pode se passar pelo servidor local."""
        if request.host.split(":")[0].lower() not in allowed_hosts:
            abort(403)

    @app.before_request
    def refuse_foreign_origin():
        """Contra envio de outro site: o que altera dados, quando traz Origin, precisa vir do próprio servidor."""
        origin = request.headers.get("Origin")
        if request.method in CHANGING_METHODS and origin is not None and origin != request.host_url.rstrip("/"):
            return jsonify(error="Envio recusado: a requisição veio de outro site."), 403
        return None

    auth.install(app, auth_config, db)

    @app.get("/health")
    def health():
        """Conexão nova, sem migrar nem tocar nos PDFs; o corpo do erro não traz detalhes."""
        try:
            conn = open_connection(db_path)
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return jsonify(status="erro"), 503
        return jsonify(status="ok")

    @app.get("/")
    def chart_page():
        return app.send_static_file("chart/index.html")

    @app.get("/groups")
    def group_page():
        return app.send_static_file("group/index.html")

    @app.get("/lista")
    def shopping_list_page():
        return app.send_static_file("lista/index.html")

    @app.get("/api/shopping-list")
    def shopping_list():
        return jsonify(shopping.build_list(db()))

    @app.get("/api/shopping-list/checked")
    def shopping_checked():
        return jsonify(checked=shopping.checked_names(db()))

    @app.put("/api/shopping-list/checked")
    def shopping_check():
        body = request.get_json(silent=True) if request.is_json else None
        if not isinstance(body, dict) or not isinstance(body.get("name"), str) or not isinstance(body.get("checked"), bool):
            return jsonify(error='Esperado {"name": texto, "checked": verdadeiro/falso}.'), 422
        shopping.set_checked(db(), body["name"], body["checked"])
        return jsonify(checked=shopping.checked_names(db()))

    @app.delete("/api/shopping-list/checked")
    def shopping_uncheck_all():
        shopping.clear_checked(db())
        return jsonify(checked=[])

    @app.get("/api/products")
    def products():
        return jsonify(catalog.list_products(db()))

    @app.get("/api/catalog")
    def catalog_data():
        return jsonify(catalog.build_catalog(db(), data_dir))

    def change_rejections(change):
        if not request.is_json:
            abort(415)
        try:
            change(db(), request.get_json(silent=True))
        except catalog.RejectionError as error:
            return jsonify(error=str(error)), 422
        return jsonify(catalog.build_catalog(db(), data_dir))

    @app.post("/api/rejections")
    def reject():
        return change_rejections(catalog.reject_pairs)

    @app.delete("/api/rejections")
    def undo_rejection():
        return change_rejections(catalog.undo_rejected_pairs)

    @app.get("/api/stores")
    def stores():
        return jsonify(catalog.list_stores(db()))

    @app.put("/api/stores/<cnpj_root>")
    def put_store(cnpj_root: str):
        if not request.is_json:
            return jsonify(error="Envie o corpo como application/json."), 415
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            body = {}
        try:
            return jsonify(catalog.save_store(db(), cnpj_root, body.get("store"), body.get("category")))
        except catalog.StoreError as error:
            return jsonify(error=str(error)), 422

    @app.put("/api/groups")
    def save_groups():
        if not request.is_json:
            return jsonify(error="Envie o corpo como application/json."), 415
        try:
            pairs = json.loads(request.get_data(), object_pairs_hook=Pairs)
        except ValueError:
            return jsonify(error="O corpo não é um JSON válido."), 422
        if not isinstance(pairs, Pairs):
            return jsonify(error="Esperado um objeto nome -> lista de referências."), 422
        try:
            catalog.replace_groups(db(), pairs)
        except catalog.GroupsError as error:
            return jsonify(error=str(error)), 422
        return jsonify(catalog.list_groups(db()))

    def sent_by_this_app() -> bool:
        """Contra envio de outro site: um formulário multipart não passa por preflight de CORS.

        O cabeçalho próprio força o preflight, que o servidor não autoriza. O Origin
        já foi conferido em refuse_foreign_origin.
        """
        return request.headers.get(APP_HEADER) == "1"

    @app.get("/produtos")
    def products_page():
        return app.send_static_file("produtos/index.html")

    @app.get("/api/product-info")
    def product_entries():
        return jsonify(catalog.list_product_entries(db()))

    def change_product_info(change):
        """Corpo JSON {"kind": "group"|"ref", "key": ..., ...}; responde com a lista atualizada."""
        if not request.is_json:
            return jsonify(error="Envie o corpo como application/json."), 415
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error='Esperado {"kind": ..., "key": ...}.'), 422
        try:
            change(db(), body)
        except product_info.ProductInfoError as error:
            return jsonify(error=str(error)), 422
        return jsonify(catalog.list_product_entries(db()))

    def save_name(conn, body):
        if body.get("kind") == product_info.GROUP:
            product_info.rename_group(conn, body.get("key"), body.get("name"))
        elif body.get("kind") == product_info.REF:
            product_info.set_ref_name(conn, body.get("key"), body.get("name"))
        else:
            raise product_info.ProductInfoError('o tipo deve ser "group" ou "ref"')

    @app.put("/api/product-info/name")
    def put_product_name():
        return change_product_info(save_name)

    @app.put("/api/product-info/image")
    def put_product_image():
        return change_product_info(
            lambda conn, body: product_info.set_image(conn, body.get("kind"), body.get("key"), body.get("image"))
        )

    @app.get("/api/product-image/<image_hash>")
    def product_image(image_hash: str):
        row = product_info.find_image(db(), image_hash) if IMAGE_HASH_RE.fullmatch(image_hash) else None
        if row is None:
            abort(404)
        response = make_response(bytes(row["data"]))
        response.headers["Content-Type"] = row["mime"]
        response.headers["X-Content-Type-Options"] = "nosniff"
        # O endereço é o hash do conteúdo: a imagem nunca muda nele.
        response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        return response

    @app.get("/import")
    def import_page():
        return app.send_static_file("import/index.html")

    @app.post("/api/import")
    def upload():
        if not sent_by_this_app():
            return jsonify(error="Envio recusado: use a página /import deste servidor."), 403
        files = [file for file in request.files.getlist("files") if file.filename]
        if not files:
            return jsonify(error="Nenhum arquivo recebido: escolha um ou mais PDFs de NFC-e."), 422
        if len(files) > MAX_UPLOAD_FILES:
            return jsonify(
                error=f"{len(files)} arquivos num envio só: o limite é {MAX_UPLOAD_FILES}; envie em partes."
            ), 422
        conn = db()
        known_roots = catalog.registered_store_roots(conn)
        results = [
            importer.import_upload(conn, Path(file.filename).name, file.stream, data_dir, known_roots)
            for file in files
        ]
        summary = {"new": 0, "existing": 0, "error": 0}
        for result in results:
            summary[SUMMARY_KEYS[result.status]] += 1
        log = logging.getLogger("pricetrail")
        for result in results:
            log.info("upload: arquivo", extra={"access_key": result.access_key, "status": result.status})
        log.info("upload: resumo", extra={"summary": summary})
        return jsonify(results=[dataclasses.asdict(result) for result in results], summary=summary)

    @app.get("/notes/<access_key>.pdf")
    def note_pdf(access_key: str):
        pdf = catalog.find_note_pdf(db(), data_dir, access_key) if ACCESS_KEY_RE.fullmatch(access_key) else None
        if pdf is None:
            abort(404)
        return send_file(pdf, mimetype="application/pdf")

    return app
