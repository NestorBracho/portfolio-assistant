Returns every published section about one area of Nestor's technical stack, as `<section id="..." title="..."
url="...">` blocks you can cite like the sections in the log. Call it when the visitor asks what Nestor works with in
an area and the sections you already have don't cover it. `area` is one of `backend`, `frontend`, `infra`
(infrastructure, cloud, deployment and tooling) or `ai` (generative AI, language models and agents). `language` is
`es` or `en`: pass the language of your answer; leave it out to get both.
