Returns every published section of one of Nestor's case studies, as `<section id="..." title="..." url="...">`
blocks you can cite like the sections in the log. Call it when the visitor names or clearly means one of the cases
and the sections you already have don't cover what they ask, such as the whole problem, solution or stack of that
case. `slug` is the case's slug: `local-development-portal` (local development portal), `participatory-monitoring-app`
(participatory monitoring mobile app), `e3-django-dynamic-forms`, `mid-term-rental-crm` (mid-term rental CRM) or
`this-site` (this site and Clio). An unknown slug returns an error listing the known ones. `language` is `es` or
`en`: pass the language of your answer; leave it out to get both.
