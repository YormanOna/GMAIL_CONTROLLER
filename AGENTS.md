# FinTrack — Reglas Permanentes de Arquitectura

Este documento define los principios arquitectónicos permanentes que deben respetarse en todas las fases del desarrollo de FinTrack (`app/`).

## Principio permanente de arquitectura

> **Desarrollar para un banco, diseñar para múltiples bancos.**

Aunque inicialmente se trabaja únicamente con Banco Pichincha, toda decisión de diseño debe permitir incorporar nuevos bancos creando y registrando su módulo independiente, sin modificar el flujo general ni dispersar condicionales específicos por el proyecto.

## Reglas obligatorias para todas las fases

1. **Selección explícita por el usuario**: El usuario selecciona la etiqueta de Gmail y el banco asociado a dicha etiqueta. La etiqueta determina qué mensajes procesar; el banco seleccionado determina cómo procesarlos.
2. **Registro dinámico**: Las opciones de bancos disponibles se generan dinámicamente desde `BankRegistry`.
3. **Independencia de infraestructura**: `GmailService`, `EmailProcessor` y `EmailCleaner` deben permanecer completamente independientes de cualquier lógica bancaria.
4. **Encapsulación por banco y tipo de notificación**: Cada banco debe disponer de su propio módulo o paquete independiente (`app/banks/<banco>/`) con sus propias reglas de validación, clasificación, limpieza específica y parsing. El tipo de notificación clasificado determina qué limpiador específico y qué parser utilizar dentro de cada banco.
5. **Separación de limpieza**: La limpieza genérica (`EmailCleaner`) y la limpieza específica de cada banco son responsabilidades diferentes.
6. **Extensibilidad sin modificar el núcleo**: La incorporación de nuevos bancos o nuevos tipos de notificación no debe requerir modificar el flujo general del sistema (`BankFlowService`, `GmailService`, `EmailProcessor`).
7. **Múltiples etiquetas por banco**: Un mismo banco puede tener múltiples etiquetas de Gmail asociadas (`BankLabelMapping`), identificadas siempre por `label_id` de Gmail y nunca únicamente por el nombre de la etiqueta.
8. **Conservación del contenido original**: Conservar siempre `original_content` (`raw_plain` / `raw_html`) para futuras etapas de limpieza específica y parsing.
9. **Uso restringido de `snippet`**: Utilizar `snippet` únicamente como vista previa; nunca como fuente principal de extracción bancaria.
10. **Identificación única por `email_id`**: Utilizar `email_id` para identificar mensajes y futuros movimientos; nunca utilizar `thread_id` como identificador único, ya que distintos correos bancarios pueden compartir la misma conversación de Gmail.
11. **Fechas diferenciadas**: Diferenciar siempre la fecha y hora del correo (`date_header`, `email_date`, `internal_date_ms`) de la fecha y hora real de la transacción bancaria.
12. **Desarrollo incremental estricto**: No anticipar funcionalidades, parsers, bases de datos, interfaces gráficas ni dependencias correspondientes a fases posteriores.
