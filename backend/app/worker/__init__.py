"""The build worker: a separate process that turns queued deployments into artifacts.

Run it with `python -m app.worker`. It is the only part of the platform that talks to Docker,
and it never serves HTTP.
"""
