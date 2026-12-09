"""Capa modular de bancos de FinTrack."""

from banks.base import BankModule
from banks.pichincha import PichinchaBankModule
from banks.registry import BankRegistry


def create_default_registry() -> BankRegistry:
    """Crea el registro por defecto (actualmente solo Banco Pichincha)."""
    registry = BankRegistry()
    registry.register(PichinchaBankModule())
    return registry


__all__ = [
    "BankModule",
    "BankRegistry",
    "PichinchaBankModule",
    "create_default_registry",
]
