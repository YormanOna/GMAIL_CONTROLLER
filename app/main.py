"""Punto de entrada principal por consola de FinTrack (Fase 4.6).

Totalmente agnostico de bancos especificos y operable sin conexion a Gmail
cuando se seleccionan archivos RAW locales.
"""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import (
    DB_FILE,
    DEFAULT_CONSOLE_BATCH_LIMIT,
    EXPORTS_DIR,
    PARSER_VERSION,
    SYNC_DEFAULT_BACKFILL_BATCH_SIZE,
    SYNC_DEFAULT_POLL_SECONDS,
)
from models.bank import BankLabelMapping
from models.transaction import BatchRunResult, ParseStatus
from services.bank_service import BankFlowService
from services.gmail_service import GmailService
from services.import_service import ImportService
from services.own_account_service import OwnAccountService
from services.sync_service import SyncCycleReport, SyncPolicy, SyncService
from storage.database import SQLiteDatabase
from storage.repositories.account_repo import AccountRepository
from storage.repositories.sync_checkpoint_repo import SyncCheckpointRepository
from storage.repositories.transaction_repo import TransactionRepository


def _select_index(items: list, prompt: str):
    choice = input(prompt).strip()
    if choice == "0":
        return None
    try:
        idx = int(choice)
    except ValueError:
        print("[ERROR] Ingresa un numero valido.")
        return None
    if not 1 <= idx <= len(items):
        print("[ERROR] Opcion fuera de rango.")
        return None
    return items[idx - 1]


def _ask_limit(default: int = DEFAULT_CONSOLE_BATCH_LIMIT) -> int:
    raw = input(f"\nCantidad maxima de mensajes a procesar [predeterminado {default}]: ").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        if value <= 0:
            raise ValueError
        return value
    except ValueError:
        print(f"[INFO] Valor no valido; se utilizara el predeterminado ({default}).")
        return default


def _print_summary(result: BatchRunResult) -> None:
    s = result.summary
    print("\n" + "=" * 72)
    print(f"RESUMEN DE PROCESAMIENTO | RUN ID: {result.run_id}")
    print("=" * 72)
    print(f"  Fuente:                  {result.source}")
    print(f"  Etiqueta:                {result.mapping.label_name} (ID: {result.mapping.label_id})")
    print(f"  Banco:                   {result.mapping.bank_code}")
    print(f"  Estado del lote:         {s.status.value}")
    print(f"  Correos recibidos:       {s.total_received}")
    print(f"  Incluidos tras limite:   {s.within_limit}")
    print(f"  Unicos procesados:       {s.unique_processed}")
    print(f"  Ocurrencias duplicadas:  {s.duplicate_occurrences}")
    print(f"  Movimientos validos:     {s.valid_transactions}")
    print(f"  No transaccionales:      {s.skipped_non_transactional}")
    print(f"  Omitidos (no listos):    {s.skipped_not_ready}")
    print(f"  Incompatibles:           {s.skipped_incompatible}")
    print(f"  No soportados:           {s.unsupported_type}")
    print(f"  Errores de parsing:      {s.parse_errors}")
    print(f"  Errores procesamiento:   {s.processing_errors}")
    print("-" * 72)
    print("  Totales exactos (Decimal) por moneda y direccion:")
    if s.totals_by_currency_direction:
        for currency, dirs in sorted(s.totals_by_currency_direction.items()):
            for direction, amount in sorted(dirs.items()):
                print(f"    - {currency} / {direction}: {amount}")
    else:
        print("    (Sin movimientos validos)")
    print("=" * 72)


