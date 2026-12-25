"""Datadog APM tracing. `asgi.py` imports this module before any library it should trace."""

import os
from typing import List, Optional

from config import ENVIRONMENT, KLIPY_API_KEY

# The tracer reads these when it's first imported. `config` has loaded `.env` by now, so each can be overridden there.
os.environ.setdefault("DD_SERVICE", "broiestbot")
os.environ.setdefault("DD_ENV", ENVIRONMENT or "development")
os.environ.setdefault("DD_TRACE_ENABLED", "true" if ENVIRONMENT == "production" else "false")
# Every outbound request goes to somebody else's server, which has no use for our trace IDs.
os.environ.setdefault("DD_TRACE_PROPAGATION_STYLE_INJECT", "none")

from ddtrace.trace import Span, TraceFilter, tracer  # noqa: E402


class CredentialFilter(TraceFilter):
    """Scrub the Klipy key, which sits in the URL path where Datadog's query string redaction misses it."""

    def process_trace(self, trace: List[Span]) -> Optional[List[Span]]:
        """
        Redact the key from the tags of a finished trace.

        :param List[Span] trace: Spans about to be sent to the Datadog Agent.

        :returns: Optional[List[Span]]
        """
        if KLIPY_API_KEY:
            for span in trace:
                for tag, value in span.get_tags().items():
                    if KLIPY_API_KEY in value:
                        span.set_tag(tag, value.replace(KLIPY_API_KEY, "[redacted]"))
        return trace


if tracer.enabled:
    tracer.configure(trace_processors=[CredentialFilter()])
    import ddtrace.auto  # noqa: E402,F401
