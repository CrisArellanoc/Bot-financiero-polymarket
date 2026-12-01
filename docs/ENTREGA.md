# Estrategia y evidencia para la entrega

La implementación vigente opera con una cartera simulada de Polymarket. Los estados de esta guía describen la evidencia disponible en el repositorio. La evaluación formal corresponde al profesor.

## Arquitectura y flujo de decisión

```mermaid
flowchart LR
    spot["Coinbase Exchange"] -->|"WebSocket ticker y matches"| gateway["Gateway Python"]
    market["Polymarket · Gamma y CLOB"] -->|"REST: mercado, libro y resolución"| gateway
    gateway -->|"HTTPS: evidencia congelada"| brain["Qwen remoto"]
    brain -->|"JSON · lado, puntuación, razón y referencias"| gate{"Veto de riesgo"}
    gateway -->|"Cotización, costo, saldo y límites"| gate
    gate -->|"Acepta: compra simulada"| ledger[("SQLite · cartera paper")]
    gate -->|"Rechaza: motivo"| ledger
    ledger -->|"Recibos y trazas"| server["Servidor HTTP local"]
    server -->|"JSON por sondeo"| ui["Panel HTML y JavaScript"]
    ui -->|"POST local · controles y salida"| server
```

El navegador consulta al servidor local. El servidor lee el mercado sin un adaptador de ejecución real. La IA recibe señales e historial y devuelve texto estructurado con referencia al dato. La política de riesgo controla tamaño, plazo, comisiones, saldo y exposición antes de registrar cualquier compra. Laya y el supervisor observan el flujo de trabajo. [Motor de ejecución paper](../autonomy.py) · [Cliente remoto](../remote_brain.py) · [Auditoría](../paper_audit.py).

| Método y ruta local | Función |
| --- | --- |
| `GET /` | Entrega el monitor. |
| `GET /api/state?asset=BTC&start=<unix>` | Devuelve estado, series, decisiones, cartera y métricas. `asset` acepta BTC, ETH o una vista histórica disponible en el modo dual. `start` es opcional y se alinea a 300 s. |
| `GET /api/audit?asset=BTC&start=<unix>` | Devuelve evidencia, respuesta validada, recibos y verificaciones SHA-256. Sin `start` exporta el historial del activo. |
| `POST /api/controls` | Guarda `{"daily_loss_enabled": true}` desde el origen local y registra el cambio. |
| `POST /api/paper-exit` | Solicita una venta simulada con `{"start": <unix>, "asset": "BTC"}` en modo dual. Devuelve confirmación o rechazo. |

## Estrategia y riesgo

**Tesis.** En aperturas líquidas, el impulso y el desequilibrio del contrato, el retorno del spot y su distancia al objetivo podrían aportar información sobre el desenlace a cinco minutos. Se espera menor utilidad con spread amplio, cotización obsoleta o divergencias entre Coinbase y la referencia oficial. La tesis sigue en evaluación.

| Regla | Implementación |
| --- | --- |
| Entrada Up | Si el modelo elige Up y el veto acepta, compra simulada de participaciones Up con el precio vendedor del libro. |
| Entrada Down | La misma regla aplica al libro de Down. Es una exposición direccional bajista mediante compra de un resultado binario. La cartera solo abre posiciones largas en participaciones y carece de préstamo, margen y venta al descubierto. |
| Invalidación | Falta de referencia, corrección durante la consulta, respuesta ausente o inválida, ventana vencida, libro fuera de fecha, spread, profundidad, costos o límites de cartera. |
| Salidas | Liquidación binaria por resultado oficial al cierre. Antes del vencimiento puede tomarse ganancia manual cuando la venta total deja resultado neto positivo. Una pérdida al vencimiento queda limitada al costo total de compra. El stop loss automático y el take profit prefijado quedan pendientes. |
| Tamaño | En V3, objetivo ordinario de 1,50 USD por activo y ajuste hasta el mínimo válido cuando el libro lo exige. Cada compra 15, 30, 45… se dimensiona entre 5,01 y 6,00 USD. El motor verifica efectivo y exposición. |
| Límites | Tope de exposición abierta de 30 USD. El control diario se inicia habilitado en 35 USD incluyendo pérdidas realizadas, exposición y nueva compra. Su cambio manual queda auditado. |
| Costos | Se usa un precio vendedor ejecutable y la comisión taker del mercado con su redondeo. El modo exploración limita el llenado al mejor ask observado. Comisiones maker, impacto adicional y latencia de ejecución real siguen fuera de la medición. |

Para una posición mantenida hasta la resolución, con $q$ participaciones, comisiones incluidas en el costo total $K$ y probabilidad $p$ del lado comprado, la ganancia esperada y la tasa de equilibrio son:

```math
\mathbb{E}[\Pi]=p\,q-K,\qquad p_{\mathrm{equilibrio}}=\frac{K}{q}.
```

