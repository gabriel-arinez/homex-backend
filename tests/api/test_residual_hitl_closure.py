"""Integration tests for residual HITL closure."""

from copy import deepcopy

import pytest
from homex_nlp.contracts import ExtractionRequest
from homex_nlp.engine import RulesEngine
from rest_framework.exceptions import ValidationError

from apps.capturas.models import Captura, IntentoCaptura
from apps.capturas.proyeccion_prf03 import proyectar
from apps.capturas.revision_voz import validar_revision_voz
from apps.proformas.models import DetalleProforma, Proforma
from tests.factories import cliente, usuario, valor


def _create_capture_and_proforma(actor, text: str, session_id: str = "sess-residual-1"):
    res = RulesEngine().extract(
        ExtractionRequest(request_id="req-residual", text=text, currency_context="BOB")
    )
    raw = res.model_dump(mode="json")
    proj = proyectar(raw)

    capture = Captura.objects.create(
        vendedor=actor,
        modo_captura="ASISTIDA_CREACION_MUEBLE",
        estado="COMPLETADA",
        sesion_borrador=session_id,
        moneda_contexto_codigo="BOB",
        texto_original=text,
    )
    IntentoCaptura.objects.create(
        captura=capture,
        numero_intento=1,
        estado="FINALIZADO",
        resultado_raw=raw,
        proyeccion_configurador=proj,
    )

    c = cliente()
    moneda = valor("MONEDA", "BOB")
    estado = valor("ESTADO_PROFORMA", "BORRADOR")
    proforma = Proforma.objects.create(
        cliente=c,
        vendedor=actor,
        moneda=moneda,
        estado=estado,
        subtotal="46000.00",
        total="46000.00",
    )
    return capture, proj, proforma


@pytest.mark.django_db
def test_direct_component_thickness_confirmation_and_evidence_validation():
    actor = usuario("vendedor-residual")
    text = (
        "Diez escritorios en ele, de un metro sesenta por un metro sesenta de largo, "
        "sesenta centímetros de profundidad y dos metros de alto. Melamina de quince milímetros, "
        "mesón engrosado a treinta y tapacantos de PVC. Color a elección. "
        "Precio unitario de cuatro mil seiscientos bolivianos."
    )
    capture, proj, proforma = _create_capture_and_proforma(actor, text)
    pends = proj["pendientes"]
    meson_idx = next(
        i
        for i, p in enumerate(pends)
        if p["codigo"] == "ESPESOR_SIN_COMPONENTE" and p["resolucion"]["tipo"] == "COMPONENTE"
    )
    meson_pend = pends[meson_idx]
    meson_uid = meson_pend["resolucion"]["uid"]
    assert meson_pend["evidencias"]
    assert meson_pend["id"].startswith("pending-espesor_sin_componente-")

    datos = deepcopy(proj["especificacion"]["datos_tecnicos"])
    for comp in datos["componentes"]:
        if comp["uid"] == meson_uid:
            comp["espesor"] = "30 mm"

    detalle = DetalleProforma.objects.create(
        proforma=proforma,
        nombre=proj["comercial"]["nombre"],
        cantidad=10,
        precio_unitario="4600.00",
        subtotal="46000.00",
        datos_tecnicos=datos,
    )

    valid_snapshot = {
        "captura_asistida_id": capture.pk,
        "pendientes_originales": deepcopy(pends),
        "asignaciones_espesor": [
            {
                "indice": meson_idx,
                "componente_uid": meson_uid,
                "pendiente_original": deepcopy(meson_pend),
            }
        ],
        "descartes": [],
        "decisiones": [
            {
                "decision_id": "dec-meson-1",
                "review_id": meson_pend["id"],
                "field": f"componentes.{meson_uid}.espesor",
                "evidence_ids": list(meson_pend["evidencias"]),
                "estado": "confirmado",
                "valor_original": "30 mm",
                "valor_final": "30 mm",
            }
        ],
    }

    # Valid confirmation with real evidence_ids succeeds
    saved = validar_revision_voz(
        actor=actor,
        mode="ASISTIDA_CREACION_MUEBLE",
        detalle=detalle,
        incoming=[valid_snapshot],
        previous=[],
        session=capture.sesion_borrador,
    )
    assert len(saved) == 1
    assert saved[0]["decisiones"][0]["evidence_ids"] == list(meson_pend["evidencias"])

    # Missing evidence_ids must be rejected
    missing_ev = deepcopy(valid_snapshot)
    missing_ev["decisiones"][0]["evidence_ids"] = []
    with pytest.raises(ValidationError):
        validar_revision_voz(
            actor=actor,
            mode="ASISTIDA_CREACION_MUEBLE",
            detalle=detalle,
            incoming=[missing_ev],
            previous=[],
            session=capture.sesion_borrador,
        )

    # Wrong evidence_id must be rejected
    wrong_ev = deepcopy(valid_snapshot)
    wrong_ev["decisiones"][0]["evidence_ids"] = ["c999"]
    with pytest.raises(ValidationError):
        validar_revision_voz(
            actor=actor,
            mode="ASISTIDA_CREACION_MUEBLE",
            detalle=detalle,
            incoming=[wrong_ev],
            previous=[],
            session=capture.sesion_borrador,
        )

    # Cross-capture evidence / capture mismatch must be rejected
    other_capture, _, _ = _create_capture_and_proforma(
        actor, "Una mesa de madera.", session_id="sess-2"
    )
    cross_cap = deepcopy(valid_snapshot)
    cross_cap["captura_asistida_id"] = other_capture.pk
    with pytest.raises(ValidationError):
        validar_revision_voz(
            actor=actor,
            mode="ASISTIDA_CREACION_MUEBLE",
            detalle=detalle,
            incoming=[cross_cap],
            previous=[],
            session=capture.sesion_borrador,
        )
