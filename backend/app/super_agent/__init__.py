"""Super Agent: an intelligence and planning layer inside the existing hierarchy.

Super Agent is not a second orchestrator. Mother Brain stays L0 and remains the
only component that turns an intent into an execution decision; Hard Risk keeps
its veto; every order still leaves through the B4 gateway. What Super Agent adds
is objective planning, entitlement-scoped delegation, bot supervision and
research governance on top of services that already exist.

Every module here reports what it can actually do. A capability whose
implementation is missing is reported as ``NOT_IMPLEMENTED`` rather than being
described as available.
"""