La fórmula supone un pago de 1 USD por participación ganadora y cero para la perdedora. El modo habitual compara esta ventaja por participación con su umbral neto. En exploración la ventaja calibrada se calcula en paralelo conforme acumula muestras. [Validación de compra](../autonomy.py) · [Dimensionamiento y costos](../paper_stake.py) · [Reserva V3](../paper_db.py).

## Resultados simulados

Registros locales de exploración consultados el **1 de diciembre de 2026 a las 14:06, hora de León**. Cada corte empezó con 100 USD virtuales. Las operaciones pendientes se excluyen del neto y de la tasa de ganadoras.

| Versión | Operaciones liquidadas | Ganadoras | Neto después de costos | Reserva apartada |
| --- | ---: | ---: | ---: | ---: |
| V1 · BTC | 83 | 41 (49,4 %) | −17,08 USD | — |
| V2 · BTC y ETH | 117 | 46 (39,3 %) | −94,48 USD | — |
| V3 · BTC y ETH | 51 | 32 (62,7 %) | +9,12 USD | 14,72 USD |

La reserva ya forma parte del patrimonio total. En V3 coexistía con un capital operativo contable de 94,39 USD. El patrimonio de 109,12 USD se calcula con los importes antes de redondear. Las muestras cubren periodos de mercado distintos. Para evaluar si la ventaja persiste, compara estrategias sobre los mismos intervalos con costos y reglas de ejecución comunes.

El panel calcula tasa de operaciones positivas, resultado neto medio y acumulado, factor de beneficio, drawdown de capital realizado y racha de pérdidas. La predicción se compara con el libro y con referencias direccionales, con Brier y gráfico de fiabilidad. El notebook usa división temporal y límites de disponibilidad de etiquetas. Para V3, selecciona `btc-v3` o `eth-v3` en la sección de evaluación cronológica. [Métricas del monitor](../evaluation.py) · [Notebook de investigación](../Analisis_modelos_BTC.ipynb).

## Rúbrica y evidencia

| Criterio | Evidencia disponible | Por completar o demostrar |
| --- | --- | --- |
| App frontend y backend · 20 pts | Gateway y panel local, estados de conexión, WebSocket con reconexión en Coinbase, REST en Polymarket, .env excluido, auditoría exportable y workflow de CI. | Gráfico OHLCV con indicadores de referencia, respaldo REST del *spot* ante caída de Coinbase y revisión estática de tipos. |
| Consideraciones financieras · 25 pts | Llenado con liquidez y comisión, métricas netas, tasa de equilibrio, exposición, límite diario y reserva. | SL y TP objetivos en el momento de entrada, medición comparable de deslizamiento, Sharpe, RR neto, Wilson y Kelly fraccional. |
| Aprendizaje y predicción · 20 pts | Variables congeladas, regresión logística y MLP, separación cronológica, Brier y referencias direccionales. | Superioridad fuera de muestra frente a compra y mantenimiento, azar y regla técnica bajo los mismos costos, con walk-forward purgado y test final. |
| IA como cerebro · 15 pts | JSON validado, temperatura cero, plazos y veto de ejecución, observadores con rol definido, prompts versionados y evidencia con hash. | Combinación de agentes con pesos auditados, política documentada de reajuste y prueba específica de resistencia del prompt. |
| Entry, Long y Short · 20 pts | Tesis, entradas medibles, reglas separadas para Up/Down, liquidación y venta paper auditable. | SL/TP con prioridad documentada, bracket/OCO y comparación de las mismas reglas entre backtest y paper. |

Los hashes detectan alteraciones y permiten verificar consistencia dentro de la base local. La revisión histórica del proyecto y su primer conector están en [resultados de investigación](RESULTADOS_ETAPA_2.md) y [verificación inicial](VERIFICACION.md).

## Demostración evaluable

La [demo sin claves](../README.md#demostración-sin-claves) comprueba el recorrido **evidencia → señal → veto → compra → liquidación → recibo** con un fixture temporal. Para la exposición de 10 minutos en paper, sigue dos intervalos consecutivos del [monitor en vivo](../README.md#monitor-en-vivo-y-simulación) con acceso a la API del profesor.

1. Muestra la fuente y el objetivo del intervalo, la dirección remota y el gráfico del activo.
2. Abre el intento y compara las horas de apertura, solicitud, respuesta y validación del libro. Revisa el costo y la comisión si hubo ejecución, o el motivo si fue rechazada.
3. Consulta el resultado oficial cuando aparezca y exporta `/api/audit?asset=BTC&start=<unix>` o su equivalente para ETH. Verifica `chain_verified`, `decision_hashes_verified` y `receipts_verified`.

La entrega en vivo queda sujeta a una apertura observable, acceso al modelo remoto y confirmación de la resolución. El caso de prueba local permite demostrar el flujo si la API privada no está disponible.
