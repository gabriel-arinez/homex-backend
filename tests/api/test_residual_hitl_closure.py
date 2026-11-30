"""Integration tests for residual HITL closure."""

from copy import deepcopy
from uuid import uuid4

import pytest
from django.utils import timezone
from homex_nlp.contracts import ExtractionRequest
from homex_nlp.engine import RulesEngine
from rest_framework.exceptions import ValidationError

from apps.capturas.models import Captura, IntentoCaptura
from apps.capturas.proyeccion_prf03 import proyectar
from apps.capturas.revision_voz import validar_revision_voz
from tests.factories import vendedor


def _create_capture(actor, text: str, session_id=None):
    res = RulesEngine().extract(
        ExtractionRequest(request_id="req-residual", text=text, currency_context="BOB")
    )
    raw = res.model_dump(mode="json")
    proj = proyectar(raw)

    capture = Captura.objects.create(
        vendedor=actor,
        modo_captura="ASISTIDA_CREACION_MUEBLE",
        estado="COMPLETADA",
        sesion_borrador=session_id or uuid4(),
        clave_idempotencia=uuid4(),
        capturado_at=timezone.now(),
        moneda_contexto_codigo="BOB",
        texto_transcrito=text,
    )
    IntentoCaptura.objects.create(
        captura=capture,
        numero_intento=1,
        estado="FINALIZADO",
        inicio_at=timezone.now(),
        resultado_raw=raw,
        proyeccion_configurador=proj,
    )
    return capture, proj


@pytest.mark.django_db
def test_direct_component_thickness_confirmation_and_evidence_validation(django_user_model):
    actor = vendedor(django_user_model.objects.create_user(username="vendedor-residual"))
    text = (
        "Diez escritorios en ele, de un metro sesenta por un metro sesenta de largo, "
        "sesenta centímetros de profundidad y dos metros de alto. Melamina de quince milímetros, "
        "mesón engrosado a treinta y tapacantos de PVC. Color a elección. "
        "Precio unitario de cuatro mil seiscientos bolivianos."
    )
    capture, proj = _create_capture(actor, text)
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

    saved = validar_revision_voz(
        actor=actor,
        mode="ASISTIDA_CREACION_MUEBLE",
        final=datos,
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
            final=datos,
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
            final=datos,
            incoming=[wrong_ev],
            previous=[],
            session=capture.sesion_borrador,
        )

    # Cross-capture mismatch must be rejected
    other_capture, _ = _create_capture(actor, "Una mesa de madera.")
    cross_cap = deepcopy(valid_snapshot)
    cross_cap["captura_asistida_id"] = other_capture.pk
    with pytest.raises(ValidationError):
        validar_revision_voz(
            actor=actor,
            mode="ASISTIDA_CREACION_MUEBLE",
            final=datos,
            incoming=[cross_cap],
            previous=[],
            session=capture.sesion_borrador,
        )
