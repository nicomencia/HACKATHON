# Caso de uso: Auditoría visual de product placement y patrocinios

## Sector y audiencia

- **Sector:** agencias de marketing, medios, y **marcas** que invierten en creadores de YouTube (ejemplos ilustrativos: bebidas energéticas, periféricos gaming, lifestyle deportivo).
- **Quién lo usa:** equipos de cuenta, planning, legal/compliance de patrocinios, o media intelligence que necesitan **evidencia con marca de tiempo** sin visionar manualmente vídeos largos.

## El problema que resolvemos

Las marcas pagan a creadores para que un producto **aparezca en pantalla**—a veces solo de fondo, sin mención verbal. Auditar **cuánto tiempo** o **en qué momentos** el objeto o la marca es realmente visible en un directo o un vídeo de **duración larga** (por ejemplo, horas) es:

- **Costoso en tiempo** si lo hace una persona cuadro a cuadro.
- **Subjetivo y poco escalable** cuando hay muchas piezas, muchos creadores o renovaciones de campaña.
- **Difícil de documentar** para informes de ROI o reuniones con el cliente si no hay capturas y timecodes consistentes.

En otras palabras: medir **exposición visual real** no debería depender de un analista humano rebobinando durante horas.

## El producto (visión B2B)

Un **SaaS de auditoría de ROI visual** (o módulo dentro de una suite de medición de campañas):

1. La agencia o la marca introduce un **prompt de auditoría** en lenguaje natural, por ejemplo:  
   *«Encuentra los momentos en los que aparece una lata de Red Bull sobre el escritorio»*  
   o *«Momentos con el logo de Razer claramente visible en el monitor»*.
2. El sistema localiza el **vídeo de YouTube** relevante (búsqueda + selección del mejor candidato).
3. Un modelo **multimodal** analiza el vídeo con foco **visual** (presencia del objeto/marca en encuadre), no en “de qué habla” el youtuber salvo que ayude a desambiguar.
4. La salida incluye **timecodes**, enlace con salto a segundo (`?t=…`), **confianza** y texto explicativo—apto para informes y seguimiento de campaña.

> **Importante:** Este agente es un **asistente de primer paso**: acelera localización y evidencia cualitativa/cuasi-cuantitativa. Para **duración exacta en segundos** agregados en vídeos muy largos, un producto comercial suele combinar esto con muestreo sistemático, reglas de negocio y revisión humana en hitos críticos.

## Qué hace este agente (pipeline)

| Etapa | Rol |
|--------|-----|
| Búsqueda | Traduce el brief de auditoría en una consulta a YouTube Data API y obtiene candidatos. |
| Ranking | Elige **un** vídeo óptimo para auditar según el brief (formato, título, canal, plausibilidad de exposición en pantalla). |
| Análisis multimodal | Inspecciona el vídeo de forma **orientada a fotogramas / presencia visual** y devuelve un **Informe de auditoría de placement visual** con momento principal y, si aplica, avistamientos adicionales. |

El comportamiento está definido en `prompt.py` y las descripciones de los sub-agentes en `agent.py`, alineados con este caso de uso.

## Ejemplos de prompts para demo o evaluación

- *«Audita el último stream de [canal]; busca latas de [marca] visibles en el escritorio».*
- *«En este review de [producto], ¿dónde se ve claramente la caja de [marca] en segundo plano?».*
- *«Momentos con el logo [X] en la sudadera del presentador».*

## Configuración técnica (resumen)

Misma base que el agente 05 del hackathon: Vertex (`GOOGLE_GENAI_USE_VERTEXAI`), proyecto y región GCP, y `YOUTUBE_API_KEY` para la API de YouTube. Ver el `README.md` principal del starter y `.env.example` en la raíz del bundle.

---

*Documento de caso de uso asociado al código en `agent05_youtube_highlights_agent/`.*
