"""Regression tests for MP-0094 projection, deduplication, and regularized pending DTO."""

from unittest.mock import patch

import pytest
from homex_nlp.contracts import ExtractionRequest
from homex_nlp.engine import RulesEngine

from apps.capturas.proyeccion_prf03 import proyectar


@pytest.fixture(autouse=True)
def catalogo_estructural():
    return None


@pytest.fixture(autouse=True)
def transiciones_pedido():
    return None


MP_0094 = (
    "Diez escritorios en ele, de un metro sesenta por un metro sesenta de largo, "
    "sesenta centímetros de profundidad y dos metros de alto. Melamina de quince milímetros, "
    "mesón engrosado a treinta y tapacantos de PVC. Bandeja para teclado con rieles telescópicos, "
    "porta CPU móvil, estante de cuatro puertas y espacios para documentos. "
    "Cajonería móvil con dos cajones papeleros y uno archivador, rieles telescópicos, "
    "jaladores metálicos y chapa de seguridad. Color a elección. "
    "Precio unitario de cuatro mil seiscientos bolivianos."
)


def _project(text: str):
    res = RulesEngine().extract(
        ExtractionRequest(request_id="test-proj", text=text, currency_context="BOB")
    )
    with (
        patch("apps.capturas.proyeccion_prf03.MetadatoAtributoMueble") as m_meta,
        patch("apps.capturas.proyeccion_prf03.ValorCatalogo") as m_val,
    ):
        m_meta.objects.select_related.return_value.filter.return_value = []
        m_val.objects.filter.return_value = []
        return proyectar(res.model_dump(mode="json"))


def test_mp0094_projection_has_zero_duplicates_and_structured_pending():
    proj = _project(MP_0094)
    assert proj["comercial"]["nombre"] == "Escritorio en L"
    assert proj["comercial"]["cantidad"] == 10
    assert proj["comercial"]["precio_unitario"] == "4600.00"

    generales = proj["especificacion"]["datos_tecnicos"]["caracteristicas_generales"]
    assert generales["dimensiones"]["lado_1"] == {"valor": "160", "unidad": "cm"}
    assert generales["dimensiones"]["lado_2"] == {"valor": "160", "unidad": "cm"}
    assert {"nombre": "Material", "valor": "Melamina"} in generales["atributos"]
    assert {"nombre": "Espesor", "valor": "15 mm"} in generales["atributos"]

    pends = proj["pendientes"]
    msgs = [p["mensaje"] for p in pends]
    assert len(msgs) == len(set(msgs))

    meson_pending = next(p for p in pends if p["codigo"] == "ESPESOR_SIN_COMPONENTE")
    assert meson_pending["id"].startswith("pending-")
    assert meson_pending["seccion"] == "estructura"
    assert meson_pending["gravedad"] == "REVIEW"
    assert meson_pending["bloqueante"] is True
    assert meson_pending["evidencias"]
    assert meson_pending["destino"]["campo"] == "espesor"
    assert meson_pending["propuesta"] == {"valor": "30", "unidad": "mm", "procedencia": "inferida"}
    assert meson_pending["acciones"] == ["confirmar", "corregir", "descartar"]
    assert meson_pending["resolucion"]["tipo"] == "COMPONENTE"
    assert meson_pending["resolucion"]["valor"] == "30 mm"


def test_distinct_components_with_identical_thickness_are_not_deduplicated():
    proj = _project(
        "Un escritorio con tablero de melamina de 18 mm y lateral de melamina de 18 mm."
    )
    comps = proj["especificacion"]["datos_tecnicos"]["componentes"]
    assert len(comps) == 2
    assert all(c.get("espesor") == "18 mm" for c in comps)
