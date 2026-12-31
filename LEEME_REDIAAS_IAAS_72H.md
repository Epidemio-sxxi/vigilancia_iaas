# REDIAAS — Prototipo de investigación de alerta de IAAS a 72 h

**Estado: experimental, no desplegable ni validado para decisiones clínicas.** Este código ilustra la metodología; no es un diagnóstico, no aprende automáticamente de cada registro capturado, no sustituye las visitas ni la vigilancia de la UVEH. No se entrenó con información de pacientes. No se exporta ningún modelo ni se producen predicciones nominales.

## Objetivo, unidad y desenlace

- Estimar, en un futuro estudio longitudinal, la ocurrencia de la **primera IAAS confirmada** del episodio durante las 72 horas posteriores a una instantánea diaria, entre pacientes hospitalizados y sin IAAS confirmada al momento índice.
- Unidad: episodio-día, una instantánea por episodio en un momento fijo (por ejemplo, 08:00 CDMX, convertido a ISO 8601 con zona). No es la cama, no es el germen, no es la tasa histórica por sector.
- Etiqueta 1: fecha de inicio documentada y adjudicada de IAAS posterior al índice, hasta 72 horas inclusive; debe pertenecer al episodio observado. Fecha de notificación/captura no reemplaza inicio clínico. Etiqueta 0: ausencia de evento y observación completa durante esas 72 horas. Primer evento existente al índice excluye esa fila y las posteriores.
- Si termina el seguimiento antes de 72 h sin evento (alta, defunción, transferencia, pérdida o final administrativo), la ventana se **censura y excluye**, nunca se asume negativa. Resultados de este prototipo caracterizan ventanas evaluables, no el riesgo absoluto en todos los hospitalizados. La exclusión puede ser informativa (sesgo de selección); antes de uso clínico se debe estudiar un modelo de riesgos competidores/tiempo al evento o estimación ajustada por censoramiento, con evaluación de altas y defunciones.

El acumulado INOSO de IAAS confirmadas por sí solo **no sirve para entrenar**: carece de hospitalizaciones sin IAAS y persona-tiempo en riesgo. El PHEDS/censo diario podría aportar la cohorte; habría que recuperar y cotejar episodios y desenlaces completos, sin asignar al paciente actual una IAAS histórica por cama.

## Contrato del CSV privado de investigación

Columnas exactas (ninguna adicional). Verificar previamente que la cohorte sea íntegra, pseudonimizada, autorizada y contenga población hospitalizada con y sin IAAS, no únicamente una selección de infectados. No incluir nombres, NSS, agregados médicos, números de expediente, número de cama, texto libre o cualquier identificador directo.

```csv
episode_key,admission_at,index_at,discharge_at,followup_at,first_iaas_at,base_asof_at,devices_asof_at,pap_asof_at,outcome_confirmed,age_years,cvc_present,urinary_catheter,mechanical_ventilation,pap_adherence
```

| Variable | Tipo / definición | Momento válido |
|---|---|---|
| `episode_key` | Seudónimo aleatorio único del episodio de hospitalización, 12–80 caracteres, inicia en letra. No usar el NSS ni su hash sin protección; llave de enlace custodiada por UVEH fuera del repositorio, nunca compartida. | Línea de base, estable durante episodio; no es característica del modelo. |
| `admission_at` | Ingreso real al episodio, timestamp obligatorio. | No posterior al índice. |
| `index_at` | Instantánea diaria del riesgo, timestamp obligatorio. Una fila por episodio y fecha UTC. Mantener hora fija local y documentar su conversión. | Durante hospitalización y anterior al fin observado. |
| `discharge_at` | Egreso/alta/defunción/transferencia que finaliza el episodio; timestamp o vacío si aún no ocurre o no se conoce. | Solo etiqueta/censura; no entra a X. |
| `followup_at` | Hasta cuándo se verificó vigilancia y ausencia/presencia de IAAS en hospitalización; obligatorio, no significa fecha actual si no hubo revisión efectiva. | Solo etiqueta/censura; se utiliza el mínimo con egreso. |
| `first_iaas_at` | Inicio documentado de la primera IAAS adjudicada como confirmada en el episodio; vacío para episodio sin IAAS verificada durante seguimiento. | Solo etiqueta, nunca característica; dentro del periodo observado. |
| `outcome_confirmed` | 1: IAAS confirmada con fecha de inicio; 0: no se confirmó IAAS en periodo efectivamente observado. No codificar sospecha ni ausencia de captura como 0; episodios de adjudicación incierta deben excluirse justificadamente. | Resultado retrospectivo para etiqueta, nunca característica. |
| `age_years` | Edad en años, 0–120, vacío si no conocida. | Medición/disponibilidad estrictamente anterior al índice; `base_asof_at` obligatorio si existe valor. |
| `base_asof_at` | Momento de disponibilidad verificable de edad. | Estrictamente anterior al índice. |
| `cvc_present` | 1 presente, 0 ausencia documentada; vacío desconocido. | Consta presente/ausente antes del índice y en este episodio, `devices_asof_at`. |
| `urinary_catheter` | 1 presente, 0 ausencia documentada; vacío desconocido. | Idéntica condición de disponibilidad. |
| `mechanical_ventilation` | 1 presente, 0 ausencia documentada; vacío desconocido. | Idéntica condición de disponibilidad. |
| `devices_asof_at` | Fecha de disponibilidad del bloque de dispositivos. Si las variables provinieron de notas con distintos momentos, registrar el más tardío de todos los valores usados, no la fecha de colocación retrospectivamente documentada. | Desde ingreso y antes del índice, obligatoria si algún dispositivo está medido. |
| `pap_adherence` | Proporción 0–1 de cumplimiento de PAP **del mismo episodio**, según versión y elegibilidad homogénea del paquete; vacío si no se midió, no aplica o no pudo enlazarse. No es 0 por falta de medición. | Valor disponible antes del índice, según `pap_asof_at`. |
| `pap_asof_at` | Fecha/hora del PAP verificable; si el dato fue transcrito después, usar disponibilidad posterior. | Desde ingreso y antes del índice, obligatoria si PAP informado. |

