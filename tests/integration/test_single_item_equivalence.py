"""The installed candidate package must project inferred prices without mode-only review."""

import pytest
from homex_nlp.contracts import ExtractionResult

from apps.capturas.nlp.adapter import AdaptadorNLP
from apps.capturas.proyeccion_prf03 import proyectar

pytestmark = pytest.mark.django_db


def result(text):
    return ExtractionResult.model_validate(
        AdaptadorNLP()
        .extraer(solicitud_id="single-item-consumer", texto=text, moneda="BOB")
        .resultado_original
    )


def test_inferred_single_item_price_reaches_real_projection():
    raw = result("Un escritorio de melamina, precio 1500 bolivianos")
    assert raw.item_proposal.price.origin == "INFERRED_SINGLE_ITEM_EQUIVALENCE"
    proposal = proyectar(raw.model_dump(mode="json"))
    assert proposal["comercial"]["cantidad"] == 1
    assert proposal["comercial"]["precio_unitario"] == "1500.00"
    assert not any(
        p["codigo"]
        in {"PRECIO_AMBIGUO", "TOTAL_NEGOCIADO", "UNSUPPORTED_CURRENCY", "INVALID_PRICE"}
        for p in proposal["pendientes"]
    )


@pytest.mark.parametrize(
    "text,code",
    [
        ("Dos escritorios de melamina, precio 1500 bolivianos", "PRECIO_AMBIGUO"),
        ("Un escritorio presionitario 8.50 bolivianos", "INVALID_PRICE"),
        ("Un escritorio, precio 1500 dólares", "UNSUPPORTED_CURRENCY"),
    ],
)
def test_real_uncertainties_survive_projection(text, code):
    proposal = proyectar(result(text).model_dump(mode="json"))
    assert any(p["codigo"] == code for p in proposal["pendientes"])


def test_existing_explicit_price_keeps_origin_and_amount():
    raw = result("Dos escritorios, precio unitario 750 bolivianos")
    assert raw.item_proposal.price.origin == "EXPLICIT_UNIT"
    proposal = proyectar(raw.model_dump(mode="json"))
    assert proposal["comercial"]["cantidad"] == 2
    assert proposal["comercial"]["precio_unitario"] == "750.00"


def test_corrected_unique_active_amount_reaches_adapter_and_projection():
    raw = result("Un escritorio de mil bolivianos, perdón, de novecientos bolivianos")
    assert raw.item_proposal.price.origin == "INFERRED_SINGLE_ITEM_EQUIVALENCE"
    assert raw.item_proposal.price.stated_amount == "900.00"
    proposal = proyectar(raw.model_dump(mode="json"))
    assert proposal["comercial"]["precio_unitario"] == "900.00"
    assert not any(p["codigo"] == "PRECIO_AMBIGUO" for p in proposal["pendientes"])


@pytest.mark.parametrize("basis,amount", [("precio unitario", "0.22"), ("total de línea", "0.21")])
def test_percentage_discount_uses_its_established_base_in_projection(basis, amount):
    raw = result(
        "Dos escritorios, precio unitario 1.05 bolivianos "
        f"con descuento 10 por ciento sobre el {basis}"
    )
    percentage = next(c for c in raw.candidates if c.label == "DESCUENTO_PORCENTUAL")
    assert percentage.decision == "ACCEPTED"
    proposal = proyectar(raw.model_dump(mode="json"))
    assert proposal["comercial"]["precio_unitario"] == "1.05"
    assert proposal["comercial"]["descuento"] == amount
    assert not any(p["codigo"] == "MISSING_AXIS" for p in proposal["pendientes"])


def test_ctrl05_keeps_percentage_reviewable_without_dimension_artifact():
    raw = result(
        "Un estante de melamina de 180 cm de alto, precio 2000 bolivianos "
        "con descuento del 10 por ciento"
    )
    percentage = next(c for c in raw.candidates if c.label == "DESCUENTO_PORCENTUAL")
    assert percentage.normalized_value["percentage"] == "10"
    assert percentage.normalized_value["base"] is None
    assert percentage.decision == "UNRESOLVED"
    proposal = proyectar(raw.model_dump(mode="json"))
    assert proposal["comercial"]["precio_unitario"] is None
    assert "descuento del 10 por ciento" in proposal["especificacion"]["observaciones"]
    assert not any(p["codigo"] == "MISSING_AXIS" for p in proposal["pendientes"])
