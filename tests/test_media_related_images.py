"""Pruebas de imágenes durables y relacionadas (sin Docker)."""

from __future__ import annotations

import hashlib
import io
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest
from PIL import Image

from src.busqueda.imagenes_relacionadas import recolectar_imagenes_relacionadas
from src.database.insertor import multimedia_ficha_id
from src.ingestion.media.service import MediaIngestionService, MediaValidationError
from src.ingestion.media.utils import (
    es_enlace_media_interno,
    es_url_imagen_directa,
    media_enlace,
    media_id_from_sha,
)
from src.ingestion.merger import _media_from_item, adjuntar_multimedia
from src.ingestion.schemas import AutorSchema, FichaLiterariaSchema, ObraSchema


def _png_bytes(color=(255, 0, 0), size=(32, 24)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _jpeg_bytes(color=(0, 128, 255), size=(40, 30)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_media_id_and_enlace_stable():
    digest = hashlib.sha256(b"abc").hexdigest()
    mid = media_id_from_sha(digest)
    assert mid == f"IMG_{digest}"
    assert media_enlace(mid) == f"/api/multimedia/{mid}/archivo"
    assert es_enlace_media_interno(media_enlace(mid))


def test_es_url_imagen_directa():
    assert es_url_imagen_directa("https://cdn.example.com/fotos/autor.jpg")
    assert es_url_imagen_directa("http://x.test/a/b/portada.PNG?x=1")
    assert not es_url_imagen_directa(
        "http://soloparapoliticos.info/con-ponencia-y-presentacion-musical/"
    )
    assert not es_url_imagen_directa("foto.jpg")
    assert not es_url_imagen_directa("/api/multimedia/IMG_abc/archivo")
    assert not es_url_imagen_directa("ftp://x/a.jpg")


def test_validate_image_accepts_png_and_jpeg():
    svc = MediaIngestionService(repo=MagicMock())
    mime, w, h = svc.validate_image_bytes("portada.png", _png_bytes(size=(32, 24)))
    assert mime == "image/png"
    assert (w, h) == (32, 24)

    mime, w, h = svc.validate_image_bytes("foto.jpg", _jpeg_bytes())
    assert mime == "image/jpeg"
    assert w and h


def test_validate_image_rejects_corrupt_and_wrong_ext():
    svc = MediaIngestionService(repo=MagicMock())
    with pytest.raises(MediaValidationError):
        svc.validate_image_bytes("x.png", b"not-an-image")
    with pytest.raises(MediaValidationError):
        svc.validate_image_bytes("doc.pdf", _png_bytes())
    with pytest.raises(MediaValidationError):
        svc.validate_image_bytes("vacio.png", b"")


def test_ingest_bytes_deduplicates():
    content = _png_bytes()
    digest = hashlib.sha256(content).hexdigest()
    mid = media_id_from_sha(digest)
    fake_doc = MagicMock(
        media_id=mid,
        nombre_original="portada.png",
        mime="image/png",
        width=32,
        height=24,
        size_bytes=len(content),
        enlace=media_enlace(mid),
    )
    repo = MagicMock()
    repo.store_image.side_effect = [
        (fake_doc, False),
        (fake_doc, True),
    ]
    svc = MediaIngestionService(repo=repo)

    r1 = svc.ingest_bytes(filename="portada.png", content=content)
    r2 = svc.ingest_bytes(filename="otra.png", content=content)
    assert r1.media_id == r2.media_id == mid
    assert r1.deduplicated is False
    assert r2.deduplicated is True
    assert r1.enlace == media_enlace(mid)


def test_media_from_item_propagates_media_id():
    mid = "IMG_" + ("a" * 64)
    media = _media_from_item(
        {
            "nombre": "portada.png",
            "tipo": "imagen",
            "media_id": mid,
            "mime_type": "image/png",
            "width": 100,
            "height": 200,
        }
    )
    assert media.media_id == mid
    assert media.enlace == media_enlace(mid)
    assert media.mime_type == "image/png"
    assert media.width == 100
    assert multimedia_ficha_id(media) == f"MEDIA_{mid}"


def test_adjuntar_multimedia_con_media_id_a_obra():
    ficha = FichaLiterariaSchema(
        autor=AutorSchema(
            nombres="Oscar",
            apellidos="Pirrongelli Seijas",
            sexo="Masculino",
            genero_principal="Poesía",
            obras=[
                ObraSchema(
                    titulo="Antología de la antigua y la actual poesía guayanesa",
                    genero="antología",
                    fecha_publicacion="2018",
                    multimedia=[],
                )
            ],
            multimedia=[],
        )
    )
    mid = "IMG_" + ("b" * 64)
    out = adjuntar_multimedia(
        ficha,
        [
            {
                "nombre": "portada.png",
                "tipo": "imagen",
                "media_id": mid,
                "destino": "obra",
                "titulo_destino": "Antología de la antigua y la actual poesía guayanesa",
            }
        ],
    )
    obra = out.autor.obras[0]
    assert len(obra.multimedia) == 1
    assert obra.multimedia[0].media_id == mid
    assert obra.multimedia[0].enlace.endswith("/archivo")


class _FakeResult:
    def __init__(self, rows: List[Dict[str, Any]]):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class _FakeSession:
    def __init__(self, by_ficha: Dict[str, List[dict]]):
        self.by_ficha = by_ficha

    def run(self, cypher: str, **params):
        fid = params.get("fichaId")
        if fid is not None:
            return _FakeResult([{"m": m} for m in self.by_ficha.get(fid, [])])
        # Verificación ASOCIADA_A por media id: sin grafo fake → vacío
        return _FakeResult([])


def test_recolectar_imagenes_filtra_ordena_y_limita():
    obra = {"fichaId": "OBRA_1", "titulo": "Los piratas de la sabana"}
    autor = {
        "fichaId": "AUTOR_1",
        "nombres": "Celestino",
        "apellidos": "Peraza",
        "nombre_completo": "Celestino Peraza",
    }
    mid = "IMG_" + ("c" * 64)
    session = _FakeSession(
        {
            "OBRA_1": [
                {
                    "fichaId": "MEDIA_IMG_c",
                    "media_id": mid,
                    "enlace": media_enlace(mid),
                    "tipo": "imagen",
                    "nombre": "portada.png",
                    "restriccion": "publico",
                    "width": 10,
                    "height": 10,
                },
                {
                    "fichaId": "MEDIA_bad",
                    "enlace": "http://noticias.example/articulo-sin-jpg",
                    "tipo": "imagen",
                    "nombre": "articulo",
                },
                {
                    "fichaId": "MEDIA_priv",
                    "enlace": "https://cdn.example.com/x.jpg",
                    "tipo": "imagen",
                    "restriccion": "privado",
                },
                {
                    "fichaId": "MEDIA_legacy",
                    "enlace": "foto.jpg",
                    "tipo": "imagen",
                },
            ],
            "AUTOR_1": [
                {
                    "fichaId": "MEDIA_ext",
                    "enlace": "https://cdn.example.com/retrato.jpeg",
                    "tipo": "imagen",
                    "nombre": "retrato",
                }
            ],
        }
    )
    datos = {"obra": obra, "autor": autor, "obras": [obra]}
    imgs = recolectar_imagenes_relacionadas(session, datos, limite=6)
    urls = [i["url"] for i in imgs]
    assert media_enlace(mid) in urls
    assert "https://cdn.example.com/retrato.jpeg" in urls
    assert "foto.jpg" not in urls
    assert not any("articulo-sin-jpg" in u for u in urls)
    assert not any("cdn.example.com/x.jpg" in u for u in urls)
    assert imgs[0]["url"] == media_enlace(mid)
    assert len(imgs) <= 6


def test_recolectar_deduplica_por_url():
    obra = {"fichaId": "OBRA_2", "titulo": "Gemas"}
    mid = "IMG_" + ("d" * 64)
    enlace = media_enlace(mid)
    media = {
        "fichaId": "MEDIA_dup",
        "media_id": mid,
        "enlace": enlace,
        "tipo": "imagen",
    }
    session = _FakeSession({"OBRA_2": [media, dict(media)]})
    imgs = recolectar_imagenes_relacionadas(
        session, {"obra": obra, "multimedia": [media]}, limite=6
    )
    assert len(imgs) == 1


def test_chat_response_model_incluye_imagenes():
    from src.busqueda.api import ChatImagenRelacionada, ChatResponse

    resp = ChatResponse(
        respuesta_texto="Hola",
        imagenes_relacionadas=[
            ChatImagenRelacionada(
                id="MEDIA_1",
                url="/api/multimedia/IMG_abc/archivo",
                nombre="portada.png",
                entidad_tipo="Obra",
            )
        ],
    )
    dumped = resp.model_dump()
    assert dumped["imagenes_relacionadas"][0]["url"].endswith("/archivo")
    assert dumped["metadata"] is None


def test_upload_imagen_endpoint_validation(monkeypatch):
    """POST /api/multimedia/imagenes rechaza basura y acepta PNG (servicio mock)."""
    from fastapi.testclient import TestClient

    from src.busqueda import api as api_mod
    from src.ingestion.media.models import MediaUploadResponse
    from src.ingestion.media.service import MediaIngestionService as RealSvc
    from src.ingestion.media.service import MediaValidationError

    class _FakeSvc:
        def ingest_bytes(self, *, filename, content):
            RealSvc.validate_image_bytes(RealSvc(repo=MagicMock()), filename, content)
            mid = "IMG_" + ("e" * 64)
            return MediaUploadResponse(
                media_id=mid,
                nombre=filename,
                mime_type="image/png",
                width=32,
                height=24,
                size_bytes=len(content),
                enlace=media_enlace(mid),
                deduplicated=False,
            )

    monkeypatch.setattr(
        "src.ingestion.media.service.MediaIngestionService",
        _FakeSvc,
    )
    client = TestClient(api_mod.app)
    bad = client.post(
        "/api/multimedia/imagenes",
        files={"archivo": ("x.png", b"not-image", "image/png")},
    )
    assert bad.status_code == 422

    good = client.post(
        "/api/multimedia/imagenes",
        files={"archivo": ("portada.png", _png_bytes(), "image/png")},
    )
    assert good.status_code == 201
    body = good.json()
    assert body["media_id"].startswith("IMG_")
    assert body["enlace"].startswith("/api/multimedia/")