Todas las fechas deben usar ISO 8601 con zona explícita (`2026-12-30T08:00:00-06:00`, o UTC con `Z`). Fecha sin hora no permite ordenar medición vs evento dentro del día: resolver con una regla conservadora en protocolo (p. ej. usar solo información demostrablemente disponible el día anterior), no asignar horas ficticias. Las variables de desenlace deben ser iguales en todas las filas del mismo episodio; el programa corta seguimiento individual al primer evento.

**PAPs:** no enlazar por cama y día sin cotejar paciente/episodio, ya que las camas cambian. Guardar paquete evaluado, versión, denominadores y marcas temporales en la base interna; el insumo de este prototipo solo recibe la proporción comparable, retrospectivamente trazable. Evaluar si conviene `lag` de 24–48 h, especialmente si un PAP fue tomado por sospecha de infección. La evaluación no se realiza para todos los hospitalizados, por lo que su ausencia puede ser informativa y producir sesgo de selección. Evaluar dos modelos (con/sin PAP) en la misma cohorte y futuro periodo antes de atribuirle valor incremental. No interpretar asociación como causalidad.

## Ejecución reproducible

Python 3.12; versiones probadas: pandas 2.2.3, NumPy 2.3.5, scikit-learn 1.8.0. Instalar en entorno aislado:

```bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install pandas==2.2.3 numpy==2.3.5 scikit-learn==1.8.0
python rediaas_entrenamiento_72h.py --synthetic-demo --threshold 0.10 --report resultado_demo.json
```

El umbral 0.10 es **únicamente ilustrativo para el ensayo sintético**, NO una recomendación operativa. El script imprime exclusivamente métricas agregadas y deja el reporte JSON opcional en la ubicación especificada; no sobrescribe archivos existentes. Sin credenciales, sin internet, sin GitHub/Streamlit, sin escritura de puntuaciones ni serialización del modelo. La ejecución incluida simuló 1,540 episodios y 17,003 instantáneas; 11,923 ventanas evaluables, 3,258 censuras antes de 72 h, 1,822 excluidas por evento ya existente o anterior. No son cifras reales de la UMAE.

Si se aprueba un estudio retrospectivo y se construye la cohorte longitudinal válida, solo dentro de un entorno privado institucional, se podrá ejecutar con cortes elegidos en el protocolo y umbral definido antes de ver resultados. Ejemplo genérico **sin fechas recomendadas ni datos reales**:

```bash
python rediaas_entrenamiento_72h.py --cohort RUTA_PRIVADA.csv --research-authorized \
  --train-end 2023-01-01T00:00:00Z --validation-end 2024-01-01T00:00:00Z \
  --test-end 2025-01-01T00:00:00Z --threshold UMBRAL_PREESPECIFICADO \
  --report REPORTE_PRIVADO.json
```

`--research-authorized` es confirmación local del investigador de que cuenta con autorización; no equivale a aprobación ética o institucional. Cambiar los años/umbral únicamente según protocolo, no para optimizar el test. No subir CSV, reportes reales, credenciales ni modelos a un repositorio público. Esta fase no instala nada en el sistema de vigilancia.

## Resguardos metodológicos incorporados

