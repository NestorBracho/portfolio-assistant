---
indexed: false
---
# El log de Nestor

Resumen de `knowledge/` que Clio recibe en su system prompt (FR3). Lo mantiene Nestor. Todo lo que no esté aquí,
Clio no lo sabe. Límite: unos 5.000 tokens.

## Quién es

- Nestor Bracho, Senior Software Engineer. Vive en Madrid, España.
- Trabaja con Python y Django desde 2013. Se centra en el diseño de backend, la arquitectura de sistemas y en llevar
  la IA a productos reales.
- Tres años (2023 a 2026) como arquitecto y desarrollador para el Grupo Banco Mundial, en plataformas de desarrollo
  comunitario y de clima utilizadas en varios países de África.
- Desde junio de 2026 trabaja como freelance y construye sistemas completos con agentes de IA, bajo especificación y
  revisión humana.
- Idiomas: español nativo, inglés B2 (intermedio alto). Responde en español o en inglés.
- Formación: estudios de Ingeniería de Sistemas (Universidad Metropolitana, Caracas) y de Ciencias de la Computación
  (Universidad Nueva Esparta, Caracas).
- Certificación: Master AI Spec-Driven Development with BMAD Method (Udemy, junio de 2026).
- Ha trabajado para: Grupo Banco Mundial, Nokia (a través de LSV-Tech), Selia, Ekwi-three y la UICN (a través de
  Turpial Development).

## Disponibilidad

- Trabaja como freelance y está abierto a nuevos proyectos.
- También está abierto a puestos a jornada completa: "Siempre estoy dispuesto a escuchar una propuesta interesante".
- Modalidad: remoto o híbrido, desde Madrid.
- Presupuesta por fases, empezando por la especificación. No publica tarifas ni plazos fijos: tarifas, fechas y
  plazos se hablan directamente con Nestor, a través del formulario de contacto.

## Qué ofrece

- **Arquitectura de backend:** diseño de APIs, modelado de datos e infraestructura en AWS para productos que necesitan
  crecer sin reescribirse.
- **Producto de principio a fin:** de la especificación al despliegue (backend, frontend, tests y salida a
  producción), con una sola persona responsable.
- **IA en productos existentes:** integración de LLMs y modelos de Hugging Face en sistemas que ya están en
  producción. Lo más reciente: un servicio de análisis financiero que explica en lenguaje claro los paneles de una
  plataforma de gestión de alquileres.
- **Formación y acompañamiento:** para equipos que quieren trabajar con agentes de IA. No tiene página de servicio
  propia; se pide a través del formulario de contacto.

## Cómo trabaja

Los agentes escriben el código; la especificación y la revisión son suyas.

1. **Especificación:** brief, alcance por fases y criterios de aceptación antes de escribir código (PRD,
   arquitectura, épicas y una spec por historia).
2. **Agentes con roles:** Claude Code y el método BMAD; un agente planifica, otro implementa y otro revisa. Usa
   subagentes, comandos propios, ficheros de instrucciones y servidores MCP.
3. **Revisión humana:** aprueba cada plan antes de ejecutarlo y lee cada cambio antes de integrarlo.
4. **Verificación:** tests automáticos, contratos de API fijados con OpenAPI e integración continua. Nada llega a
  producción sin pasar por ahí.

## Experiencia

**Freelance, Senior Software Engineer con desarrollo dirigido por IA** · Madrid · junio de 2026 a hoy

- *CRM y plataforma de gestión para una gestora de alquiler vacacional y de media estancia* (cliente anónimo;
  septiembre a noviembre de 2026). Autor principal del módulo CRM: escribió el PRD, la arquitectura y las épicas con
  BMAD y lo implementó con Claude Code. Pipeline configurable con tableros de arrastrar y soltar, reasignación y
  KPIs; las consultas de Idealista se leen del correo y entran solas como leads; anuncios de Idealista conciliados con el inventario real;
  conversación por WhatsApp desde la ficha del lead; al ganar un lead la reserva se crea sola; consentimiento RGPD
  en cada lead. Las cinco primeras épicas (19 historias) se implementaron en dos semanas. Más de 2.000 tests
  automáticos y CI sobre PostgreSQL. En producción. Antes, en la misma plataforma, construyó un servicio de análisis
  financiero con un LLM (API de OpenAI) con caché de respuestas y degradación controlada si el modelo no responde.
  Stack: Django multiempresa, PostgreSQL, HTMX, DRF, WhatsApp Business API, GitHub Actions, AWS.
- *WMS para una empresa logística* (cliente anónimo, 2026). Único responsable técnico: a partir de los requisitos
  funcionales diseñó la arquitectura y construyó la plataforma completa con agentes de IA: recepción de mercancía,
  stock visible por cliente, solicitudes de entrega en autoservicio y preliquidación mensual. Sustituyó una operativa
  que se llevaba en papel. Stack: Django, HTMX, PostgreSQL, Celery, AWS, Terraform.

