---
indexed: true
language: es
# The three sections the core (log.md) repeats word for word stay here, so the profile reads whole, but out of the
# index: the core is in every prompt, and these copies only took retrieval slots from the rest.
exclude:
  - Disponibilidad
  - Qué ofrece
  - Secciones del sitio
urls:
  Cómo trabaja: /{lang}/how-i-work/
---
# Perfil de Nestor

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
- Blog: /es/blog/ y /en/blog/. Las entradas se encuentran según la pregunta.
- LinkedIn: https://www.linkedin.com/in/nestor-bracho · GitHub: https://github.com/NestorBracho
