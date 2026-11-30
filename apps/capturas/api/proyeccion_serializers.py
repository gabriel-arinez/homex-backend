"""Shared read-only configurator projection DTOs for assisted and legacy review."""

from rest_framework import serializers


class ResolucionPendienteSerializer(serializers.Serializer):
    tipo = serializers.ChoiceField(
        choices=[
            "DIMENSION",
            "DIMENSIONES_NUEVAS",
            "COMPONENTE",
            "ATRIBUTO_GENERAL",
            "ESPESOR_SIN_COMPONENTE",
            "OBSERVACIONES",
        ]
    )
    clave = serializers.CharField(required=False)
    uid = serializers.CharField(required=False)
    campo = serializers.CharField(required=False)
    cantidad = serializers.IntegerField(min_value=1, required=False)
    valor = serializers.CharField(required=False)


class PendienteAsistidaSerializer(serializers.Serializer):
    id = serializers.CharField(required=False)
    resolucion = ResolucionPendienteSerializer(required=False, allow_null=True)
    codigo = serializers.CharField()
    seccion = serializers.ChoiceField(
        choices=["general", "estructura", "accesorios", "imagenes", "precio", "revisar"],
        required=False,
    )
    gravedad = serializers.ChoiceField(choices=["INFO", "REVIEW", "ERROR"], required=False)
    bloqueante = serializers.BooleanField(required=False)
    ruta = serializers.CharField(allow_blank=True)
    mensaje = serializers.CharField()
    evidencias = serializers.ListField(child=serializers.CharField(), required=False)
    fragmento = serializers.CharField(required=False, allow_null=True)
    destino = serializers.JSONField(required=False, allow_null=True)
    propuesta = serializers.JSONField(required=False, allow_null=True)
    acciones = serializers.ListField(child=serializers.CharField(), required=False)
    total_negociado = serializers.DecimalField(max_digits=14, decimal_places=2, required=False)
    moneda_codigo = serializers.ChoiceField(choices=["BOB", "USD"], required=False)


class ComercialAsistidaSerializer(serializers.Serializer):
    nombre = serializers.CharField()
    cantidad = serializers.IntegerField(allow_null=True)
    unidad_codigo = serializers.ChoiceField(choices=["PIEZA", "JUEGO"], allow_null=True)
    precio_unitario = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    descuento = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)


class EspecificacionAsistidaSerializer(serializers.Serializer):
    tipo_mueble = serializers.IntegerField(allow_null=True)
    datos_tecnicos = serializers.JSONField()
    observaciones = serializers.CharField(allow_null=True)


class PropuestaConfiguradorSerializer(serializers.Serializer):
    version_proyeccion = serializers.CharField(required=False)
    comercial = ComercialAsistidaSerializer()
    especificacion = EspecificacionAsistidaSerializer()
    pendientes = PendienteAsistidaSerializer(many=True)