def _interactive_post_menu(flow: BankFlowService, result: BatchRunResult) -> None:
    while True:
        print("\nOpciones de consulta y exportacion:")
        print("  [1] Ver movimientos validos")
        print("  [2] Ver omitidos, incompatibles y no soportados")
        print("  [3] Ver errores y advertencias")
        print("  [4] Exportar resultados financieros (JSON, CSV y TXT)")
        print("  [0] Salir")

        option = input("\nSelecciona una opcion: ").strip()
        if option == "0":
            print("Fin de la sesion.")
            return
        elif option == "1":
            print(f"\n--- MOVIMIENTOS VALIDOS ({len(result.transactions)}) ---")
            if not result.transactions:
                print("  (Ninguno)")
            for idx, tx in enumerate(result.transactions, start=1):
                print(
                    f"  #{idx:02d} | email_id={tx.email_id} | {tx.amount} {tx.currency} ({tx.currency_source.value}) | "
                    f"{tx.direction.value} | fecha_tx={tx.transaction_date} | {tx.source_account} -> {tx.destination_account} | "
                    f"ref={tx.reference} | concepto={tx.description or '(vacio)'}"
                )
        elif option == "2":
            omitted = [
                r for r in result.parse_results
                if r.status in {
                    ParseStatus.SKIPPED_NON_TRANSACTIONAL,
                    ParseStatus.SKIPPED_NOT_READY,
                    ParseStatus.SKIPPED_INCOMPATIBLE,
                    ParseStatus.UNSUPPORTED_TYPE,
                }
            ]
            print(f"\n--- OMITIDOS / INCOMPATIBLES / NO SOPORTADOS ({len(omitted)}) ---")
            if not omitted:
                print("  (Ninguno)")
            for item in omitted:
                detail = "; ".join(item.errors) if item.errors else "Sin detalle"
                print(f"  - email_id={item.email_id} | {item.status.value} | tipo={item.notification_type} | {detail}")
        elif option == "3":
            parse_errs = [r for r in result.parse_results if r.status == ParseStatus.PARSE_ERROR]
            print(f"\n--- ERRORES DE PARSING ({len(parse_errs)}) ---")
            for item in parse_errs:
                print(f"  - email_id={item.email_id} | {'; '.join(item.errors)}")
            print(f"\n--- ERRORES GENERALES ({len(result.processing_errors)}) ---")
            for err in result.processing_errors:
                print(f"  - email_id={err['email_id']} | {err['stage']} | {err['error']}")
            print(f"\n--- ADVERTENCIAS ({len(result.summary.warnings)}) ---")
            for warn in result.summary.warnings:
                print(f"  - {warn}")
        elif option == "4":
            json_path, csv_path, txt_path = flow.export_financial_results(result)
            print("\n[OK] Exportaciones financieras generadas (mismo run_id):")
            print(f"  JSON: {json_path}")
            print(f"  CSV:  {csv_path}")
            print(f"  TXT:  {txt_path}")
            print("  Nota: JSON es la representacion canonica; las hojas de calculo pueden reformatear CSV.")
        else:
            print("[INFO] Opcion no valida.")


def _open_sqlite_db() -> SQLiteDatabase:
    db = SQLiteDatabase(DB_FILE)
    db.initialize()
    return db


def _select_bank_from_registry(registry) -> str | None:
    banks = registry.list_banks()
    print("\nBancos disponibles (BankRegistry):")
    for idx, mod in enumerate(banks, start=1):
        print(f"  [{idx}] {mod.config.name} ({mod.config.code})")
    print("  [0] Cancelar")
    selected = _select_index(banks, "\nSelecciona un banco: ")
    return selected.config.code if selected is not None else None


def _select_sqlite_account(account_repo: AccountRepository):
    accounts = account_repo.list_gmail_accounts()
    if not accounts:
        print("\n[INFO] Aun no hay cuentas registradas en SQLite.")
        return None
    if len(accounts) == 1:
        return accounts[0]
    print("\nCuentas en SQLite:")
    for idx, acc in enumerate(accounts, start=1):
        print(f"  [{idx}] ID={acc.id} | {acc.email_address}")
    print("  [0] Cancelar")
    return _select_index(accounts, "\nSelecciona la cuenta: ")


def _print_import_report(report) -> None:
    print("\n[OK] Importacion a SQLite completada:")
    print(f"  Fuente:              {report.source}")
    print(f"  Cuenta (id/email):   {report.account_id} / {report.account_email}")
    print(f"  Run ID:              {report.run_id}")
    print(f"  Correos (nuevos/ex): {report.emails_inserted} / {report.emails_existing}")
    print(
        f"  Movimientos SQLite:  +{report.transactions_inserted} nuevos | "
        f"{report.transactions_updated} actualizados | "
        f"{report.transactions_skipped_existing} existentes omitidos"
    )
    print(
        f"  Conciliacion:        INTERNAL_OWN={report.internal_own_count} | "
        f"EXTERNAL_OUTFLOW={report.external_outflow_count} | "
        f"EXTERNAL_INFLOW={report.external_inflow_count} | "
        f"UNKNOWN={report.unknown_count}"
    )


