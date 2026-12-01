"""Unsafe requests carrying the app's cookies must come from the app's own origin.

An unsafe request (anything but ``GET``, ``HEAD`` and ``OPTIONS``) that carries
one of the app's cookies is refused with 403 ``CROSS_SITE_REQUEST`` unless:

* ``Sec-Fetch-Site`` is ``same-origin``; or
* its ``Origin`` is among the app's own; or
* with no ``Sec-Fetch-Site``, its ``Origin`` is the address the request was
  made to.

A request without an ``Origin`` is refused. A request carrying none of the
app's cookies passes: the plug-in platform's calls authenticate with their
tokens.

The middleware is the plug-in SDK's. It reads cookies from every ``Cookie``
header, as the session is read.
"""

from __future__ import annotations

from initiative_plugin_sdk.web.csrf import SameOriginOnly

__all__ = ["SameOriginOnly"]
