"""Nome amigável e imagem dos produtos.

Um produto do gráfico é um grupo ou uma referência raiz:código fora de grupo.
O grupo já tem nome (product_groups.name) e guarda só a imagem, em group_info,
por nome. A referência guarda nome e imagem em ref_info. Um grupo sem imagem
própria mostra a do primeiro membro que tiver uma.

As imagens vêm já reduzidas pelo navegador e ficam em product_images, pelo
sha256 do conteúdo: a URL muda quando a imagem muda e pode ficar em cache.
"""
import base64
import binascii
import hashlib
import sqlite3
from dataclasses import dataclass, field

from .db import parse_ref

MAX_IMAGE_BYTES = 512 * 1024
MAX_NAME_LENGTH = 120
IMAGE_PATH = "/api/product-image/"
GROUP, REF = "group", "ref"


class ProductInfoError(ValueError):
    """Pedido inválido; a mensagem é mostrada ao usuário."""


def image_url(image_hash: str | None) -> str | None:
    return f"{IMAGE_PATH}{image_hash}" if image_hash else None


def sniff_mime(data: bytes) -> str | None:
    """Tipo pela assinatura do arquivo, não pelo que o cliente diz. SVG e outros ficam de fora."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass
class Info:
    names: dict[str, str] = field(default_factory=dict)  # ref -> nome amigável
    ref_images: dict[str, str] = field(default_factory=dict)  # ref -> hash
    group_images: dict[str, str] = field(default_factory=dict)  # nome do grupo -> hash

    def ref_name(self, ref: str, description: str) -> str:
        return self.names.get(ref) or description

    def ref_image(self, ref: str) -> str | None:
        return image_url(self.ref_images.get(ref))

    def group_image(self, name: str, refs: list[str]) -> str | None:
        own = self.group_images.get(name)
        if own:
            return image_url(own)
        return next((self.ref_image(ref) for ref in refs if ref in self.ref_images), None)


def load(conn: sqlite3.Connection) -> Info:
    info = Info()
    for row in conn.execute("SELECT cnpj_root || ':' || product_code AS ref, display_name, image_hash FROM ref_info"):
        if row["display_name"]:
            info.names[row["ref"]] = row["display_name"]
        if row["image_hash"]:
            info.ref_images[row["ref"]] = row["image_hash"]
    for row in conn.execute("SELECT name, image_hash FROM group_info"):
        info.group_images[row["name"]] = row["image_hash"]
    return info


def clean_name(name: object) -> str | None:
    """Nome sem espaços nas pontas; vazio ou None vira None (volta à descrição da nota)."""
    if name is None:
        return None
    if not isinstance(name, str):
        raise ProductInfoError("o nome deve ser texto")
    name = " ".join(name.split())
    if len(name) > MAX_NAME_LENGTH:
        raise ProductInfoError(f"o nome passa de {MAX_NAME_LENGTH} caracteres")
    return name or None


def parse_ref_key(ref: object) -> tuple[str, str]:
    pair = parse_ref(ref)
    if not pair:
        raise ProductInfoError(f"{ref!r} não é uma referência raiz:código")
    return pair


def require_group(conn: sqlite3.Connection, name: object) -> str:
    if not isinstance(name, str) or not conn.execute("SELECT 1 FROM product_groups WHERE name = ?", (name,)).fetchone():
        raise ProductInfoError(f"o grupo {name!r} não existe; recarregue a página")
    return name


def _drop_empty_refs(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM ref_info WHERE display_name IS NULL AND image_hash IS NULL")


def delete_orphan_images(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM product_images WHERE hash NOT IN"
        " (SELECT image_hash FROM ref_info WHERE image_hash IS NOT NULL UNION SELECT image_hash FROM group_info)"
    )


def set_ref_name(conn: sqlite3.Connection, ref: object, name: object) -> None:
    root, code = parse_ref_key(ref)
    name = clean_name(name)
    with conn:
        conn.execute(
            "INSERT INTO ref_info (cnpj_root, product_code, display_name) VALUES (?, ?, ?)"
            " ON CONFLICT(cnpj_root, product_code) DO UPDATE SET display_name = excluded.display_name",
            (root, code, name),
        )
        _drop_empty_refs(conn)


def rename_group(conn: sqlite3.Connection, old: object, new: object) -> None:
    """Troca o nome do grupo e leva a imagem junto. As regras de nome são as de catalog.validate_groups."""
    new = clean_name(new)
    if not new:
        raise ProductInfoError("todo grupo precisa de um nome")
    with conn:
        old = require_group(conn, old)
        if new == old:
            return
        if conn.execute("SELECT 1 FROM product_groups WHERE name = ?", (new,)).fetchone():
            raise ProductInfoError(f"já existe um grupo chamado “{new}”")
        conn.execute("UPDATE product_groups SET name = ? WHERE name = ?", (new, old))
        conn.execute("DELETE FROM group_info WHERE name = ?", (new,))
        conn.execute("UPDATE group_info SET name = ? WHERE name = ?", (new, old))
        delete_orphan_images(conn)


def decode_image(encoded: object) -> tuple[bytes, str]:
    if not isinstance(encoded, str):
        raise ProductInfoError("envie a imagem em base64")
    # Base64 cresce 4/3: a conta evita decodificar um envio grande demais.
    if len(encoded) > (MAX_IMAGE_BYTES * 4) // 3 + 4:
        raise ProductInfoError(f"imagem acima de {MAX_IMAGE_BYTES // 1024} KB")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ProductInfoError("a imagem não está em base64 válido") from error
    if len(data) > MAX_IMAGE_BYTES:
        raise ProductInfoError(f"imagem acima de {MAX_IMAGE_BYTES // 1024} KB")
    mime = sniff_mime(data)
    if not mime:
        raise ProductInfoError("formato de imagem não aceito: use JPEG, PNG ou WebP")
    return data, mime


def set_image(conn: sqlite3.Connection, kind: object, key: object, encoded: object) -> str | None:
    """Grava (ou, com encoded None, tira) a imagem do grupo ou da referência. Devolve a URL nova."""
    image = decode_image(encoded) if encoded is not None else None
    image_hash = hashlib.sha256(image[0]).hexdigest() if image else None
    with conn:
        if image:
            conn.execute(
                "INSERT OR IGNORE INTO product_images (hash, mime, data) VALUES (?, ?, ?)",
                (image_hash, image[1], image[0]),
            )
        if kind == GROUP:
            name = require_group(conn, key)
            if image_hash:
                conn.execute(
                    "INSERT INTO group_info (name, image_hash) VALUES (?, ?)"
                    " ON CONFLICT(name) DO UPDATE SET image_hash = excluded.image_hash",
                    (name, image_hash),
                )
            else:
                conn.execute("DELETE FROM group_info WHERE name = ?", (name,))
        elif kind == REF:
            root, code = parse_ref_key(key)
            conn.execute(
                "INSERT INTO ref_info (cnpj_root, product_code, image_hash) VALUES (?, ?, ?)"
                " ON CONFLICT(cnpj_root, product_code) DO UPDATE SET image_hash = excluded.image_hash",
                (root, code, image_hash),
            )
            _drop_empty_refs(conn)
        else:
            raise ProductInfoError('o tipo deve ser "group" ou "ref"')
        delete_orphan_images(conn)
    return image_url(image_hash)


def find_image(conn: sqlite3.Connection, image_hash: str) -> sqlite3.Row | None:
    return conn.execute("SELECT mime, data FROM product_images WHERE hash = ?", (image_hash,)).fetchone()


def carry_group_images(conn: sqlite3.Connection, before: dict[str, frozenset], after: dict[str, frozenset]) -> None:
    """Depois de regravar os grupos: a imagem de um grupo renomeado vai para o nome novo.

    Renomeado = o nome sumiu e um nome novo tem exatamente as mesmas referências.
    A imagem de grupo que sumiu de vez é apagada. Não fecha a transação.
    """
    vanished = [name for name in before if name not in after]
    arrived = {refs: name for name, refs in after.items() if name not in before}
    for name in vanished:
        new = arrived.get(before[name])
        if new:
            conn.execute("UPDATE group_info SET name = ? WHERE name = ?", (new, name))
        else:
            conn.execute("DELETE FROM group_info WHERE name = ?", (name,))
    delete_orphan_images(conn)


def list_names(conn: sqlite3.Connection) -> dict[str, str]:
    """Nomes amigáveis por referência, em ordem estável, para a curadoria."""
    return dict(sorted(load(conn).names.items()))


def validate_names(names: object) -> list[tuple[str, str, str]]:
    """{ref: nome} do arquivo de curadoria como (raiz, código, nome); levanta ProductInfoError."""
    if not isinstance(names, dict):
        raise ProductInfoError('"product_names" deve ser {"raiz:código": "nome"}')
    result = []
    for ref, name in names.items():
        root, code = parse_ref_key(ref)
        if not isinstance(name, str) or not (clean := clean_name(name)):
            raise ProductInfoError(f"nome inválido para {ref}: {name!r}")
        result.append((root, code, clean))
    return result


def replace_names(conn: sqlite3.Connection, names: list[tuple[str, str, str]]) -> None:
    """Troca todos os nomes amigáveis, mantendo as imagens. Não fecha a transação."""
    conn.execute("UPDATE ref_info SET display_name = NULL")
    conn.executemany(
        "INSERT INTO ref_info (cnpj_root, product_code, display_name) VALUES (?, ?, ?)"
        " ON CONFLICT(cnpj_root, product_code) DO UPDATE SET display_name = excluded.display_name",
        names,
    )
    _drop_empty_refs(conn)