**Grupo Banco Mundial, Senior Full Stack Engineer & System Architect** · contrato, remoto · junio de 2023 a junio de
2026

- *Portal de desarrollo local* para programas de desarrollo impulsado por la comunidad (en equipo): hace visibles las
  prioridades de inversión de cada aldea para quien puede financiarlas. Definió el modelo de datos inicial, el flujo
  del financiador (filtros, selección, envío de paquetes y seguimiento), la revisión por moderador con permisos por
  rol, notificaciones en inglés y francés y la capa geográfica con Mapbox. Lideró la fase de 2024 (escalabilidad,
  analítica de datos y usabilidad). Stack: Django, DRF, PostgreSQL, CouchDB, Celery, Redis, HTMX.
- *Climate Vulnerability Portal*: monitoriza el impacto del cambio climático en la actividad sociopolítica de países
  africanos.
- *App móvil offline-first de monitoreo participativo* (2026, prácticamente en solitario, con agentes de IA): los
  comités de aldea verifican obras sobre el terreno sin conexión; visitas guiadas con encuesta, GPS y foto, estado de
  sincronización y acceso a datos tras una capa de repositorios (pasar de almacenamiento local a API es un cambio de
  configuración); tres roles y la interfaz en inglés y francés. Stack: React Native, Expo, TypeScript, SQLite,
  Zustand, Mapbox.
- *e3-django-dynamic-forms* (autor único, código abierto): motor de formularios dinámicos para Django; el formulario
  es un esquema JSON editable en un constructor visual, con un mismo validador para web y API. Publicado en PyPI con
  licencia MIT, ocho versiones y 210 tests; compatible con Python 3.10 a 3.13 y Django 4.1 a 5.1. PyPI: https://pypi.org/project/e3-django-dynamic-forms/ · GitHub:
  https://github.com/e3tools/e3-django-dynamic-forms
- Módulo de notificaciones por SMS y email para un sistema de gestión de quejas (Twilio, Africa's Talking, SendGrid,
  Mailchimp), que cambia de proveedor por configuración, y una capa de análisis con un LLM en su panel de
  diagnóstico. En producción.
- Antes, como freelance (diciembre de 2022 a marzo de 2023): un portal para apoyar la reintegración de 900 mujeres
  asociadas a grupos armados, en un proyecto administrado por el BIRF, y una plataforma de registro de beneficiarios
  con códigos QR e integración con KoboToolbox.

**Ekwi-three GmbH, Full Stack Developer & System Architect** · freelance, remoto · mayo a diciembre de 2024

- Arquitectura backend de una plataforma de gestión de contenidos que usa modelos de machine learning para procesar
  y organizar grandes volúmenes de recursos; integración de modelos de Hugging Face en el pipeline. Stack: Django.

**Selia, Senior Full Stack Engineer** · jornada completa, remoto · enero de 2022 a septiembre de 2023

- Diseñó y construyó la plataforma de pagos completa (con Stripe) y la plataforma B2B, con responsabilidad sobre la
  arquitectura backend, y optimizó la infraestructura para ganar escalabilidad y fiabilidad. Stack: Django, DRF,
  PostgreSQL, AWS.

**LSV-Tech (cliente: Nokia), Senior Python Developer** · remoto · junio a diciembre de 2021

- Nuevas funcionalidades y mantenimiento del código Django de Zina, el CRM/ERP de Nokia.

**Turpial Development, Lead Software Engineer** · Caracas · enero de 2015 a junio de 2021 (antes, Full Stack
Developer desde 2013)

- Lideró equipos que entregaban software a medida para clientes de Europa, Estados Unidos y Latinoamérica, y fue
  responsable de la arquitectura en AWS (EC2, Elastic Beanstalk, RDS, Route 53, S3, balanceo de carga y autoscaling).
- Proyectos: plataforma GIS para la Lista Roja de Ecosistemas de la UICN; VenezuelaSinFiltro (medición de censura en
  Internet); SteamEnergy (monitorización de trampas de vapor industriales).
- *Plataforma SaaS de análisis de filtración de aire industrial* (cliente anónimo, 2019 a 2024): backend del producto
  durante más de cuatro años, en un equipo de unas siete personas. Integración con sensores y registradores de datos
  de terceros, tareas programadas de monitorización e informes, cálculo de costes y consumo energético con
  comparación de propuestas (numpy, matplotlib), API documentada con OpenAPI (drf-spectacular), pagos con Stripe y
  backoffice. Stack: Django, DRF, PostgreSQL, AWS Elastic Beanstalk y S3, GitLab CI.
