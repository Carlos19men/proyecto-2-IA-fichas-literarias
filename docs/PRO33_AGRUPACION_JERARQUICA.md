# PRO-33 — Agrupación jerárquica de multimedia

Rama: `pro-33-agrupacion-jerarquica-multimedia` (desde `pro-32-optimizar-ingesta-graphrag`).

## Objetivo

En Admin → Nueva Ficha, permitir asignar multimedia a la **entidad raíz** del grupo (autor, mito, revista…) y, cuando aplique, a **hijos** (obras bajo autor), usando carpetas anidadas y UI de revisión.

## Matriz de viabilidad (decisión v1)

| Entidad | Multimedia en schema | Persistencia Neo4j | Jerarquía en agrupación | Decisión v1 |
|---------|---------------------|--------------------|-------------------------|-------------|
| Autor | Sí | `ASOCIADA_A` → Autor | Media de la ficha-autor | **Implementado** (raíz) |
| Obra | Sí | `ASOCIADA_A` → Obra | Subcarpeta / slot bajo autor | **Implementado** (hijo) |
| Critica | No | No | PDF/imagen de la crítica | **No aplica** — falta schema; follow-up |
| MitoLeyenda | Sí | Sí | Media del mito como raíz | **Compatible** — destino `mito` / raíz sin autor |
| Revista | Sí | Sí | Media de la revista | **Compatible** — destino `revista` |
| Antologia | Sí | Sí | Media de la antología | **Compatible** — destino `antologia` |
| Agrupacion | No | No | Poco sentido “portada de obra” | **No aplica** — follow-up largo |

## Contrato de API (`POST /api/generar-ficha-grupo`)

Cada item de `multimedia` puede incluir:

| Campo | Tipo | Notas |
|-------|------|-------|
| `nombre` | string | Requerido |
| `tipo` | string? | imagen/audio/video/pdf |
| `doc_id` | string? | PDF V2 |
| `destino` | string? | `autor` \| `obra` \| `mito` \| `revista` \| `antologia` \| `raiz` |
| `titulo_destino` | string? | Título del hijo (obra) o entidad nombrada |

- Sin `destino`: fallback Dice (obra/revista/antología) o raíz (autor / primer mito / revista).
- `destino=obra` + `titulo_destino`: adjunta a esa obra; crea stub mínimo si el LLM no la extrajo.
- `destino=critica`: ignorado en v1 (sin schema); no rompe la petición.
- PDFs en `documento_ids` siguen aportando chunks; si el mismo `doc_id` viene en `multimedia` con destino, ese destino gana y no se duplica.

## Convención de carpetas

| Ruta | Destino |
|------|---------|
| `Autor/bio.docx` | Texto del grupo |
| `Autor/retrato.jpg` | Multimedia raíz (autor) |
| `Autor/Los_piratas/portada.jpg` | Multimedia de la obra `Los_piratas` |
| `Autor/Los_piratas/libro.pdf` | PDF de esa obra |
| `MitoX/ilustracion.jpg` | Multimedia del mito (raíz) |

Segmento 1 = carpeta del grupo; segmento 2 = slot hijo (solo si hay archivo más abajo).

## Follow-ups

1. `CriticaSchema.multimedia` + `_upsert_multimedia` hacia Critica + slots UI.
2. Multimedia en Agrupacion / PublicacionAgrupacion si el negocio lo pide.
3. Sub-slots dentro de mitos (variantes).
4. Almacenamiento binario durable de imágenes (hoy `enlace` ≈ nombre de archivo).

## Verificación

```bash
pytest tests/test_merger.py tests/test_hierarchical_grouping.py -q
# Manual: Admin → Nueva Ficha → carpeta Autor/Obra/portada.jpg → revisar árbol → generar → Neo4j
```
