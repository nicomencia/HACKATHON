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

1. La agencia introduce un **prompt** que suele combinar **categoría de contenido** (ej. “vídeos del Mundial de fútbol”, “final NBA”) y **marca u objeto visual** (ej. “logo de Coca-Cola”, “lata en el banquillo”).
2. El sistema **busca en YouTube**, **ordena** los resultados y se queda con los **3 vídeos más importantes** para auditar en paralelo (configuración actual del pipeline).
3. Tres pasadas **multimodales** (una por vídeo) estiman presencia de la marca, **timecodes**, y **aproximación de fotogramas/tiempo en pantalla** (estimación del modelo, no un conteo forense frame-a-frame).
4. Un agente **sintetizador** resume: en **cuántos** de esos vídeos aparece la marca con claridad y un **agregado aproximado** de exposición en fotogramas, con caveats para el cliente.

> **Importante:** Este agente es un **asistente de primer paso**: acelera localización y evidencia cualitativa/cuasi-cuantitativa. Para **duración exacta en segundos** agregados en vídeos muy largos, un producto comercial suele combinar esto con muestreo sistemático, reglas de negocio y revisión humana en hitos críticos.

## Qué hace este agente (pipeline)

| Etapa | Rol |
|--------|-----|
| Búsqueda | A partir del mensaje del usuario, formula una query a YouTube Data API (hasta 15 resultados) mezclando **categoría + marca**. |
| Ranking | Elige los **3 vídeos más relevantes** (o menos si no hay tantos) para medir visibilidad de marca en ese contexto. |
| Auditoría en paralelo | Tres agentes multimodales analizan cada vídeo por separado: presencia de marca, segmentos, estimación de tiempo y **fotogramas aproximados**. |
| Síntesis | **Cross-Video Brand Visibility Summary**: cuántos vídeos con presencia clara, totales agregados aproximados y caveats. |

El comportamiento está definido en `prompt.py` y las descripciones de los sub-agentes en `agent.py`, alineados con este caso de uso.

## Ejemplos de prompts para demo o evaluación

- *«De los vídeos del Mundial de fútbol en YouTube, ¿en cuántos aparece el logo de Coca-Cola y cuánto dura en pantalla?»* (ejemplo de **categoría + marca**.)
- *«Audita el último stream de [canal]; busca latas de [marca] visibles en el escritorio».*
- *«Resúmenes NBA recientes: presencia visual del logo de [marca] en publicidad de banda».*

## Configuración técnica (resumen)

Misma base que el agente 05 del hackathon: Vertex (`GOOGLE_GENAI_USE_VERTEXAI`), proyecto y región GCP, y `YOUTUBE_API_KEY` para la API de YouTube. Ver el `README.md` principal del starter y `.env.example` en la raíz del bundle.

---

*Documento de caso de uso asociado al código en `agent05_youtube_highlights_agent/`.*