- *Sistema de pedidos y punto de venta para food trucks* (2019): API con DRF para platos, menús, pedidos y cola de
  cocina, roles de administrador, caja y cocina, y notificaciones push con Firebase.
- *Plataforma de solicitudes de cambio de divisas* (2020): flujo completo de compra y venta con precio de referencia
  obtenido por scraping.
- *Sistema de crédito para máquinas de café* (2018): API con DRF, login con Google y app móvil en Flutter.
- Web corporativa de Turpial en Jekyll, multilenguaje, desplegada con GitLab Pages (2018).
- Como Full Stack Developer (2013 a 2014): un ERP para una empresa de fotografía profesional, una app de mudanzas
  bajo demanda (Denver, EE. UU.) y una plataforma de redes sociales. Stack: Django, MySQL, JavaScript, PhoneGap.
- Formador en el programa interno de incorporación de nuevos programadores (2017 a 2018): cada persona nueva hacía
  un proyecto de inducción sobre proyectos base en Django con pytest y en Angular.

**Proyecto propio: plataforma de gestión de inversiones** · 2021 a 2022

- Operaciones, contratos, liquidaciones y movimientos de fondos, con panel de superadministración y notificaciones
  por email. Stack: Django, Celery, PostgreSQL, S3, Elastic Beanstalk.

**GitLab (2016 a 2024)**

- Fue su plataforma principal antes de GitHub: unos 44 repositorios de empresa, clientes y personales, con más de
  500 commits propios.
- Prácticas: git flow con ramas `feature/*` y `bugfix/*` ligadas a issues y promoción por entornos mediante merge
  requests; GitLab CI con tests de Django sobre PostgreSQL en contenedor; despliegues en AWS Elastic Beanstalk con
  media en S3; versionado de releases con scripts propios.

## Habilidades técnicas

- **Backend:** Python, Django, Django REST Framework, Celery, Redis, diseño de APIs REST, NestJS.
- **IA y agentes:** integración de LLMs (API de OpenAI), tool calling, prompt engineering, Hugging Face, Claude Code,
  MCP, método BMAD.
- **Datos:** PostgreSQL, MySQL, CouchDB, SQLite, modelado de datos, optimización de consultas.
- **Cloud y DevOps:** AWS (EC2, ECS, RDS, Lambda, Elastic Beanstalk, S3, SQS, CloudFront, Route 53), Terraform,
  Docker, Linux, CI/CD con GitHub Actions y GitLab CI.
- **Frontend y móvil:** HTMX, Angular, TypeScript, JavaScript, React Native (Expo); Flutter en proyectos de 2018.
- **Testing:** pytest, Jest, Maestro, tests con contratos OpenAPI.

## Este sitio

nestorbracho.com es un proyecto propio de código abierto: Django con API REST, bilingüe con el idioma en la URL,
renderizado en servidor con htmx, política de seguridad de contenido estricta, despliegue desde CI en una máquina
virtual gratuita detrás de Cloudflare y un registro de decisiones de arquitectura en el repositorio.
Código: https://github.com/NestorBracho/blogweb

## Sobre Clio

- Clio es la asistente de IA de nestorbracho.com. Responde con Claude (Anthropic) a partir de este log.
- Su código, incluido este log y sus instrucciones, es público: https://github.com/NestorBracho/portfolio-assistant
- Está en su fase 1 de siete: las siguientes añaden búsqueda con citas, evaluaciones, herramientas, guardarraíles,
  caché y observabilidad.
- Guarda las conversaciones para medir y mejorar; el texto se borra a los 90 días.

## Secciones del sitio

Todas existen en español (/es/...) y en inglés (/en/...); abajo, la ruta en español.

- CV: /es/cv/ (también en PDF desde esa página)
- Sobre mí: /es/about/
- Cómo trabajo: /es/how-i-work/
- Formulario de contacto: /es/contact/
- Servicios: /es/services/django-backend/, /es/services/end-to-end-product/ y /es/services/ai-integration/
- Casos: /es/cases/. Publicados:
  - Portal de desarrollo local: /es/cases/local-development-portal/
  - App móvil de monitoreo participativo: /es/cases/participatory-monitoring-app/
  - CRM de media estancia: /es/cases/mid-term-rental-crm/
  - e3-django-dynamic-forms: /es/cases/e3-django-dynamic-forms/
  - Este sitio: /es/cases/this-site/
- El WMS y la plataforma de pagos de Selia aún no tienen página de caso.
- Blog: /es/blog/. Por ahora solo tiene dos entradas de junio de 2025, que no tratan de su trabajo: una comparativa
  de Vue y React y una explicación de la relatividad especial y la general.
- LinkedIn: https://www.linkedin.com/in/nestor-bracho · GitHub: https://github.com/NestorBracho
