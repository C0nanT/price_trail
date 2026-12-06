"""Página /produtos: nome amigável e imagem de grupos e referências."""
import base64
import json
import struct
import zlib
from datetime import date
from unittest import mock

from pricetrail import catalog, product_info
from pricetrail.db import connect
from tests.api_case import ApiTestCase, item

A, B, C = "75315333:10", "75315333:20", "75315333:30"


def png(color=b"\xff\x00\x00"):
    """Um PNG de 1x1 válido; a cor muda o conteúdo e, portanto, o hash."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" + color)) + chunk(b"IEND", b""))


def b64(data):
    return base64.b64encode(data).decode()


class ProductInfoTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.add_note(item("10", "DET YPE"), item("20", "DET YPE NEUTRO"), item("30", "BATATA LAVADA", unit="KG9"))
        self.web = self.client()

    def put(self, what, body):
        return self.web.put(f"/api/product-info/{what}", json=body)

    def set_image(self, kind, key, data):
        response = self.put("image", {"kind": kind, "key": key, "image": b64(data) if data is not None else None})
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def entry(self, kind, key):
        return next(e for e in self.web.get("/api/product-info").get_json() if (e["kind"], e["key"]) == (kind, key))

    def chart(self, description):
        return next(p for p in self.products() if p["description"] == description)

    def put_groups(self, groups):
        response = self.web.put("/api/groups", json=groups)
        self.assertEqual(response.status_code, 200, response.get_json())

    # ---- nomes ----

    def test_nome_amigavel_aparece_no_grafico_em_agrupar_e_na_pagina(self):
        self.assertEqual(self.put("name", {"kind": "ref", "key": A, "name": "  Detergente   Ypê "}).status_code, 200)
        self.assertEqual(self.chart("DET YPE")["name"], "Detergente Ypê")
        product = next(p for p in self.catalog()["products"] if p["ref"] == A)
        self.assertEqual((product["name"], product["description"]), ("Detergente Ypê", "DET YPE"))
        self.assertEqual(self.entry("ref", A)["name"], "Detergente Ypê")

    def test_nome_vazio_volta_a_descricao_da_nota(self):
        self.put("name", {"kind": "ref", "key": A, "name": "Detergente"})
        self.put("name", {"kind": "ref", "key": A, "name": "  "})
        self.assertEqual(self.chart("DET YPE")["name"], "DET YPE")
        self.assertIsNone(self.entry("ref", A)["name"])

    def test_nome_invalido_e_recusado(self):
        for body in (
            {"kind": "ref", "key": A, "name": 3},
            {"kind": "ref", "key": A, "name": "x" * 121},
            {"kind": "ref", "key": "DET", "name": "x"},
            {"kind": "outro", "key": A, "name": "x"},
        ):
            response = self.put("name", body)
            self.assertEqual(response.status_code, 422, body)
            self.assertIn("error", response.get_json())

    def test_renomear_grupo_pela_pagina_leva_a_imagem(self):
        self.put_groups({"Detergente": [A, B]})
        self.set_image("group", "Detergente", png())
        self.assertEqual(self.put("name", {"kind": "group", "key": "Detergente", "name": "Detergente Ypê"}).status_code, 200)
        self.assertEqual(self.catalog()["groups"], {"Detergente Ypê": [A, B]})
        self.assertTrue(self.entry("group", "Detergente Ypê")["own_image"])
        self.assertEqual(self.chart("Detergente Ypê")["name"], "Detergente Ypê")

    def test_renomear_grupo_recusa_nome_vazio_repetido_ou_grupo_que_nao_existe(self):
        self.put_groups({"Detergente": [A, B], "Batata": [C]})
        for body in (
            {"kind": "group", "key": "Detergente", "name": " "},
            {"kind": "group", "key": "Detergente", "name": "Batata"},
            {"kind": "group", "key": "Sumiu", "name": "Novo"},
        ):
            self.assertEqual(self.put("name", body).status_code, 422, body)
        self.assertEqual(set(self.catalog()["groups"]), {"Detergente", "Batata"})

    # ---- imagens ----

    def test_imagem_e_servida_com_o_tipo_certo_e_cache(self):
        self.set_image("ref", A, png())
        url = self.chart("DET YPE")["image"]
        self.assertTrue(url.startswith(product_info.IMAGE_PATH))
        response = self.web.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, png())
        self.assertEqual(response.headers["Content-Type"], "image/png")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("immutable", response.headers["Cache-Control"])
        self.assertEqual(next(p for p in self.catalog()["products"] if p["ref"] == A)["image"], url)

    def test_formato_tamanho_e_base64_invalidos_sao_recusados(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        too_big = png() + b"\x00" * product_info.MAX_IMAGE_BYTES
        for image in (b64(svg), b64(b"GIF89a..."), b64(too_big), "não é base64!", 12):
            response = self.put("image", {"kind": "ref", "key": A, "image": image})
            self.assertEqual(response.status_code, 422)
        self.assertIsNone(self.chart("DET YPE")["image"])

    def test_tirar_a_imagem_apaga_o_arquivo_sem_uso(self):
        self.set_image("ref", A, png())
        url = self.chart("DET YPE")["image"]
        self.set_image("ref", A, None)
        self.assertIsNone(self.chart("DET YPE")["image"])
        self.assertEqual(self.web.get(url).status_code, 404)

    def test_mesma_imagem_em_dois_produtos_fica_guardada_uma_vez(self):
        self.set_image("ref", A, png())
        self.set_image("ref", B, png())
        self.set_image("ref", A, None)
        self.assertEqual(self.web.get(self.chart("DET YPE NEUTRO")["image"]).status_code, 200)

    def test_grupo_sem_imagem_propria_usa_a_de_um_membro(self):
        self.set_image("ref", B, png())
        self.put_groups({"Detergente": [A, B]})
        entry = self.entry("group", "Detergente")
        self.assertEqual((entry["image"] is not None, entry["own_image"]), (True, False))
        self.assertEqual(self.chart("Detergente")["image"], entry["image"])
        self.assertEqual(self.catalog()["group_images"], {"Detergente": entry["image"]})

    def test_imagem_do_grupo_sobrevive_a_gravacao_e_ao_renomear_em_agrupar(self):
        self.put_groups({"Detergente": [A, B]})
        self.set_image("group", "Detergente", png())
        image = self.entry("group", "Detergente")["image"]
        self.put_groups({"Detergente": [A, B], "Batata": [C]})
        self.assertEqual(self.entry("group", "Detergente")["image"], image)
        self.put_groups({"Det Ypê": [A, B], "Batata": [C]})  # renomeado em /groups: mesmas referências
        self.assertEqual(self.entry("group", "Det Ypê")["image"], image)

    def test_grupo_excluido_perde_a_imagem(self):
        self.put_groups({"Detergente": [A, B]})
        self.set_image("group", "Detergente", png())
        image = self.entry("group", "Detergente")["image"]
        self.put_groups({})
        self.assertEqual(self.web.get(image).status_code, 404)

    def test_imagem_de_grupo_que_nao_existe_e_recusada(self):
        response = self.put("image", {"kind": "group", "key": "Nada", "image": b64(png())})
        self.assertEqual(response.status_code, 422)

    # ---- proteção ----

    def test_sem_login_nao_le_nem_grava(self):
        self.set_image("ref", A, png())
        url = self.chart("DET YPE")["image"]
        anon = self.anon_client()
        self.assertEqual(anon.get(url).status_code, 401)
        self.assertEqual(anon.get("/api/product-info").status_code, 401)
        self.assertEqual(anon.put("/api/product-info/name", json={"kind": "ref", "key": A, "name": "x"}).status_code, 401)

    def test_corpo_que_nao_e_json_ou_de_outro_site_e_recusado(self):
        body = json.dumps({"kind": "ref", "key": A, "name": "x"})
        self.assertEqual(self.web.put("/api/product-info/name", data=body, content_type="text/plain").status_code, 415)
        response = self.web.put("/api/product-info/name", data=body, content_type="application/json",
                                headers={"Origin": "https://outro.site"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.chart("DET YPE")["name"], "DET YPE")

    def test_hash_invalido_da_404(self):
        self.assertEqual(self.web.get("/api/product-image/../../etc").status_code, 404)
        self.assertEqual(self.web.get("/api/product-image/" + "0" * 64).status_code, 404)

    # ---- outras páginas ----

    def test_lista_de_compras_mostra_a_imagem_do_produto_da_descricao(self):
        self.set_image("ref", C, png())
        with mock.patch("pricetrail.shopping.today", return_value=date(2026, 11, 7)):
            sections = self.web.get("/api/shopping-list").get_json()["sections"]
        items = {i["name"]: i for s in sections for i in s["items"]}
        self.assertEqual(items["Batata lavada"]["image"], self.chart("BATATA LAVADA")["image"])
        self.assertIsNone(items["Cebola"]["image"])

    def test_pagina_lista_grupos_e_referencias_soltas(self):
        self.put_groups({"Detergente": [A, B]})
        entries = {(e["kind"], e["key"]) for e in self.web.get("/api/product-info").get_json()}
        self.assertEqual(entries, {("group", "Detergente"), ("ref", C)})
        page = self.web.get("/produtos")
        self.assertIn("/static/produtos/app.js", page.get_data(as_text=True))

    # ---- curadoria ----

    def test_curadoria_leva_os_nomes_e_mantem_as_imagens(self):
        self.put("name", {"kind": "ref", "key": A, "name": "Detergente"})
        self.set_image("ref", A, png())
        conn = connect(self.db)
        self.addCleanup(conn.close)
        exported = catalog.export_curation(conn)
        self.assertEqual(json.loads(exported)["product_names"], {A: "Detergente"})
        self.assertNotIn("image", exported)
        self.put("name", {"kind": "ref", "key": A, "name": "Outro"})
        catalog.restore_curation(conn, exported)
        self.assertEqual(self.chart("DET YPE")["name"], "Detergente")
        self.assertIsNotNone(self.chart("DET YPE")["image"])

    def test_curadoria_antiga_sem_nomes_nao_apaga_os_nomes(self):
        self.put("name", {"kind": "ref", "key": A, "name": "Detergente"})
        conn = connect(self.db)
        self.addCleanup(conn.close)
        old = json.loads(catalog.export_curation(conn))
        del old["product_names"]
        catalog.restore_curation(conn, json.dumps(old))
        self.assertEqual(self.chart("DET YPE")["name"], "Detergente")

    def test_curadoria_com_nome_invalido_e_recusada(self):
        conn = connect(self.db)
        self.addCleanup(conn.close)
        data = json.loads(catalog.export_curation(conn))
        data["product_names"] = {"DET": "x"}
        with self.assertRaises(catalog.CurationFileError):
            catalog.restore_curation(conn, json.dumps(data))
