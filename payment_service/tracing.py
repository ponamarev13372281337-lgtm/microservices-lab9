import os
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import set_global_textmap
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

# Куда отправлять трейсы: Jaeger принимает их по протоколу OTLP на порту 4318
JAEGER_URL = os.getenv("JAEGER_URL", "http://jaeger:4318/v1/traces")


def setup_tracing(service_name):
    """Включает трассировку для сервиса и возвращает tracer для своих span'ов."""
    # Под этим именем сервис будет виден в Jaeger
    resource = Resource.create({"service.name": service_name})

    provider = TracerProvider(resource=resource)
    # Span'ы копятся пачками и отправляются в Jaeger в фоне
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=JAEGER_URL)))
    trace.set_tracer_provider(provider)

    # Propagation: trace_id передаётся между сервисами в заголовке traceparent (стандарт W3C)
    set_global_textmap(TraceContextTextMapPropagator())

    return trace.get_tracer(service_name)