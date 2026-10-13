"""Verifica citazioni: controllo automatico di norme e sentenze su fonti pubbliche."""

import truststore

# Sui Mac dietro un proxy aziendale il traffico HTTPS è ri-firmato: usare i certificati
# del Portachiavi di macOS (come Safari) invece di quelli inclusi in Python.
truststore.inject_into_ssl()

__version__ = "1.0.0"
