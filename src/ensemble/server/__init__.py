"""Ensemble server: storage, domain services, conflict engine and the HTTP API.

Import the app factory explicitly (``from ensemble.server.app import create_app``) so that importing
lightweight server modules (e.g. the conflict engine) never pulls in the web framework.
"""
