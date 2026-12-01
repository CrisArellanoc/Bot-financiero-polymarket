# Bot de trading simulado para Polymarket

**Cristóbal Arellano Carranaz** · Ciencia de datos aplicada a la economía ·
Universidad Iberoamericana León

[![Versión actual V3](https://img.shields.io/badge/versión-V3-00796B?style=flat-square)](#versiones)
[![Modo paper](https://img.shields.io/badge/ejecución-paper-176787?style=flat-square)](#monitor-en-vivo-y-simulación)
[![Verificación](https://github.com/CrisArellanoc/Bot-financiero-polymarket/actions/workflows/verificacion.yml/badge.svg)](https://github.com/CrisArellanoc/Bot-financiero-polymarket/actions/workflows/verificacion.yml)

El bot estudia la dirección **Up o Down de BTC y ETH en intervalos de cinco minutos**. Consulta a Qwen por la API del profesor. Un motor local valida el riesgo, simula la compra con el libro visible de Polymarket y registra la resolución y el resultado neto en SQLite. El panel muestra ambas gráficas, la decisión por activo y el recorrido de cada mensaje entre módulos.

## Flujo de la red neuronal

```mermaid
flowchart LR
    A["6 entradas<br/>Spot de Coinbase"] --> B["Escalado<br/>StandardScaler"]
    B --> C["Capa densa<br/>12 neuronas · ReLU"]
    C --> D["Capa densa<br/>6 neuronas · ReLU"]
    D --> E["Salida sigmoide<br/>Puntuación Up"]
    E -.->|Lado sugerido| F["Qwen remoto<br/>Señal de apertura"]
    classDef entrada fill:#e3f3ef,stroke:#00796b,color:#12584b
    classDef densa fill:#eeeafb,stroke:#7255a8,color:#3d2870
    classDef salida fill:#e7effa,stroke:#2a619a,color:#1a4371
    class A,B entrada
    class C,D densa
    class E,F salida
```

El diagrama muestra el **MLP 6 → 12 → 6 → 1**, uno de los candidatos auxiliares. También se evalúan un MLP con una capa oculta de 10 neuronas y una regresión logística. Los seis rasgos son retornos de 2 y 5 minutos, rango de 5 minutos, volumen relativo, posición en el rango de 20 minutos y proporción de minutos alcistas de los últimos 10. Se usan datos disponibles antes de abrir, por separado para cada activo.

Con al menos 20 ejemplos completos por dirección, el selector compara los candidatos en un bloque cronológico posterior mediante Brier. Se ajusta el escalado con entrenamiento. La variante ampliada añade el lado sugerido por el candidato ganador cuando hay muestra suficiente. **Qwen toma la decisión operativa**, y el motor de riesgo puede vetarla. El modelo observado fue `qwen2.5-coder:14b-openclaw`. La ficha de la versión pública de referencia describe un Transformer causal de 48 bloques. [Arquitectura pública de Qwen](https://huggingface.co/Qwen/Qwen2.5-Coder-14B-Instruct).

```math
\mathrm{Brier}=\frac{1}{n}\sum_{i=1}^{n}\bigl(\hat{p}_{i,\mathrm{Up}}-\mathbf{1}_{\{y_i=\mathrm{Up}\}}\bigr)^2
```

## Tecnologías

[![Python 3.14](https://img.shields.io/badge/Python-3.14-3572A5?style=flat-square&logo=python&logoColor=white)](requirements-lock.txt)
[![SQLite](https://img.shields.io/badge/SQLite-cartera-076787?style=flat-square&logo=sqlite)](paper_db.py)
[![HTML y JavaScript](https://img.shields.io/badge/HTML%20%2B%20JavaScript-panel-9B6100?style=flat-square&logo=javascript)](monitor.html)
[![scikit-learn](https://img.shields.io/badge/scikit--learn-ML%20%2B%20DL-B44D12?style=flat-square&logo=scikitlearn&logoColor=white)](opening_study.py)
[![Qwen](https://img.shields.io/badge/Qwen-API%20HTTPS-6046AF?style=flat-square)](remote_brain.py)
[![Coinbase](https://img.shields.io/badge/Coinbase-WebSocket-2851B9?style=flat-square)](coinbase_feed.py)
[![Polymarket](https://img.shields.io/badge/Polymarket-REST-3659A8?style=flat-square)](polymarket_public.py)

## Versiones

| Corte de simulación | Cambio principal | Archivo de la cartera en modo exploración |
| --- | --- | --- |
| ![V1](https://img.shields.io/badge/V1-BTC-536273?style=flat-square) | BTC con 3 % del capital contable como objetivo | `data/live_paper_exploracion.sqlite` |
| ![V2](https://img.shields.io/badge/V2-BTC%20%2B%20ETH-216685?style=flat-square) | Dos activos, cartera común y objetivo variable del 1,5 % por mercado | `data/live_paper_exploracion_corte_dual.sqlite` |
| ![V3](https://img.shields.io/badge/V3-actual-00796B?style=flat-square) | Base fija de 100 USD, reserva de excedentes y comparación de modelos auxiliares | `data/live_paper_exploracion_v3.sqlite` |

V2 y V3 guardan las observaciones y auditorías de cada activo en archivos hermanos con sufijos `_btc.sqlite` y `_eth.sqlite`. La V3 abre un corte nuevo en su primera ejecución y continúa ese mismo saldo en las siguientes. Cuando los archivos previos están presentes, el panel ofrece sus vistas de archivo. La comparación de rendimientos y su fecha de corte figuran en el [informe de estrategia y evidencia](docs/ENTREGA.md#resultados-simulados).

![Neto simulado por versión en USD. V1 perdió 17,08. V2 perdió 94,48. V3 ganó 9,12.](docs/img/resultados-cartera.png)

*Las carteras cubren periodos distintos. La gráfica usa las operaciones liquidadas hasta el 1 de diciembre de 2026 a las 14:06, hora de León.*

## Interfaz del simulador

![Panel con los gráficos de BTC y ETH, la referencia de Polymarket y una decisión por mercado](docs/img/panel-btc-eth.png)

*Intervalo registrado el 1 de diciembre de 2026 a las 13:55, hora de León. El panel muestra Down para BTC y Up para ETH junto con las cotizaciones disponibles en el historial.*

![Red de comunicación del bot con los módulos y la bitácora del intervalo](docs/img/flujo-decision.png)

*Registro del mismo intervalo. El módulo de riesgo dejó constancia de un rechazo por el límite de exposición.*

## Demostración sin claves

Con Python 3.14 y desde la raíz de un clon, ejecuta:

```powershell
py -3.14 -m scripts.demo_paper
```

Abre [el panel de demostración](http://127.0.0.1:8766/). Incluye datos y una respuesta de IA **sintéticos** identificados en pantalla, una compra con comisión calculada, su liquidación y el enlace a la auditoría. Se sirve en modo de solo lectura con una base temporal. `--check` ejecuta la misma comprobación sin abrir el servidor.

## Monitor en vivo y simulación

```powershell
git clone https://github.com/CrisArellanoc/Bot-financiero-polymarket.git
cd Bot-financiero-polymarket
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
if (!(Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
notepad .env
```

El archivo [.env.example](.env.example) documenta los nombres de configuración. En tu copia `.env`, completa `SUPERVISOR_API_URL` con la URL HTTPS de chat, `SUPERVISOR_MODEL` con el identificador asignado y `SUPERVISOR_API_KEY` o `MODEL_API_KEY` con tu clave. Añade `LAYA_API_URL` y su clave si el servicio está disponible. `MODEL_CA_FILE` admite el certificado PEM autorizado de la red del profesor. Conéctate a esa red o a la VPN autorizada para usar los modelos.

```powershell
.\.venv\Scripts\python.exe live_paper.py --verificar-conexion
.\.venv\Scripts\python.exe live_paper.py --exploracion --doble
```

Abre [el monitor local](http://127.0.0.1:8765/). `Ctrl+C` detiene el proceso y SQLite conserva el historial. El servidor escucha en localhost. Las credenciales y las carpetas de datos y modelos permanecen locales y excluidas de Git.

### Estrategia y reserva

- **Entrada.** Qwen propone el lado. En exploración el bot solicita la decisión dentro de los primeros 15 segundos y puede ejecutar hasta el segundo 30. Valida referencia, libro fresco, spread, profundidad, comisión, saldo y exposición. El modo habitual exige además una ventaja neta estimada y usa una ventana de 15 segundos.
- **Tamaño V3.** Objetivo de 1,50 USD por mercado sobre una base fija de 100 USD. Si hace falta, usa el mínimo válido a precio ejecutable, sujeto a los controles de cartera. Cada 15 compras ejecutadas usa un objetivo reproducible entre 5,01 y 6,00 USD.
- **Salida.** El pago al vencimiento sigue el resultado oficial. También se puede pedir una venta simulada si la profundidad permite cerrar toda la posición con ganancia neta. Up y Down son participaciones compradas de resultados opuestos.
- **Reserva.** Cuando el capital operativo supera los 100 USD al liquidar, el excedente disponible se aparta. Las ganancias siguientes reponen primero cualquier déficit operativo.

```math
C_t=E_t+X_t,\qquad R_t=\min\!\big(E_t,\max(0,C_t-100)\big)
```

$E_t$ es el efectivo después de la liquidación, $X_t$ el costo de las posiciones pendientes y $R_t$ el nuevo abono a la reserva, en USD.

## Guía para la entrega

| Recurso | Contenido |
| --- | --- |
| [Estrategia, arquitectura y rúbrica](docs/ENTREGA.md) | Diagrama REST/WebSocket, rutas, reglas long/short, métricas y evidencia por criterio |
| [Notebook de modelos](Analisis_modelos_BTC.ipynb) | Investigación histórica, evaluación cronológica de aperturas y salidas anticipadas |
| [Verificación automática](.github/workflows/verificacion.yml) | Compilación, validación del notebook, pruebas de Python y JavaScript y demo reproducible |
| [Historial de Git](https://github.com/CrisArellanoc/Bot-financiero-polymarket/commits/main/) | Cambios por revisión y documentación de las etapas anteriores |

Para reproducir la verificación local:

```powershell
.\.venv\Scripts\python.exe -m compileall -q .
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m scripts.demo_paper --check
node --test tests/*.cjs
```