def _sqlite_menu(registry) -> None:
    db = _open_sqlite_db()
    try:
        account_repo = AccountRepository(db)
        tx_repo = TransactionRepository(db)
        own_service = OwnAccountService(db, tx_repo=tx_repo)
        flow = BankFlowService(registry=registry, db=db, parser_version=PARSER_VERSION)
        importer = ImportService(db=db, flow=flow)

        while True:
            print("\n" + "=" * 72)
            print("   FINTRACK - CONSULTA SQLITE Y CUENTAS PROPIAS (SIN CONEXION)")
            print("=" * 72)
            print(f"Base SQLite: {DB_FILE}")
            print("  [1] Importar archivo RAW local a SQLite")
            print("  [2] Importar exportacion JSON de movimientos a SQLite")
            print("  [3] Registrar cuenta propia")
            print("  [4] Registrar tarjeta propia")
            print("  [5] Configurar completitud de cuentas y reconciliar movimientos")
            print("  [6] Consultar movimientos paginados y totales por relacion")
            print("  [0] Salir")

            choice = input("\nOpcion SQLite: ").strip()
            if choice == "0":
                return

            if choice == "1":
                raw_files = sorted(EXPORTS_DIR.glob("raw_*.json")) if EXPORTS_DIR.exists() else []
                if not raw_files:
                    print(f"[INFO] No hay archivos raw_*.json en {EXPORTS_DIR}.")
                    continue
                for idx, path in enumerate(raw_files, start=1):
                    print(f"  [{idx}] {path.name}")
                print("  [0] Cancelar")
                chosen_file = _select_index(raw_files, "\nSelecciona archivo RAW: ")
                if chosen_file is None:
                    continue
                bank_code = _select_bank_from_registry(registry)
                if not bank_code:
                    continue
                report = importer.import_from_raw_file(chosen_file, bank_code=bank_code)
                _print_import_report(report)

            elif choice == "2":
                json_files = sorted(EXPORTS_DIR.glob("transactions_*.json")) if EXPORTS_DIR.exists() else []
                if not json_files:
                    print(f"[INFO] No hay exportaciones transactions_*.json en {EXPORTS_DIR}.")
                    continue
                for idx, path in enumerate(json_files, start=1):
                    print(f"  [{idx}] {path.name}")
                print("  [0] Cancelar")
                chosen_file = _select_index(json_files, "\nSelecciona exportacion JSON: ")
                if chosen_file is None:
                    continue
                acc_hint = input("Email de cuenta asociada (opcional, Enter=auto): ").strip() or None
                report = importer.import_from_transactions_json(chosen_file, account_email=acc_hint)
                _print_import_report(report)

            elif choice == "3":
                bank_code = _select_bank_from_registry(registry)
                if not bank_code:
                    continue
                acc_type = input("Tipo de cuenta (CHECKING/SAVINGS/CREDIT_LINE/OTHER): ").strip().upper()
                masked = input("Numero enmascarado o ultimos digitos (ej. ******1100): ").strip()
                alias = input("Alias opcional: ").strip() or None
                currency = input("Moneda [USD]: ").strip().upper() or "USD"
                rec = own_service.register_account(
                    bank_code=bank_code,
                    account_type=acc_type,
                    account_number_masked=masked,
                    alias=alias,
                    currency=currency,
                )
                print(
                    f"[OK] Cuenta registrada: id={rec.id} | {rec.bank_code} | "
                    f"{rec.account_type} | {rec.account_number_masked} (last4={rec.last4})"
                )

            elif choice == "4":
                bank_code = _select_bank_from_registry(registry)
                if not bank_code:
                    continue
                card_type = input("Tipo de tarjeta (DEBIT_CARD/CREDIT_CARD): ").strip().upper()
                masked = input("Tarjeta enmascarada (ej. ************8197): ").strip()
                alias = input("Alias opcional: ").strip() or None
                accounts = own_service.list_accounts(bank_code=bank_code)
                linked_id = None
                if accounts:
                    print("\nCuentas propias disponibles para vincular (0=ninguna):")
                    for idx, acc in enumerate(accounts, start=1):
                        print(f"  [{idx}] id={acc.id} | {acc.account_type} | {acc.account_number_masked}")
                    print("  [0] Sin vincular")
                    picked = _select_index(accounts, "Selecciona cuenta subyacente: ")
                    if picked is not None:
                        linked_id = picked.id
                card = own_service.register_card(
                    bank_code=bank_code,
                    card_type=card_type,
                    card_number_masked=masked,
                    alias=alias,
                    linked_own_account_id=linked_id,
                )
                print(
                    f"[OK] Tarjeta registrada: id={card.id} | {card.card_type} | "
                    f"{card.card_number_masked} | cuenta_vinculada={card.linked_own_account_id}"
                )

            elif choice == "5":
                bank_code = _select_bank_from_registry(registry)
                if bank_code:
                    ans = input(f"Confirmas que el registro propio de '{bank_code}' esta completo? [s/N]: ").strip().lower()
                    own_service.set_own_accounts_complete(bank_code, ans in {"s", "si", "y", "yes"})
                acc = _select_sqlite_account(account_repo)
                if acc is None:
                    continue
                rep = own_service.reconcile_account_transactions(acc.id)
                print(
                    f"[OK] Reconciliacion ({acc.email_address}): evaluados={rep.total_evaluated} | "
                    f"INTERNAL_OWN={rep.internal_own} | EXTERNAL_OUTFLOW={rep.external_outflow} | "
                    f"EXTERNAL_INFLOW={rep.external_inflow} | UNKNOWN={rep.unknown} | "
                    f"ambiguos={rep.ambiguous_matches}"
                )

            elif choice == "6":
                acc = _select_sqlite_account(account_repo)
                if acc is None:
                    continue
                total_tx = tx_repo.count_transactions(acc.id)
                print(f"\nTotal movimientos en SQLite para {acc.email_address}: {total_tx}")
                rel_summary = own_service.summarize_by_relationship(acc.id)
                for rel, currencies in sorted(rel_summary.items()):
                    pairs = ", ".join(
                        f"{curr} {d}={amt}"
                        for curr, dirs in sorted(currencies.items())
                        for d, amt in sorted(dirs.items())
                    )
                    print(f"  - {rel}: {pairs}")
                page_size = _ask_limit(10)
                offset = 0
                while True:
                    rows = tx_repo.list_transactions_page(acc.id, limit=page_size, offset=offset)
                    if not rows:
                        print("[INFO] No hay mas registros en esta pagina.")
                        break
                    print(f"\nPagina (offset={offset}, mostrados={len(rows)}):")
                    for r in rows:
                        print(
                            f"  #{r['id']} | {r['transaction_date']} | {r['notification_type']} | "
                            f"{r['amount']} {r['currency']} | rel={r['account_relationship']} | "
                            f"src={r['source_account_masked']} -> "
                            f"dst={r['destination_account_masked'] or r['merchant'] or r['atm_location'] or r['service_provider'] or '-'}"
                        )
                    more = input("\nVer siguiente pagina? [s/N]: ").strip().lower()
                    if more not in {"s", "si", "y", "yes"}:
                        break
                    offset += page_size
            else:
                print("[INFO] Opcion no valida.")
    finally:
        db.close()


