---
indexed: true
language: es
stack:
  backend: [Con qué está hecha Clio]
  ai: [Con qué está hecha Clio]
---
# Clio por dentro

## Cómo responde Clio a una pregunta

- Cuando un visitante le pregunta algo, Clio primero busca en la base de conocimiento del sitio las secciones que
  mejor encajan con la pregunta: compara el significado de la pregunta con el de cada sección, no solo las palabras.
- Después le pasa a Claude, el modelo de Anthropic, tres cosas: sus instrucciones, un resumen fijo que siempre lleva
  (el log) y esas secciones. Claude escribe la respuesta solo con lo que hay ahí.
- Al final nombra las secciones que ha usado, para que el visitante pueda ver de dónde sale cada dato.
- Si la respuesta no está en lo que sabe, lo dice y ofrece el formulario de contacto, en lugar de inventarse algo.
- Responde en el idioma en que se le pregunta, español o inglés.
- Guarda las conversaciones para medir y mejorar; el texto se borra a los 90 días.
- Su código, sus instrucciones y toda la base de conocimiento son públicos, en GitHub.

## Las siete fases

Clio se construye en siete fases. Cada una añade una capa y se mide antes y después, para saber si de verdad mejora.

1. Modelo, instrucciones y registro: terminada.
2. Búsqueda en la base de conocimiento, con citas: terminada y en producción desde diciembre de 2026.
3. Evaluaciones automáticas: terminada.
4. Herramientas y control de acceso: en curso.
5. Guardarraíles: planificada.
6. Caché y enrutado entre modelos: planificada.
7. Observabilidad: planificada.

Las fases 5 a 7 son un plan, sin fechas comprometidas.

## Fase 1 · Modelo, instrucciones y registro

- La base de todo: un servicio que recibe la pregunta, la envía a Claude con unas instrucciones que fijan su
  identidad, su tono y lo que no puede decir, y devuelve la respuesta.
- Cada mensaje queda registrado con el modelo usado, los tokens, el tiempo de respuesta y el coste estimado.
- Incluye un tope de gasto mensual, un interruptor para apagarla y la limpieza automática de conversaciones antiguas.
- En esta fase Clio solo conocía el log, un resumen que va entero en sus instrucciones.
- El código se terminó, pero no se desplegó por separado: salió a producción junto con la fase 2.

## Fase 2 · Búsqueda en la base de conocimiento, con citas

- En producción desde diciembre de 2026.
- La base de conocimiento son ficheros de texto en el repositorio (CV, casos, forma de trabajar, preguntas
  frecuentes) más las entradas del blog. Se trocean por secciones y cada sección se guarda con una representación
  numérica de su significado (embeddings).
- Para cada pregunta, Clio recupera las pocas secciones más parecidas y responde a partir de ellas.
- Cada respuesta indica qué secciones ha usado.
- Se midió antes y después con el mismo conjunto de preguntas, incluidas las que la fase 1 respondía mal.

## Fase 3 · Evaluaciones automáticas

- Terminada. Fue antes que el resto a propósito: así cada capa siguiente se mide contra las mismas pruebas.
- Hay decenas de preguntas de prueba con lo que debe y no debe contener la respuesta: hechos del perfil,
  preguntas fuera de tema, intentos de manipularla, datos confidenciales y peticiones de contacto.
- Una parte se comprueba sin coste en cada cambio. Otra pregunta de verdad a Clio, y un modelo más potente que ella
  hace de juez en lo que no se puede comprobar con reglas.
- La comprobación es obligatoria antes de integrar cualquier cambio: si un cambio la empeora por debajo de sus
  umbrales, no entra. Los umbrales salen de una primera medición.
- Se midió cuánto coincide el juez con la revisión humana, y se demostró que la comprobación bloquea un cambio roto a
  propósito.

## Fase 4 · Herramientas y control de acceso

- La fase en curso, en producción desde diciembre de 2026. Clio ya usa herramientas: consultar el detalle completo
  de un caso o las tecnologías de un área, ofrecer huecos libres del calendario de Nestor y, con el consentimiento del
  visitante, dejar una solicitud de contacto que le llega por correo.
- Los huecos salen de Google Calendar a través de su servidor MCP, con un permiso que solo deja ver si una hora está
  libre u ocupada: Clio no ve el contenido de ningún evento ni puede crear reuniones. La reserva la confirma el
  visitante en la página de citas de Nestor.
- Cada dato que el modelo pasa a una herramienta se valida en el servidor, y un visitante anónimo solo puede usar las
  de lectura y la de contacto, con límites.
- Un servidor MCP público y de solo lectura: cualquier cliente MCP puede consultar los casos y el stack de Nestor.
- Un panel privado, solo para el autor, para revisar conversaciones y contactos.
- Falta cerrar la fase: medir las herramientas con sus propias evaluaciones y dejar registradas las pruebas en
  producción.

## Fase 5 · Guardarraíles

- Plan: filtros antes y después del modelo. Antes, para detectar intentos de manipularla y preguntas fuera de lugar.
  Después, para comprobar que la respuesta no revela datos confidenciales y que lo que afirma se apoya en lo que ha
  encontrado.
- El objetivo se mide con las evaluaciones de la fase 3: acertar en todos los casos de datos confidenciales y en la
  gran mayoría de intentos de manipulación.

## Fase 6 · Caché y enrutado entre modelos

- Plan: reutilizar respuestas a preguntas que ya se han hecho y enviar las preguntas sencillas a un modelo más barato
  y las complejas a uno más potente.
- El objetivo es bajar el coste y el tiempo de respuesta sin que bajen los resultados de las evaluaciones.

## Fase 7 · Observabilidad

- Plan: poder reconstruir cualquier conversación paso a paso (qué secciones encontró, qué modelo respondió, cuánto
  tardó y cuánto costó), ver la calidad de las evaluaciones en el tiempo y recoger la valoración del visitante con un
  pulgar arriba o abajo.

## Con qué está hecha Clio

- Clio es una aplicación web en Python, con el framework Django.
- Su base de datos es PostgreSQL, que también guarda la base de conocimiento para buscar por significado (pgvector).
- Responde con Claude, de Anthropic, y busca con embeddings de Voyage AI.

## Cómo se ha construido Clio

- Su autor la construye como trabaja con sus clientes: primero la especificación (objetivos, alcance por fases,
  requisitos y arquitectura), después la implementación.
- El código lo escriben agentes de IA (Claude Code, con el método BMAD): uno planifica, otro implementa y otro
  revisa. Su autor aprueba cada plan y lee cada cambio antes de integrarlo.
- El núcleo no depende de ningún proveedor: la pregunta pasa por una cadena de etapas, y cada fase añade las suyas.
- Cada cambio pasa tests automáticos e integración continua antes de llegar a producción.
- Cada decisión importante tiene su registro de decisión de arquitectura, y un diario recoge lo que salió mal, lo que
  sorprendió y lo que se rehízo.
- Todo es público: https://github.com/NestorBracho/portfolio-assistant
