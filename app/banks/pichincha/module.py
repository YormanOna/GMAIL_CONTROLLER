"""Modulo independiente de Banco Pichincha (validacion, clasificacion, limpieza y parsers)."""

from banks.base import BankModule, normalize_for_match
from banks.pichincha.cleaner import PichinchaTransferCleaner
from banks.pichincha.kv_cleaner import (
    DEBIT_ATM_WITHDRAWAL_TEMPLATE,
    DEBIT_CARD_PAYMENT_TEMPLATE,
    INTERBANK_TRANSFER_TEMPLATE,
    PichinchaKeyValueTableCleaner,
    SERVICE_PAYMENT_TEMPLATE,
)
from banks.pichincha.parsers import (
    PichinchaDebitCardParser,
    PichinchaInterbankTransferParser,
    PichinchaServicePaymentParser,
    PichinchaTransferParser,
)
from models.bank import (
    BankConfig,
    NOTIFICATION_TRANSFER_SENT,
    NOTIFICATION_UNKNOWN,
)
from models.email_message import EmailMessage

# Tipos transaccionales reconocidos de Banco Pichincha
NOTIFICATION_INTERBANK_TRANSFER = "TRANSFERENCIA_INTERBANCARIA"
NOTIFICATION_DEBIT_CARD_PAYMENT = "PAGO_TARJETA_DEBITO"
NOTIFICATION_DEBIT_ATM_WITHDRAWAL = "RETIRO_CAJERO_DEBITO"
NOTIFICATION_SERVICE_PAYMENT = "PAGO_SERVICIOS"

# Tipos no transaccionales reconocidos de Banco Pichincha
NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS = "TARJETA_DEBITO_FONDOS_INSUFICIENTES"
NOTIFICATION_CREDIT_CARD_INFO = "INFORMATIVO_TARJETA_CREDITO"
NOTIFICATION_SECURITY_OTP = "SEGURIDAD_CODIGO_OTP"