def _print_sync_cycle_report(report: SyncCycleReport, *, cycle_num: int | None = None) -> None:
    prefix = f"[Ciclo #{cycle_num}] " if cycle_num is not None else ""
    print(
        f"\n[OK] {prefix}Sincronizacion ({report.account_email} | modo={report.mode} | "
        f"{report.duration_seconds:.2f}s):"
    )
    print(
        f"  Descubiertos={report.total_discovered} | Omitidos={report.total_skipped} | "
        f"Descargados/Procesados={report.total_fetched} | "
        f"Movimientos nuevos={report.total_new_transactions} | Errores={report.total_errors}"
    )
    for lr in report.label_reports:
        print(
            f"  - {lr.label_name} ({lr.bank_code}) [{lr.mode_executed} -> {lr.status}]: "
            f"+{lr.new_transactions} movs | omitidos={lr.skipped_already_processed} "
            f"| conflictos={lr.skipped_conflicts} | backfill_completo={'SI' if lr.backfill_completed else 'NO'}"
        )
        if lr.message:
            print(f"    Nota: {lr.message}")


def _auto_sync_menu(registry) -> None:
    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay sesion activa de Gmail. Ejecuta primero tests/test_02_connection.py.")
        return

    gmail.connect()
    profile = gmail.get_profile()
    account_email = str(profile.get("emailAddress") or "").strip().lower()
    if not account_email:
        print("[ERROR] No se pudo obtener el correo de la cuenta Gmail.")
        return

    db = _open_sqlite_db()
    try:
        account_repo = AccountRepository(db)
        cp_repo = SyncCheckpointRepository(db)
        acc = account_repo.get_or_create_gmail_account(account_email)
        sync_service = SyncService(
            db,
            gmail_service=gmail,
            flow=BankFlowService(registry=registry, gmail_service=gmail, db=db, parser_version=PARSER_VERSION),
            parser_version=PARSER_VERSION,
        )

        while True:
            print("\n" + "=" * 72)
            print("   FINTRACK - SINCRONIZACION AUTOMATICA GMAIL (FASE 6)")
            print("=" * 72)
            print(f"Cuenta: {acc.email_address} | Base SQLite: {DB_FILE}")
            print("  [1] Asociar / actualizar etiqueta Gmail con un banco")
            print("  [2] Ver etiquetas asociadas y estado de checkpoints")
            print("  [3] Sincronizar ahora (solo correos nuevos / recien etiquetados)")
            print("  [4] Sincronizar ahora (nuevos + bloque de correos antiguos pendientes)")
            print("  [5] Monitoreo automatico continuo (polling en consola)")
            print("  [0] Salir")

            choice = input("\nOpcion Sync: ").strip()
            if choice == "0":
                return

            if choice == "1":
                labels = gmail.get_labels(include_system=False, include_details=True)
                if not labels:
                    print("[INFO] No se encontraron etiquetas personalizadas en Gmail.")
                    continue
                print("\nEtiquetas disponibles en Gmail:")
                for idx, lbl in enumerate(labels, start=1):
                    print(f"  [{idx}] {lbl['name']} (ID: {lbl['id']} | {lbl['messages_total']} msgs)")
                print("  [0] Cancelar")
                chosen_lbl = _select_index(labels, "\nSelecciona una etiqueta: ")
                if chosen_lbl is None:
                    continue
                bank_code = _select_bank_from_registry(registry)
                if not bank_code:
                    continue
                saved = account_repo.upsert_label_mapping(
                    acc.id,
                    BankLabelMapping(
                        label_id=str(chosen_lbl["id"]),
                        label_name=str(chosen_lbl["name"]),
                        bank_code=bank_code,
                    ),
                )
                print(
                    f"[OK] Asociacion persistida: {saved.label_name} (ID={saved.label_id}) -> {saved.bank_code}"
                )

            elif choice == "2":
                mappings = account_repo.list_label_mappings(acc.id, active_only=False)
                if not mappings:
                    print("[INFO] Aun no hay etiquetas asociadas a bancos para esta cuenta.")
                    continue
                cp_map = {cp.label_mapping_id: cp for cp in cp_repo.list_checkpoints_by_account(acc.id)}
                print("\nEtiquetas configuradas y checkpoints:")
                for m in mappings:
                    cp = cp_map.get(m.id)
                    state = "ACTIVA" if m.is_active else "INACTIVA"
                    if cp is None:
                        print(f"  - [{state}] {m.label_name} ({m.label_id}) -> {m.bank_code} | sin checkpoint")
                    else:
                        print(
                            f"  - [{state}] {m.label_name} ({m.label_id}) -> {m.bank_code} | "
                            f"historyId={cp.last_history_id or '-'} | "
                            f"backfill_completo={'SI' if cp.backfill_completed else 'NO'} | "
                            f"fallos={cp.consecutive_failures} | "
                            f"ultima_sync={cp.last_synced_at_utc or '-'}"
                        )
                        if cp.last_error_summary:
                            print(f"    Ultimo error: {cp.last_error_summary}")

            elif choice == "3":
                mappings = account_repo.list_label_mappings(acc.id, active_only=True)
                if not mappings:
                    print("[INFO] Asocia primero al menos una etiqueta en la opcion [1].")
                    continue
                report = sync_service.sync_account(acc.email_address, mode="incremental")
                _print_sync_cycle_report(report)

            elif choice == "4":
                mappings = account_repo.list_label_mappings(acc.id, active_only=True)
                if not mappings:
                    print("[INFO] Asocia primero al menos una etiqueta en la opcion [1].")
                    continue
                batch_limit = _ask_limit(SYNC_DEFAULT_BACKFILL_BATCH_SIZE)
                drain_ans = input("Procesar todos los bloques antiguos pendientes ahora? [s/N]: ").strip().lower()
                drain = drain_ans in {"s", "si", "y", "yes"}
                policy = SyncPolicy(backfill_batch_size=batch_limit)
                report = sync_service.sync_account(
                    acc.email_address,
                    mode="auto",
                    policy=policy,
                    drain_backfill=drain,
                )
                _print_sync_cycle_report(report)

            elif choice == "5":
                mappings = account_repo.list_label_mappings(acc.id, active_only=True)
                if not mappings:
                    print("[INFO] Asocia primero al menos una etiqueta en la opcion [1].")
                    continue
                raw_sec = input(f"Intervalo en segundos [{SYNC_DEFAULT_POLL_SECONDS}]: ").strip()
                try:
                    interval = max(5, int(raw_sec)) if raw_sec else SYNC_DEFAULT_POLL_SECONDS
                except ValueError:
                    print("[ERROR] Intervalo invalido.")
                    continue
                print(
                    f"[INFO] Monitoreo activo cada {interval}s sobre {len(mappings)} etiqueta(s). "
                    "Presiona Ctrl+C para detener limpiamente."
                )
                policy = SyncPolicy(poll_interval_seconds=interval)
                sync_service.run_polling_loop(
                    acc.email_address,
                    policy=policy,
                    on_cycle=lambda idx, rep: _print_sync_cycle_report(rep, cycle_num=idx),
                )
                print("\n[INFO] Monitoreo automatico detenido.")
            else:
                print("[INFO] Opcion no valida.")
    finally:
        db.close()


