"""Registro centralizado de bancos disponibles (BankRegistry)."""

from banks.base import BankModule


class BankRegistry:
    """Mantiene el catalogo dinamico de modulos bancarios registrados."""

    def __init__(self) -> None:
        self._modules: dict[str, BankModule] = {}

    def register(self, module: BankModule) -> None:
        """Registra un modulo bancario por su codigo unico."""
        code = module.config.code.strip().lower()
        if not code:
            raise ValueError("El codigo del banco no puede estar vacio.")
        if code in self._modules:
            raise ValueError(f"El banco '{code}' ya se encuentra registrado.")
        self._modules[code] = module

    def get(self, bank_code: str) -> BankModule:
        """Obtiene el modulo bancario correspondiente al codigo indicado."""
        code = bank_code.strip().lower()
        if code not in self._modules:
            raise KeyError(f"El banco '{bank_code}' no esta registrado.")
        return self._modules[code]

    def has_bank(self, bank_code: str) -> bool:
        return bank_code.strip().lower() in self._modules

    def list_banks(self) -> list[BankModule]:
        """Devuelve los bancos registrados ordenados alfabeticamente por nombre."""
        return sorted(self._modules.values(), key=lambda mod: mod.config.name.casefold())
