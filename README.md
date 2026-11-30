# Simulador BTC y ETH en Polymarket con LLM remoto

El bot consulta el LLM de la API del profesor al abrir cada mercado de cinco minutos. Con `--doble`, BTC y ETH se analizan en paralelo con evidencia y decisiones propias. El equipo local captura datos públicos, prepara indicadores, comprueba límites y mantiene una cartera simulada común. Los modelos locales se reservan para el notebook de investigación.

## Arranque en PowerShell

Si el monitor anterior está abierto, detén el proceso con Ctrl+C. Ejecuta estos comandos desde la carpeta que contiene `live_paper.py`.

```powershell
git pull --ff-only
.\.venv\Scripts\python.exe -m pip install websocket-client==1.9.2
.\.venv\Scripts\python.exe live_paper.py --verificar-conexion
.\.venv\Scripts\python.exe live_paper.py --exploracion --doble
```

Abre [el monitor local](http://127.0.0.1:8765/). Deja la terminal abierta. Ctrl+C detiene el programa; cerrar el navegador no lo detiene. Usa Ctrl+F5 tras actualizar el código. La cartera y su historial se conservan al reiniciar. Con el equipo apagado o el proceso cerrado no se capturan datos.

### Corte de cartera para BTC y ETH

La primera ejecución con `--exploracion --doble` crea una cartera compartida de **100 USD virtuales**. El panel registra el inicio del corte. Las ejecuciones siguientes continúan el mismo corte. Si ya existen las bases anteriores de BTC, el selector de vista incluye sus archivos para consultar movimientos y auditorías en modo lectura. El saldo y los resultados de esos archivos quedan en su periodo original.

| Archivo en `data/` | Uso |
| --- | --- |
| `live_paper_exploracion_corte_dual.sqlite` | Saldo, órdenes y presupuesto común del corte |
| `live_paper_exploracion_corte_dual_btc.sqlite` | Señales, referencias, pronósticos y auditoría de BTC |
| `live_paper_exploracion_corte_dual_eth.sqlite` | Señales, referencias, pronósticos y auditoría de ETH |
| `live_paper_exploracion.sqlite` y `live_paper.sqlite` | Historiales previos de BTC, en exploración y modo habitual |

Con `--doble` a secas, el corte habitual usa los mismos nombres sin `_exploracion`. Guarda juntos los tres archivos que forman cada corte.

En una instalación nueva, clona [el repositorio](https://github.com/CrisArellanoc/Bot-financiero-polymarket), entra a su carpeta y crea el entorno con `py -m venv .venv` antes de instalar la dependencia. Se requiere Python 3.12 o superior y Git. Los componentes activos usan biblioteca estándar y el cliente WebSocket; las bibliotecas de aprendizaje automático de `requirements-lock.txt` se necesitan para reproducir la investigación histórica.

## API privada del profesor

Solo debes configurar una vez tu archivo privado:

```powershell
if (!(Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
notepad .env
```

El cerebro reutiliza `SUPERVISOR_API_URL`, `SUPERVISOR_MODEL` y `SUPERVISOR_API_KEY`, o la clave común `MODEL_API_KEY`. `SUPERVISOR_API_URL` apunta a la ruta HTTPS completa de chat completions del servidor. Si `SUPERVISOR_MODEL` está vacío, el cerebro busca el identificador en `/v1/models` entre aperturas cuando hay tiempo. El supervisor programa sus informes fuera del plazo de entrada del modo activo. Laya espera a que termine la consulta principal y analiza las mismas entradas de apertura.

Laya usa `LAYA_API_URL`, `LAYA_API_FORMAT=workspace` y la clave común o `LAYA_API_KEY`. Es un observador remoto adicional; no sustituye la decisión del LLM ni los límites de la cartera. Se conserva el supervisor remoto para revisar los eventos. `--verificar-conexion` prueba las tres funciones con datos de ejemplo sin apostar y muestra cuánto tarda cada respuesta válida.

Conéctate a la red del profesor o a una VPN autorizada. El cliente verifica TLS y no reenvía claves en redirecciones. Si el servidor tiene una CA privada, configura `MODEL_CA_FILE` con la ruta al certificado PEM público de confianza entregado por su administrador. Las claves no se muestran en el panel, la auditoría ni los registros. `.env`, `data/`, `models/` y `.venv/` están excluidos de Git. Nunca pongas claves de Polymarket o billeteras en las variables del profesor.

## Decisión y ejecución simulada

1. Cada activo recibe su propio libro, precio a superar oficial y spot BTC/USD o ETH/USD de Coinbase Exchange. Al abrir se conservan las entradas previas al corte y se consulta directamente el TWAP que publica la página de Polymarket. Si la referencia aún no llegó se espera dentro del plazo inicial. Gamma se consulta después para confirmar el valor.
2. Se envían al LLM los indicadores del libro, el spot de Coinbase, la referencia, el presupuesto y hasta ocho resultados oficiales previos. Los datos congelados y su hash se guardan antes de llamar a la API.
3. El LLM responde JSON con acción, puntuación Up, justificación breve y referencias de evidencia. La respuesta se valida incluso si el servidor ignora el esquema. No se publica razonamiento interno. Su puntuación es subjetiva y no calibrada; el historial como contexto no cambia sus pesos ni constituye entrenamiento.
4. La consulta debe enviarse en los primeros 15 segundos. Up/Down pasa a controles deterministas de plazo de entrada, estado y reglas del mercado, antigüedad del libro hasta 12 segundos, spread hasta 0.05, liquidez, mínimo de participaciones y margen estimado después de comisiones de 0.03 por participación. La estrategia habitual cierra la entrada a los 15 segundos. Una respuesta tardía, inválida o ausente produce rechazo. El panel muestra el fallo en ese intervalo y la pestaña lateral conserva su motivo. Abstenerse es una decisión válida.
5. Solo una compra simulada por mercado se registra con efectivo reservado. La liquidación espera un resultado oficial final de Gamma. Se registran costo, pago y ganancia o pérdida neta y se incorpora el resultado al contexto de consultas posteriores.

La simulación es experimental. Sus resultados dependen de la señal, de los datos disponibles y de los costos. El cliente usa lectura pública de Coinbase para el spot y de Polymarket para mercados, libros y resolución.

### Lectura de las señales Up y Down

La evidencia de apertura presenta el precio medio del contrato Up y su complemento implícito Down, el impulso del contrato y la variación del spot de Coinbase a 15 y 60 segundos. Cada variación lleva signo. Si falta la muestra necesaria, figura como ausente. La diferencia entre el spot de Coinbase y el precio a superar es orientativa, pues las dos fuentes pueden divergir. El historial enviado al modelo contiene los desenlaces oficiales disponibles en ese momento. Una nueva versión del prompt identifica este cambio en la auditoría.

En **Evaluación prospectiva del LLM**, elige la versión de apertura y consulta **Señales, compras y resultados por lado**. Puedes comparar cuántas señales emitió, cuántas compras se ejecutaron, qué lado ganó y el resultado financiero por lado. El acierto balanceado pondera Up y Down por igual cuando ambas clases tienen observaciones. La evaluación prospectiva y el resultado neto permiten valorar la nueva política a medida que se resuelven intervalos.

## Presupuesto por activo y mínimo del mercado

Capital contable = efectivo disponible + costo de posiciones pendientes. Equivale al capital inicial más resultados realizados; no incluye revalorización de posiciones abiertas. La cuenta nueva comienza con 100 USD virtuales. Una cuenta existente nunca se reinicia al actualizar.

En el corte dual, BTC y ETH reciben cada uno un objetivo del **1,5 %** calculado sobre el mismo capital al inicio de cada intervalo y redondeado hacia abajo al centavo. Con 100 USD son **1,50 USD para BTC y 1,50 USD para ETH**. Cada compra se valida por separado. El saldo disponible, la exposición y el límite diario se aplican a la cartera completa. El modo de un solo mercado usa un objetivo del 3 %.

Si el objetivo de un activo queda por debajo del mínimo vigente, el simulador usa el mínimo válido con el costo real del libro y las comisiones. El recibo indica el activo, el importe objetivo y el costo confirmado. Este ajuste puede superar el 1,5 % para una compra o el 3 % combinado. La falta de profundidad, saldo o margen de exposición aún puede rechazar la compra.

El panel incluye el interruptor «Aplicar presupuesto diario de pérdidas». Inicia activado con 35 USD y considera las pérdidas realizadas del día UTC más la exposición abierta y el costo de la nueva compra. Al desactivarlo, la cartera omite esa comprobación en las próximas entradas. El cambio se guarda por cartera y queda en la auditoría; vuelve a activarlo con el mismo interruptor. Una decisión rechazada queda registrada y la siguiente oportunidad es la próxima apertura. La pestaña lateral muestra el motivo operativo y la justificación breve del modelo, además del presupuesto aplicado y el costo confirmado.

La fórmula de comisiones se verifica con los parámetros publicados de cada mercado; tarifas desconocidas bloquean el intento. Referencias: [comisiones](https://docs.polymarket.com/trading/fees), [mercados](https://docs.polymarket.com/market-data/market-details).

## Panel, neuronas y pestaña lateral

El corte dual muestra juntas las gráficas de BTC y ETH. Cada gráfica usa el ticker spot de su activo en Coinbase Exchange y el precio a superar de su propio contrato en Polymarket. La puntuación Up del LLM y la de Laya se dibujan en una escala porcentual del contrato, separada de los dólares. El selector de activo cambia el detalle de las decisiones, conexiones y evaluación.

La red muestra Polymarket, libro, LLM remoto, riesgo, cartera, resultado oficial y evaluación. Cada neurona representa un módulo con soma, núcleo, dendritas y axón. Los impulsos corresponden a mensajes registrados; no son activaciones internas de la red del proveedor. Selecciona nodos o mensajes para consultar datos y decisiones. La reproducción histórica está identificada y respeta movimiento reducido.

La pestaña lateral de apuestas se abre al recibir un intento nuevo o una actualización de su estado. Distingue preparando/pendiente, ejecutada en simulación, rechazada y abstención. Muestra activo, capital, presupuesto aplicado, costo confirmado, lado, modelo, motivo y hashes. La confirmación de compra procede del recibo de la cartera.

El historial de la cartera común identifica el activo de cada compra, salida y liquidación. Conserva costo, pago, resultado neto y capital realizado. Las victorias y pérdidas se cuentan sobre resultado neto después de costos. La interfaz muestra las últimas 200 apuestas e intentos y totales completos. Los eventos y recibos completos permanecen en SQLite. La viñeta del profesor muestra respuestas remotas recientes y errores por servicio.

### Tomar una ganancia en forma manual

Selecciona BTC o ETH para tomar la ganancia de su posición. El botón **Tomar ganancia simulada** se habilita cuando el libro del lado comprado permite vender toda la posición con resultado neto positivo. Al pulsarlo, el bot vuelve a consultar el mercado y el libro. Si el precio, la profundidad o las comisiones ya no dejan ganancia, la posición sigue abierta. Una venta confirmada abona el importe neto a la cartera virtual y aparece en el historial con el activo, el precio, la comisión y el recibo de auditoría. Sin pulsar el botón, la posición se mantiene hasta el resultado oficial.

Cada mercado registra la primera oportunidad rentable y la salida confirmada, cuando la hay. Tras la publicación del resultado, estos datos comparan el neto de vender con el neto de mantener. En **Reajuste de la red con salidas anticipadas**, el notebook entrena una red de 10 neuronas con dichos ejemplos y reserva un periodo cronológico para evaluar. Las observaciones del mismo mercado permanecen juntas. El entrenamiento del notebook usa el archivo SQLite en modo lectura. El bot sigue consultando Qwen por chat para las señales de apertura.

## Historial auditable

Cada intento tiene un enlace a su auditoría. En el corte dual, la ruta `/api/audit?asset=BTC&start=APERTURA_UNIX` identifica el activo y el intervalo. También puedes abrir la exportación completa de [BTC](http://127.0.0.1:8765/api/audit?asset=BTC) o de [ETH](http://127.0.0.1:8765/api/audit?asset=ETH) y guardarla como JSON. Incluye evidencia congelada, respuesta validada, propuesta, confirmación o rechazo, orden y resolución. Los importes contables se conservan como texto decimal.

`audit_events` encadena recibos SHA-256; `chain_verified`, `decision_hashes_verified` y `receipts_verified` revisan su integridad y la concordancia con los registros de decisión y cartera. Esta verificación local detecta modificaciones, pero no es una firma externa ni impide que alguien con control completo de la base reescriba toda la cadena. Guarda exportaciones por separado si necesitas un testigo externo. Los registros anteriores a esta adaptación se conservan, pero no se inventan recibos retrospectivos (`audit_coverage=no_remote_receipt`).

Un reinicio no repite consultas o apuestas de un mismo intervalo. Si se interrumpió una consulta, queda rechazada; si la compra ya estaba confirmada, se recupera su recibo. Las apuestas se mantienen hasta resolución en esta simulación.

## Datos en vivo

Gamma y CLOB se consultan para mercados, libros y resultados. Se prefiere `eventMetadata.priceToBeat` del evento exacto. Si Gamma aún no lo publica, se consulta el precio de apertura TWAP que usa la página de Polymarket, con el símbolo del activo, variante de cinco minutos, inicio y cierre exactos, `twapEnabled=true` y `twapLookbackSeconds=60`. Se muestra su procedencia hasta que Gamma confirma el valor. Si esa consulta tampoco entrega un dato válido, se acepta únicamente el TWAP de Chainlink con timestamp exactamente igual a la apertura.

La consulta web sin parámetros TWAP devuelve una apertura spot que puede diferir del valor oficial. Coinbase aporta la gráfica spot de cada activo y sus señales de inferencia. `btc_target_revisions` conserva revisiones y procedencia dentro del archivo de análisis correspondiente. Si cambia la referencia durante la consulta al modelo, se registra un rechazo. Cuando falta toda referencia del intervalo exacto, la entrada queda pendiente dentro de su plazo y fuera de él se registra el motivo. El monitor enlaza el mismo intervalo en Polymarket.

### Spot de Coinbase Exchange

El flujo público en `wss://ws-feed.exchange.coinbase.com` usa `ticker` y `heartbeat` para `BTC-USD` y, con `--doble`, `ETH-USD`. El bot valida el par y la frescura, reconecta ante interrupciones y conserva en SQLite la primera cotización válida por segundo con su hora de negociación y de recepción. Cada serie spot conserva hasta 24 horas cuando llegan datos nuevos. [Documentación de Coinbase](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels#ticker-channel)

En el pronóstico y la reevaluación se usa el spot de Coinbase como señal. Las nuevas versiones de consulta identifican el cambio de fuente. El precio a superar y la resolución se leen de Polymarket. Una compra requiere spot reciente de Coinbase y una referencia válida de Polymarket dentro de su ventana de entrada. Si Gamma todavía no la publica, se espera o se registra el rechazo.

La conexión de lectura [PolyBolt](https://docs.polymarket.com/api-reference/live-data/overview) es opcional. Cuando se configura, el Chainlink TWAP exacto puede aportar una referencia provisional del contrato. Sus credenciales son `POLYMARKET_CLOB_API_KEY`, `POLYMARKET_CLOB_API_SECRET`, `POLYMARKET_CLOB_API_PASSPHRASE` y `CHAINLINK_API_KEY` (Username de Chainlink Data Streams). Las cotizaciones TWAP históricas se conservan por separado.

## Investigación anterior

`Analisis_modelos_BTC.ipynb` conserva las gráficas y métricas de nueve modelos y 60 configuraciones iniciales. Los modelos, capturas y reportes locales permiten reproducir esos experimentos con `training.py`, `optimize.py` y `yahoo_predictor.py`, instalando `requirements-lock.txt`. No se ejecutan automáticamente en el modo LLM.

En la sección 7 del notebook, elige `btc-dual` o `eth-dual` para el corte de exploración actual, o `btc-archivo` para el historial previo de exploración. La sección 8 usa la misma selección para revisar ventas anticipadas. Cada lectura usa solo el archivo de análisis del activo elegido y sus etiquetas oficiales.

El mejor promedio exploratorio inicial fue 54.64% frente a 51.99%, sin mejora estable en todos los periodos. El MLP de Yahoo obtuvo 51.80% sobre 3,448 velas históricas, que no demuestra rentabilidad en Polymarket. Los 303 ejemplos finales del experimento inicial siguen reservados. Los reportes antiguos describen su versión y no deben interpretarse como estado operativo actual. Referencia: [resultados de la etapa inicial](docs/RESULTADOS_ETAPA_2.md).


## Evaluación prospectiva del LLM

El panel incorpora un selector por modelo remoto y versión del prompt. Las consultas nuevas guardan una versión y huella del prompt, el inicio y fin de la consulta y si su respuesta pasó la validación. Se incluyen en la auditoría. Los registros previos conservan versión o duración desconocida; no se rellenan con cifras inventadas. Los fallos de API e interrupciones se registran aparte de abstenciones y rechazos por riesgo. La instrumentación no modifica las instrucciones ni entrena el LLM.

- **Predicciones:** Brier, log loss, Brier Skill Score frente al libro, matriz de confusión, acierto por dirección, precisión, sensibilidad, F1 y acierto balanceado. Brier y calibración incluyen abstenciones que tengan puntuación numérica; la matriz usa solo Up/Down. Solo se evalúan respuestas válidas y emitidas en los primeros 15 segundos, con entradas previas a abrir y etiqueta oficial publicada. Las respuestas tardías siguen en el historial, excluidas de esas métricas.
- **Comparaciones:** Brier Skill = `1 - Brier_LLM / Brier_libro`, usando exactamente los mismos mercados. Una referencia perfecta con denominador cero produce «sin medir», no infinito. El libro es el punto medio Up congelado en la evidencia, no una cotización posterior. La referencia histórica estima frecuencia Up con resultados ya publicados antes de cada apertura y suavizado `(Up+1)/(N+2)`; no usa la mayoría del periodo evaluado.
- **Calibración:** gráfico de fiabilidad en diez deciles, frecuencia Up observada, tamaño de cada grupo y ECE (promedio ponderado del error absoluto de cada decil). Esto describe calibración, no calibra ni convierte la puntuación subjetiva en una probabilidad validada. ECE depende del tamaño de muestra y de la partición.
- **Cobertura:** señales Up/Down válidas a tiempo divididas entre intervalos registrados. Se muestran abstenciones, fallos de API, respuestas fuera de plazo, rechazos de riesgo y estados de la cartera. No se supone que el bot observó todos los mercados mientras estuvo apagado.
- **Apuestas:** resultado neto medio y acumulado después de costos, profit factor (ganancias netas positivas / pérdidas netas absolutas), racha máxima de pérdidas y pendiente/resuelta. Sin pérdidas el profit factor no se define; no se presenta como éxito infinito. El resultado esperado medio usa la puntuación subjetiva del LLM y se identifica como tal. Los totales de cada versión solo incluyen órdenes vinculadas a sus intentos remotos.
- **Cartera global:** curva de capital realizado y drawdown máximo, en USD y porcentaje, incluyendo los registros anteriores. La curva se actualiza por liquidación; no valora posiciones pendientes al precio de mercado ni representa un drawdown intramercado. Todas las liquidaciones se usan para calcular el máximo; se pueden compactar los puntos de la gráfica.
- **Estabilidad:** tablas por día y hora UTC de apertura, y por volatilidad previa del contrato Up. Los umbrales fijos son 0.005 y 0.02 de desviación de cotizaciones, no volatilidad BTC en dólares. Se muestran los tamaños de muestra comparables de cada segmento.
- **Incertidumbre:** intervalo descriptivo del 95% para la mejora absoluta de Brier (libro menos LLM) y el resultado medio por apuesta, mediante 300 réplicas bootstrap de días completos con semilla fija. Con menos de dos días se informa que falta información. El remuestreo conserva dependencia intradía, no garantiza independencia entre días ni corrige haber seleccionado la mejor versión.
- **Operación:** latencia mediana y percentil 95 de consultas terminadas, tasa de respuesta válida y tasa dentro de plazo, con denominadores explícitos. La latencia incluye descubrimiento de modelo cuando hace falta. Las consultas interrumpidas y las duraciones antiguas desconocidas no se inventan ni se cuentan como latencia cero.

El resumen conjunto puede mezclar versiones y no prueba que una sea mejor que otra: selecciónalas por separado y evalúa cambios en intervalos posteriores sin ajustar umbrales con esos mismos resultados. La instrumentación muestra evidencia para tomar esa decisión, sin optimizar automáticamente prompts ni criterios de apuesta. La evaluación utiliza biblioteca estándar y reutiliza cálculos cuando solo cambian cotizaciones, para reducir carga local. No cambia el porcentaje de apuesta ni pide consultas adicionales al servidor del profesor.

Los resultados están disponibles también en `evaluation` dentro de `/api/state`. Referencias metodológicas: capítulos 7 a 10 de [Deep Learning for Finance](https://www.oreilly.com/library/view/deep-learning-for/9781098148386/) y [calibración probabilística](https://scikit-learn.org/stable/modules/calibration.html). La estrategia actual no es un agente entrenado por refuerzo.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
node tests/test_market_chart.cjs
node tests/test_bet_panel.cjs
node tests/test_evaluation_ui.cjs
```

Las pruebas cubren contrato JSON remoto, ausencia de inferencia local en el flujo activo, decisión tardía, fallos de API, 3% con comisiones y mínimos, idempotencia, liquidación, integridad del historial y confirmación lateral. Node.js solo se requiere para las pruebas de interfaz y el capturador histórico alternativo, no para iniciar el monitor.

### Muestreo de pronósticos con una cartera separada

Ejecuta `.\.venv\Scripts\python.exe live_paper.py --exploracion` para solicitar una dirección al LLM en cada apertura con datos suficientes. La solicitud debe iniciarse en los primeros 15 segundos y hay hasta 30 segundos desde la apertura para recibir la respuesta y registrar la compra. En un empate exacto se registra Up con probabilidad 0.50. El bot intenta una compra simulada al mejor precio vendedor observado aunque la ventaja estimada sea baja o negativa, con controles de liquidez, comisiones, saldo y riesgo. Las respuestas válidas de la ampliación se identifican por separado y las métricas de predicción conservan el corte de 15 segundos. La cartera experimental inicia con 100 USD virtuales y persiste en `data/live_paper_exploracion.sqlite`. Para retomar la cartera habitual omite `--exploracion`.

### Aprendizaje con el acceso de chat

Cada apertura consulta únicamente resultados oficiales disponibles a esa hora en la misma cartera. Cuando hay al menos 24 casos utilizables, comienza una comparación prospectiva. En cada pareja de intervalos UTC de cinco minutos se asigna uno a cada variante, en orden predeterminado por hash. Los intervalos perdidos pueden dejar parejas incompletas. La variante control conserva el contexto habitual. La variante memoria añade cinco aperturas similares entre las últimas 256 resueltas, según precio medio Up, spread, desequilibrio, impulso y volatilidad del libro. Se conserva la evidencia exacta en la auditoría. Esto es aprendizaje mediante ejemplos en contexto con una sola llamada al chat por apertura. Los pesos del servidor solo podrían entrenarse con acceso específico del profesor.

En Evaluación prospectiva del LLM, compara las versiones del mismo modo y modelo sobre las nuevas aperturas. Observa aciertos, número de pronósticos resueltos, cobertura y Brier (menor es mejor). Los rechazos por plazo y las abstenciones también importan. El historial anterior sirve para recuperar ejemplos. La evaluación de la nueva variante empieza después de instalar esta versión.


### Prueba prospectiva del formato de respuesta del profesor

El modo `--exploracion` distribuye cada bloque de cuatro mercados consecutivos entre dos formatos, dos aperturas por formato. Se fija el orden por el timestamp antes del desenlace. En `exploracion-v3` Qwen devuelve el lado y su probabilidad. En `probabilidad-v2` se le solicita primero la probabilidad de Up. Una probabilidad menor que 0.50 corresponde a Down y el empate sigue la convención Up de exploración. Ambos formatos usan una consulta, las mismas fuentes públicas y los mismos controles. El filtro `entrada30s` identifica las ventanas con el plazo de ejecución ampliado. Las parejas cruzan el ensayo de memoria existente. Los intervalos con fallos o desconexiones pueden dejar grupos de distinto tamaño.

Para comparar aperturas posteriores a esta actualización, selecciona versiones con `/comparacion-v2` en el panel y el mismo sufijo de memoria. Comprueba acierto, distribución de lados, Brier, muestras, rechazos, latencia y resultado neto. El panel incluye dos referencias direccionales sobre esas mismas señales, siempre Up y siempre Down, y una referencia de probabilidad constante del 50 %. Una abstención válida también puede recibir su resultado oficial y alimentar el historial. Su ausencia de pronóstico numérico la excluye del cálculo de Brier.

En una reproducción histórica anterior al cambio de fuente a Coinbase, 18 de las 20 aperturas seleccionadas tenían cobertura para las tres alternativas. La consulta de lado y probabilidad acertó 8/18 (Brier 0.2789); añadir 5 minutos de TWAP acertó 7/18 (0.2772); pedir primero la probabilidad acertó 8/18 (0.2629). La referencia de probabilidad constante obtuvo 0.2500. El ensayo prospectivo prueba el último formato por su puntuación probabilística. La mejora de aciertos y la rentabilidad están por demostrar. Los precios y datos de contexto se reconstruyeron según su disponibilidad histórica; las respuestas del servidor se obtuvieron después. Estos casos se solapan con análisis previos.

### Señales de varios horizontes y filtro de valor

En `--exploracion`, cada pareja de aperturas asigna una consulta a la variante base y otra a la ampliada. Ambas registran datos de Coinbase en SQLite. La ampliada añade retornos spot de 2 y 5 minutos, rango de 5 minutos y volumen del último minuto completo dividido por la media de los cinco anteriores. El canal público `matches` mantiene un resumen por minuto. Los huecos en los identificadores de las operaciones o los minutos de reconexión se excluyen. Cada agregado guarda cuándo pudo conocerse. Un minuto que se completa después del corte se usa en aperturas posteriores.

La referencia de compra que recibe Qwen usa resultados oficiales anteriores en la misma banda de precio del libro. Pide al menos 20 casos y usa una frecuencia suavizada. El precio anterior de Up y el costo implícito de Down son orientativos. Con al menos 10 compras comparables ya resueltas, también recibe el recuento de aciertos que habría aceptado u omitido el filtro en esa banda. Se envían con las demás señales en una única consulta. La variante base sirve de control. Cada pareja mantiene el mismo formato de respuesta y la misma política de memoria cuando ambas aperturas tienen historial suficiente.

Después de Qwen, el filtro en sombra estima la frecuencia oficial de la banda de su puntuación con al menos 20 casos del mismo modelo, formato y variante. Compara la probabilidad del lado elegido con el costo por participación realmente ejecutable, incluidos tamaño, profundidad y comisión. La ventaja mínima es la configurada para la cartera habitual. Al faltar casos el filtro registra calibración pendiente. El recibo y el saldo siguen los controles de la cartera de exploración.

En **Evaluación prospectiva del LLM → Señales de Coinbase y filtro de valor**, el cuadro de predicción compara parejas completas con resultado oficial y respuesta válida antes de 15 segundos. Los resultados de la cartera se muestran por variante. El filtro compara los llenados ya confirmados con y sin filtro en las mismas oportunidades con calibración, valorados ambos al vencimiento. Se muestran los tramos de entrada hasta 15 segundos y de más de 15 a 30 segundos. Consulta **Evaluación cronológica de aperturas** en `Analisis_modelos_BTC.ipynb` para comparar Qwen y el libro con regresión logística y una red de 10 neuronas. El notebook usa scikit-learn y lee SQLite sin modificarlo.