1. Valida contrato, consistencia de episodios, duplicados, valores inválidos, mediciones no disponibles antes del índice. Bloquea bases de casos solamente, desconocimiento del desenlace, instantáneas no longitudinales o >10% de días faltantes **entre** observaciones; revisar además los días sin primera o última instantánea (no puede saber si faltan fuera de extremos observados).
2. Tres particiones cronológicas por fecha de ingreso (entrenamiento antes de primer corte; validación después y antes del segundo; test final). Ningún episodio aparece en dos particiones. Se purgan las ventanas que cruzan un límite temporal, incluso positivos ya conocidos, y filas posteriores al periodo de su grupo. Evaluación más estricta por paciente recurrente que cruza particiones requiere un seudónimo de persona separado con autorización institucional; no se incluye aquí.
3. Mínimos **técnicos, no clínicos**: 80 episodios con ventana positiva y 80 sin IAAS en entrenamiento, 25 de cada grupo en validación y test por separado. Son barreras para evitar entrenar con una muestra trivial, no cálculo de tamaño muestral. Bloquea si no hay suficientes variables preíndice medidas. Imputación de mediana, indicadores de datos faltantes y escalamiento se ajustan solo en entrenamiento; variables totalmente ausentes se omiten. Regresión logística de base con penalización L2; coeficientes descriptivos no prueban causalidad.
4. Etiquetas de 72h con censoramiento, sin mezclar la población fuera de seguimiento. Conserva informe de cuántas ventanas se pierden y de fracción faltante por variable.
5. Reporta AUC ROC, área PR (average precision) junto a prevalencia de ventanas, Brier, intercepto y pendiente de calibración *diagnósticos*, tabla de calibración en intervalos predefinidos, sensibilidad, especificidad, VPP/VPN, alertas por 100 ventanas persona-día evaluadas y proporción de episodios con evento que habrían tenido alguna alerta en las ventanas preevento. El umbral es fijo por CLI, no se selecciona maximando test. Las métricas de entrenamiento son aparentes, el test se conserva para evaluación final. El prototipo no calibra ni despliega probabilidades individuales.
6. Autoensayo verifica purga temporal, etiquetas positivas posteriores al índice, censura, separación de episodios, rechazo de mediciones futuras, cohortes de solo casos/una sola instantánea, identificadores extra, duplicados y tamaño insuficiente.

## Validación necesaria antes de una alerta real

1. **Construcción y adjudicación:** documentar universo de hospitalizados, comienzo/fin de vigilancia, traslados, periodicidad de censo PHEDS, exposiciones medidas, criterios de IAAS y adjudicación por UVEH. Enlace exacto por episodio, no solo cama; evaluar faltantes, duplicados y concordancia con INOSO/expediente. Determinar seguimiento también de quienes egresan y eventos de interés posalta mediante protocolo específico. Ajustar la definición según tipo IAAS y definir factores que se obtienen realmente antes de conocer el desenlace.
2. **Análisis retrospectivo:** cálculo formal de tamaño muestral por eventos y no eventos, número de predictores y calibración; estudio de riesgos competidores/censura informativa, repetición por persona/estancia, ventanas alternativas, evaluación en años posteriores. Comparar regresión simple con modelos basados en tiempo al evento y HAIviz descriptivo; comparar con reglas clínicas consensuadas. Estimar IC por bootstrap por episodio (y por persona recurrente cuando se autorice), no por filas independientes. Analizar calibración y sensibilidad/PPV por servicios/UCI y subgrupos clínicamente pertinentes con tamaños suficientes sin divulgar datos individuales. Nunca ajustar hiperparámetros, umbral ni variables con test final.
3. **Prospectivo silencioso:** congelar datos disponibles al índice, algoritmo y umbral/criterio de éxito antes de prueba; calcular alertas en ambiente privado sin mostrarlas a clínicos durante suficiente tiempo, adjudicar desenlaces a ciegas por UVEH. Medir desempeño, calibración, carga de falsas alertas por 100 pacientes-día realmente en riesgo, tiempo previo a detección, valores faltantes, retrasos, inequidades, cambios de servicios/procesos y concordancia con vigilancia habitual. Establecer plan de recalibración y control de versiones; no aprender en línea de cada caso no adjudicado.
4. **Protocolo de pilotaje e impacto:** tras evaluación/autoridad institucional, acordar umbral operacional según capacidad real de UVEH, costo de falsos positivos/negativos, supervisión humana, seguridad/privacidad, responsables y criterios de suspensión. Pilotar como **ayuda para priorizar revisión**, jamás sustituye vigilancia documental, examen, visitas ni validación clínica. Una alerta no significa diagnóstico; ausencia de alerta no significa ausencia de IAAS. La decisión de investigar, diagnosticar o intervenir sigue en manos del equipo autorizado.

**Resultado actual:** el componente de ingeniería y los controles sintéticos funcionan; no hay estimación de riesgo aplicable a pacientes. Sin una cohorte longitudinal verificada de hospitalizados y desenlaces, REDIAAS debe conservar mapas/eventos descriptivos y vigilancia activa, no colorear supuestas probabilidades por cama.