def main() -> None:
    print("=" * 72)
    print("   FINTRACK - FLUJO PRINCIPAL POR CONSOLA (FASE 6)")
    print("=" * 72)
    print("\n1) Selecciona la fuente de mensajes:")
    print("  [1] Gmail en vivo")
    print("  [2] Archivo RAW local (sin conexion a Gmail)")
    print("  [3] Consultar SQLite, cuentas propias e importacion (sin conexion)")
    print("  [4] Sincronizacion automatica con Gmail (Fase 6)")
    print("  [0] Salir")

    source_choice = input("\nFuente: ").strip()
    if source_choice == "0":
        return

    registry = create_default_registry()
    if source_choice == "3":
        _sqlite_menu(registry)
        return
    if source_choice == "4":
        _auto_sync_menu(registry)
        return

    gmail = GmailService()
    flow = BankFlowService(registry=registry, gmail_service=gmail, parser_version=PARSER_VERSION)

    account_email: str | None = None
    label_id: str | None = None
    label_name: str | None = None
    local_raw_messages: list[dict] | None = None

    if source_choice == "1":
        if not gmail.has_saved_token():
            print("[ERROR] No hay sesion activa de Gmail. Ejecuta primero tests/test_02_connection.py.")
            sys.exit(1)
        gmail.connect()
        profile = gmail.get_profile()
        account_email = profile.get("emailAddress")
        print(f"\n[OK] Cuenta conectada: {account_email}")

        labels = gmail.get_labels(include_system=False, include_details=True)
        if not labels:
            print("[INFO] No se encontraron etiquetas personalizadas en Gmail.")
            return

        print("\n2) Etiquetas disponibles en Gmail:\n")
        for idx, lbl in enumerate(labels, start=1):
            print(f"  [{idx}] {lbl['name']} (ID: {lbl['id']} | {lbl['messages_total']} msgs)")
        print("  [0] Salir")

        selected_label = _select_index(labels, "\nSelecciona una etiqueta: ")
        if selected_label is None:
            return
        label_id = selected_label["id"]
        label_name = selected_label["name"]

    elif source_choice == "2":
        raw_files = sorted(EXPORTS_DIR.glob("raw_*.json")) if EXPORTS_DIR.exists() else []
        if not raw_files:
            print(f"[INFO] No se encontraron archivos raw_*.json en {EXPORTS_DIR}.")
            return

        print("\n2) Archivos RAW locales disponibles (modo sin conexion):\n")
        metas = [flow.inspect_local_raw_file(path) for path in raw_files]
        for idx, meta in enumerate(metas, start=1):
            print(
                f"  [{idx}] {meta['file_name']} | etiqueta={meta['label_name'] or 'N/A'} "
                f"(ID={meta['label_id'] or 'N/A'}) | msgs={meta['message_count']}"
            )
        print("  [0] Salir")

        selected_file = _select_index(raw_files, "\nSelecciona un archivo RAW local: ")
        if selected_file is None:
            return

        meta = flow.inspect_local_raw_file(selected_file)
        account_email = meta.get("account_email")
        label_id = meta.get("label_id") or selected_file.stem
        label_name = meta.get("label_name") or selected_file.stem

        print(
            f"\n[OK] Metadatos detectados: etiqueta='{label_name}' (ID={label_id}) | "
            f"cuenta={account_email or 'N/A'} | mensajes={meta['message_count']}"
        )
        confirm = input("Confirmar uso de esta etiqueta? [S/n]: ").strip().lower()
        if confirm in {"n", "no"}:
            print("Operacion cancelada.")
            return

        _, local_raw_messages = flow.load_local_raw_file(
            selected_file,
            expected_label_id=meta.get("label_id"),
            expected_account_email=account_email,
        )
    else:
        print("[ERROR] Fuente no valida.")
        return

    # Seleccion dinamica de banco desde BankRegistry
    banks = flow.list_available_banks()
    print("\n3) Bancos disponibles (BankRegistry):\n")
    for idx, mod in enumerate(banks, start=1):
        print(f"  [{idx}] {mod.config.name} ({mod.config.code})")
    print("  [0] Salir")

    selected_bank = _select_index(banks, "\nSelecciona el banco asociado a la etiqueta: ")
    if selected_bank is None:
        return

    mapping = flow.associate_label(
        label_id=label_id,
        label_name=label_name,
        bank_code=selected_bank.config.code,
    )
    limit = _ask_limit(DEFAULT_CONSOLE_BATCH_LIMIT)
    save_ans = input("Guardar lote procesado en SQLite local? [S/n]: ").strip().lower()
    persist_sqlite = save_ans not in {"n", "no"}

    db: SQLiteDatabase | None = None
    if persist_sqlite:
        db = _open_sqlite_db()
        flow.db = db

    try:
        print(f"\n[INFO] Ejecutando flujo completo (hasta {limit} mensajes)...")
        if source_choice == "1":
            _, result = flow.run_full_pipeline_from_gmail(
                mapping,
                account_email=account_email,
                max_messages=limit,
                persist=persist_sqlite,
            )
        else:
            result = flow.run_full_pipeline(
                local_raw_messages or [],
                mapping,
                source="local_raw",
                account_email=account_email,
                max_messages=limit,
                persist=persist_sqlite,
            )

        _print_summary(result)
        if persist_sqlite and flow.last_persistence_summary:
            p = flow.last_persistence_summary
            tx_rep = p["tx_report"]
            rec_rep = p["reconcile_report"]
            print(
                f"\n[OK] Persistido en SQLite ({DB_FILE}): "
                f"movimientos +{tx_rep.inserted} / {tx_rep.skipped_existing} existentes | "
                f"conciliacion INTERNAL_OWN={rec_rep.internal_own}, "
                f"EXTERNAL_OUTFLOW={rec_rep.external_outflow}, UNKNOWN={rec_rep.unknown}"
            )
        _interactive_post_menu(flow, result)
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    main()
