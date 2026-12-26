"""HMACA: the architecture describing and testing itself.

The registry in this package is not a wish list. Every team names the modules it
is made of, and every claim about a team is backed by a probe that runs against
the live code when :func:`app.hmaca.discovery.inspect` is called. A team whose
probes pass is ``VERIFIED`` for exactly the scope the probes cover, which is
recorded alongside it; a team without probes stays ``REGISTERED``.
"""