class PichinchaBankModule(BankModule):
    """Reglas de configuracion, validacion, clasificacion, limpieza y parsing de Banco Pichincha."""

    _CONFIG = BankConfig(
        code="pichincha",
        name="Banco Pichincha",
        country="EC",
        default_currency="USD",
        sender_emails=("banco@pichincha.com",),
        sender_domains=("pichincha.com",),
        subject_keywords=(
            "NOTIFICACION BANCO PICHINCHA",
            "BANCO PICHINCHA",
        ),
    )

    non_transactional_types = frozenset({
        NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS,
        NOTIFICATION_CREDIT_CARD_INFO,
        NOTIFICATION_SECURITY_OTP,
    })

    security_notification_types = frozenset({
        NOTIFICATION_SECURITY_OTP,
    })

    def __init__(self) -> None:
        debit_parser = PichinchaDebitCardParser()
        self.specific_cleaners = {
            NOTIFICATION_TRANSFER_SENT: PichinchaTransferCleaner(),
            NOTIFICATION_INTERBANK_TRANSFER: PichinchaKeyValueTableCleaner(INTERBANK_TRANSFER_TEMPLATE),
            NOTIFICATION_DEBIT_CARD_PAYMENT: PichinchaKeyValueTableCleaner(DEBIT_CARD_PAYMENT_TEMPLATE),
            NOTIFICATION_DEBIT_ATM_WITHDRAWAL: PichinchaKeyValueTableCleaner(DEBIT_ATM_WITHDRAWAL_TEMPLATE),
            NOTIFICATION_SERVICE_PAYMENT: PichinchaKeyValueTableCleaner(SERVICE_PAYMENT_TEMPLATE),
        }
        self.transaction_parsers = {
            NOTIFICATION_TRANSFER_SENT: PichinchaTransferParser(),
            NOTIFICATION_INTERBANK_TRANSFER: PichinchaInterbankTransferParser(),
            NOTIFICATION_DEBIT_CARD_PAYMENT: debit_parser,
            NOTIFICATION_DEBIT_ATM_WITHDRAWAL: debit_parser,
            NOTIFICATION_SERVICE_PAYMENT: PichinchaServicePaymentParser(),
        }

    @property
    def config(self) -> BankConfig:
        return self._CONFIG

    def _classify_valid_email(self, email: EmailMessage) -> tuple[str, bool, str]:
        """Clasifica notificaciones validadas de Banco Pichincha usando clean_content y asunto.

        Orden de prioridad estricto:
        1. Notificaciones de seguridad (OTP) y rechazos/fallos (fondos insuficientes).
        2. Notificaciones informativas no transaccionales.
        3. Notificaciones transaccionales con evidencia positiva de exito.
        4. DESCONOCIDA cuando no hay evidencia suficiente.
        """
        content_norm = normalize_for_match(email.clean_content)
        subject_norm = normalize_for_match(email.subject)
        if not content_norm:
            return (
                NOTIFICATION_UNKNOWN,
                False,
                "El correo validado de Banco Pichincha no contiene texto limpio clasificable.",
            )

        # 1. Prioridad maxima: seguridad (OTP) — nunca propagar contenido ni codigo.
        if (
            "codigo de seguridad" in subject_norm
            or "informacion codigo de seguridad" in content_norm
            or "el codigo de seguridad para realizar tu transaccion" in content_norm
        ):
            return (
                NOTIFICATION_SECURITY_OTP,
                False,
                "Notificacion de seguridad (codigo temporal). No representa un movimiento financiero.",
            )

        # 2. Prioridad alta: rechazos / fondos insuficientes (antes de cualquier regla de pago).
        if (
            "fondos insuficientes" in content_norm
            or "falta de fondos" in content_norm
            or "no se pudo procesar el pago" in content_norm
        ):
            return (
                NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS,
                False,
                "Notificacion de pago rechazado por fondos insuficientes. No representa un movimiento.",
            )

        # 3. Informativos no transaccionales (emision/solicitud de tarjeta de credito).
        if (
            "tarjetas de credito" in content_norm
            and ("esta lista" in content_norm or "resumen de tu solicitud" in content_norm)
        ):
            return (
                NOTIFICATION_CREDIT_CARD_INFO,
                False,
                "Notificacion informativa de tarjeta de credito. No representa un movimiento financiero.",
            )

        # 4. Transaccionales con evidencia positiva de ejecucion exitosa:
        # 4a. Transferencia enviada (plantilla ya soportada con limpiador + parser)
        if (
            "transferencia exitosa" in content_norm
            and "realizaste una transferencia" in content_norm
        ):
            return (
                NOTIFICATION_TRANSFER_SENT,
                True,
                "Notificacion de transferencia enviada identificada en contenido limpio.",
            )

        # 4b. Transferencia interbancaria / DeUna (soportada desde Fase 4.7.3)
        if (
            "transferencia" in content_norm
            and "pago realizado correctamente" in content_norm
            and "cuenta acreditada" in content_norm
        ):
            return (
                NOTIFICATION_INTERBANK_TRANSFER,
                True,
                "Notificacion de transferencia interbancaria identificada en contenido limpio.",
            )

        # 4c. Retiro en cajero automatico con Tarjeta de Debito (soportado desde Fase 4.7.4)
        if (
            "tarjetas de debito" in content_norm
            and "retiro realizado con exito" in content_norm
        ):
            return (
                NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
                True,
                "Notificacion de retiro en cajero con tarjeta de debito identificada.",
            )

        # 4d. Pago exitoso con Tarjeta de Debito (soportado desde Fase 4.7.4)
        if (
            "tarjetas de debito" in content_norm
            and "pago exitoso" in content_norm
            and "tu pago con tu tarjeta de debito" in content_norm
        ):
            return (
                NOTIFICATION_DEBIT_CARD_PAYMENT,
                True,
                "Notificacion de pago exitoso con tarjeta de debito identificada.",
            )

        # 4e. Pago de servicios (soportado desde Fase 4.7.5)
        if (
            "pago de servicios" in content_norm
            and "el pago se realizo con exito" in content_norm
        ):
            return (
                NOTIFICATION_SERVICE_PAYMENT,
                True,
                "Notificacion de pago de servicios identificada.",
            )

        return (
            NOTIFICATION_UNKNOWN,
            False,
            "Tipo de notificacion de Banco Pichincha no reconocido.",
        )
